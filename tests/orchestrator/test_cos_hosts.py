"""Orca and `here` host adapter contracts with subprocess mocked."""
from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from unittest import mock

from cos_command import start
from cos_command.hosts import KNOWN, UNKNOWN, HostError, LaunchFailed, LaunchRequest, Receipt, UnsupportedHost, get_adapter
from cos_command.hosts.here import HereAdapter
from cos_command.hosts.orca import OrcaAdapter

REQUEST = LaunchRequest(agent="codex", prompt="hi", options=("--model", "m", "--effort", "high"),
                        worktree="path:/w", cwd=None, model="m", effort="high")


def done(stdout="", returncode=0, stderr=""):
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


def reply(kind="chat", **extra):
    return json.dumps({"ok": True, "result": {"outcome": {"kind": kind, "sessionId": "orca_session_id:s1", **extra}}})


class AdapterRegistryTest(unittest.TestCase):
    def test_registry_allows_only_orca_and_here(self):
        self.assertIsInstance(get_adapter("orca"), OrcaAdapter)
        self.assertIsInstance(get_adapter("here"), HereAdapter)
        for retired in ("herdr", "background", "nowhere"):
            with self.subTest(host=retired), self.assertRaises(HostError):
                get_adapter(retired)


class OrcaAdapterTest(unittest.TestCase):
    def test_launch_argv_and_start_receipt(self):
        self.assertEqual(OrcaAdapter().launch_argv(REQUEST), [
            "orca", "agent", "launch", "--agent", "codex", "--model", "m", "--effort", "high",
            "--worktree", "path:/w", "--prompt", "hi", "--focus", "--json"])
        with mock.patch("subprocess.run", return_value=done(reply())) as run:
            receipt = OrcaAdapter().start(REQUEST)
        run.assert_called_once()
        self.assertEqual((receipt.host, receipt.agent, receipt.status, receipt.kind, receipt.session),
                         ("orca", "codex", KNOWN, "chat", "s1"))
        with mock.patch("subprocess.run", return_value=done(reply("terminal", handle="t1"))):
            self.assertEqual(OrcaAdapter().start(REQUEST).handle, "t1")

    def test_unparsable_or_failed_launch_never_retries(self):
        with mock.patch("subprocess.run", return_value=done("not-json")) as run:
            receipt = OrcaAdapter().start(REQUEST)
        self.assertEqual((receipt.status, run.call_count), (UNKNOWN, 1))
        with self.assertRaises(HostError):
            OrcaAdapter().rename(receipt, "x")
        with mock.patch("subprocess.run", return_value=done("out", 3, "err")), self.assertRaises(LaunchFailed) as caught:
            OrcaAdapter().start(REQUEST)
        self.assertEqual((caught.exception.returncode, caught.exception.stdout, caught.exception.stderr), (3, "out", "err"))
        with mock.patch("subprocess.run", side_effect=FileNotFoundError("orca")), self.assertRaises(LaunchFailed) as caught:
            OrcaAdapter().start(REQUEST)
        self.assertEqual(caught.exception.returncode, 2)

    def test_read_and_rename(self):
        receipt = Receipt("orca", "codex", KNOWN, "chat", "s1")
        with mock.patch("subprocess.run", return_value=done("body")) as run:
            self.assertEqual(OrcaAdapter().read(receipt), "body")
        self.assertEqual(run.call_args.args[0], ["orca", "agent", "read", "s1", "--limit", "10", "--json"])
        with mock.patch("subprocess.run", side_effect=OSError("read failed")), \
                self.assertRaisesRegex(HostError, "read failed"):
            OrcaAdapter().read(receipt)

        chat = Receipt("orca", "a", KNOWN, "chat", "s1")
        term = Receipt("orca", "a", KNOWN, "terminal", "s1", "t1")
        with mock.patch("subprocess.run", return_value=done()) as run:
            OrcaAdapter().rename(chat, "T")
            OrcaAdapter().rename(term, "T")
        self.assertEqual([c.args[0] for c in run.call_args_list], [
            ["orca", "chat", "rename", "--session", "s1", "--name", "T", "--json"],
            ["orca", "terminal", "rename", "--terminal", "t1", "--title", "T", "--json"]])


