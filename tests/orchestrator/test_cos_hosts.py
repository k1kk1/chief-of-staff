"""Orca host adapter contract with subprocess mocked: no host is started."""
from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from unittest import mock

from cos_command.hosts import KNOWN, UNKNOWN, HostError, LaunchFailed, LaunchRequest, Receipt, get_adapter
from cos_command.hosts.orca import OrcaAdapter
from cos_orchestrator import start

REQUEST = LaunchRequest(agent="codex", prompt="hi", options=("--model", "m", "--effort", "high"),
                        worktree="path:/w", cwd=None)


def done(stdout="", returncode=0, stderr=""):
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


def reply(kind="chat", **extra):
    return json.dumps({"ok": True, "result": {"outcome": {"kind": kind, "sessionId": "orca_session_id:s1", **extra}}})


class OrcaAdapterTest(unittest.TestCase):
    def test_launch_argv_matches_legacy_order(self):
        self.assertEqual(OrcaAdapter().launch_argv(REQUEST), [
            "orca", "agent", "launch", "--agent", "codex", "--model", "m", "--effort", "high",
            "--worktree", "path:/w", "--prompt", "hi", "--focus", "--json"])

    def test_registry_returns_orca_and_rejects_unimplemented_hosts(self):
        self.assertIsInstance(get_adapter("orca"), OrcaAdapter)
        with self.assertRaises(HostError):
            get_adapter("nowhere")

    def test_start_returns_receipt_with_session(self):
        with mock.patch("subprocess.run", return_value=done(reply())) as run:
            receipt = OrcaAdapter().start(REQUEST)
        run.assert_called_once()
        self.assertEqual((receipt.host, receipt.agent, receipt.status, receipt.kind, receipt.session),
                         ("orca", "codex", KNOWN, "chat", "s1"))

    def test_start_terminal_receipt_carries_handle(self):
        with mock.patch("subprocess.run", return_value=done(reply("terminal", handle="t1"))):
            self.assertEqual(OrcaAdapter().start(REQUEST).handle, "t1")

    def test_unparsable_reply_is_unknown_and_launches_once(self):
        with mock.patch("subprocess.run", return_value=done("not-json")) as run:
            receipt = OrcaAdapter().start(REQUEST)
        self.assertEqual(receipt.status, UNKNOWN)
        self.assertEqual(run.call_count, 1)
        with self.assertRaises(HostError):
            OrcaAdapter().rename(receipt, "x")

    def test_failed_launch_reports_exit_and_output(self):
        with mock.patch("subprocess.run", return_value=done("out", 3, "err")):
            with self.assertRaises(LaunchFailed) as caught:
                OrcaAdapter().start(REQUEST)
        self.assertEqual((caught.exception.returncode, caught.exception.stdout, caught.exception.stderr),
                         (3, "out", "err"))

    def test_missing_binary_is_launch_failed(self):
        with mock.patch("subprocess.run", side_effect=FileNotFoundError("orca")):
            with self.assertRaises(LaunchFailed) as caught:
                OrcaAdapter().start(REQUEST)
        self.assertEqual(caught.exception.returncode, 2)

    def test_read_argv_and_failure(self):
        receipt = Receipt("orca", "codex", KNOWN, "chat", "s1")
        with mock.patch("subprocess.run", return_value=done("body")) as run:
            self.assertEqual(OrcaAdapter().read(receipt), "body")
        self.assertEqual(run.call_args.args[0], ["orca", "agent", "read", "s1", "--limit", "10", "--json"])
        with mock.patch("subprocess.run", return_value=done("", 1)):
            with self.assertRaises(HostError):
                OrcaAdapter().read(receipt)
        with mock.patch("subprocess.run", side_effect=OSError("read failed")):
            with self.assertRaisesRegex(HostError, "read failed") as caught:
                OrcaAdapter().read(receipt)
        self.assertIsInstance(caught.exception.__cause__, OSError)
        with self.assertRaises(HostError):
            OrcaAdapter().read(Receipt("orca", "codex", UNKNOWN))

    def test_rename_argv_by_surface_and_failure(self):
        chat = Receipt("orca", "a", KNOWN, "chat", "s1")
        term = Receipt("orca", "a", KNOWN, "terminal", "s1", "t1")
        with mock.patch("subprocess.run", return_value=done()) as run:
            OrcaAdapter().rename(chat, "T")
            OrcaAdapter().rename(term, "T")
        self.assertEqual([c.args[0] for c in run.call_args_list], [
            ["orca", "chat", "rename", "--session", "s1", "--name", "T", "--json"],
            ["orca", "terminal", "rename", "--terminal", "t1", "--title", "T", "--json"]])
        with mock.patch("subprocess.run", side_effect=subprocess.CalledProcessError(1, "orca")):
            with self.assertRaises(HostError):
                OrcaAdapter().rename(chat, "T")
        with self.assertRaises(HostError):
            OrcaAdapter().rename(Receipt("orca", "a", KNOWN, "terminal", "s1"), "T")
        with self.assertRaises(HostError):
            OrcaAdapter().rename(Receipt("orca", "a", KNOWN, "weird", "s1"), "T")


class LegacyStartTest(unittest.TestCase):
    def run_start(self, side_effect):
        def listed(command, **kw):  # the open-session check and project status answer first
            if command[1:3] in (["agent", "list"], ["automations", "runs"]):
                return done(json.dumps({"ok": True, "result": {"agents": [], "runs": []}}))
            return side_effect(command, **kw)
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch("subprocess.run", side_effect=listed) as run, \
                mock.patch.dict("os.environ", {"HOME": tmp, "COS_HOME": tmp + "/cos", "COS_MEMORY_HOME": tmp + "/mem"}), \
                mock.patch("cos_orchestrator.config.load", return_value={
                    "default": {"agent": "pi"}, "agents": {}, "projects": {}, "functions": {}, "source": None}):
            code = start.main([])
        return code, run

    def test_rename_failure_returns_1_without_second_launch(self):
        def fake(command, **kw):
            if command[1:3] == ["agent", "launch"]:
                return done(reply())
            raise subprocess.CalledProcessError(1, command)
        code, run = self.run_start(fake)
        launches = [c for c in run.call_args_list if c.args[0][1:3] == ["agent", "launch"]]
        self.assertEqual((code, len(launches)), (1, 1))

    def test_unknown_launch_result_is_not_retried(self):
        code, run = self.run_start(lambda command, **kw: done("garbage"))
        launches = [c for c in run.call_args_list if c.args[0][1:3] == ["agent", "launch"]]
        self.assertEqual((code, len(launches)), (1, 1))

    def test_legacy_rename_tab_helper_still_works(self):
        with mock.patch("subprocess.run", return_value=done()) as run:
            start.rename_tab(json.loads(reply()), "T")
        self.assertEqual(run.call_args.args[0], ["orca", "chat", "rename", "--session", "s1", "--name", "T", "--json"])


if __name__ == "__main__":
    unittest.main()