class HereAdapterTest(unittest.TestCase):
    def test_here_argv_for_supported_agents_and_prompt_dash_guard(self):
        self.assertEqual(HereAdapter().launch_argv(REQUEST),
                         ["codex", "-m", "m", '-c', 'model_reasoning_effort="high"', "hi"])
        self.assertEqual(HereAdapter().launch_argv(LaunchRequest(agent="claude", prompt="hi", model="m", effort="low")),
                         ["claude", "--model", "m", "--effort", "low", "hi"])
        self.assertEqual(HereAdapter().launch_argv(LaunchRequest(agent="pi", prompt="-x", model="m", effort="high")),
                         ["pi", "--model", "m", "--thinking", "high", "--", "-x"])
        self.assertEqual(HereAdapter().launch_argv(LaunchRequest(agent="hermes", prompt="hi", model="m", effort="low")),
                         ["hermes", "chat", "-m", "m", "--reasoning", "low", "-q", "hi"])
        with self.assertRaises(UnsupportedHost):
            HereAdapter().launch_argv(LaunchRequest(agent="codex", prompt="-leading-dash"))
        with self.assertRaises(UnsupportedHost):
            HereAdapter().launch_argv(LaunchRequest(agent="unknown", prompt="hi"))

    def test_here_start_read_and_rename_contracts(self):
        with mock.patch("subprocess.run", return_value=done(returncode=0)):
            r0 = HereAdapter().start(REQUEST)
        self.assertEqual((r0.host, r0.status, r0.kind), ("here", KNOWN, "terminal"))
        with mock.patch("subprocess.run", return_value=done(returncode=2)):
            r2 = HereAdapter().start(REQUEST)
        self.assertEqual(r2.status, UNKNOWN)
        with mock.patch("subprocess.run", side_effect=FileNotFoundError("no")), self.assertRaises(LaunchFailed) as caught:
            HereAdapter().start(REQUEST)
        self.assertEqual(caught.exception.returncode, 2)
        with self.assertRaises(HostError):
            HereAdapter().read(r0)
        with self.assertRaises(HostError):
            HereAdapter().rename(r0, "Title")


class StartHostHandlingTest(unittest.TestCase):
    def test_rename_failure_or_unknown_reply_does_not_relaunch(self):
        with tempfile.TemporaryDirectory() as tmp:
            cos = mock.MagicMock()
            cos_home = __import__("pathlib").Path(tmp) / "cos"
            cos_ws = __import__("pathlib").Path(tmp) / "workspace"
            cos_home.mkdir()
            (cos_home / "config.toml").write_text('[default]\nagent = "pi"\n', encoding="utf-8")
            env = {"HOME": tmp, "COS_HOME": str(cos_home), "COS_WORKSPACE": str(cos_ws)}
            del cos

            def fake(command, **kw):
                if command[1:3] == ["agent", "launch"]:
                    return done(reply())
                raise subprocess.CalledProcessError(1, command)

            import contextlib, io
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                with mock.patch("subprocess.run", side_effect=fake) as run:
                    code = start.main(["--global"], env=env, adapter_for=lambda _h: OrcaAdapter(), sessions=lambda: {})
                launches = [c for c in run.call_args_list if c.args[0][1:3] == ["agent", "launch"]]
                self.assertEqual((code, len(launches)), (1, 1))

                with mock.patch("subprocess.run", return_value=done("garbage")) as run2:
                    code2 = start.main(["--global", "--new"], env=env, adapter_for=lambda _h: OrcaAdapter(), sessions=lambda: {})
                launches2 = [c for c in run2.call_args_list if c.args[0][1:3] == ["agent", "launch"]]
                self.assertEqual((code2, len(launches2)), (1, 1))


if __name__ == "__main__":
    unittest.main()
