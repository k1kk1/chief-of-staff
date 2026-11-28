"""herdr/here/background adapters and the agent registry with subprocess mocked: nothing is launched."""
from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cos_command import agents
from cos_command.hosts import KNOWN, UNKNOWN, HostError, LaunchFailed, LaunchRequest, Receipt, UnsupportedHost, get_adapter
from cos_command.hosts.background import BackgroundAdapter
from cos_command.hosts.herdr import HerdrAdapter
from cos_command.hosts.here import HereAdapter


def done(stdout="", returncode=0, stderr=""):
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


def req(agent="codex", **kw):
    return LaunchRequest(agent=agent, prompt="do it", model="m", effort="high", **kw)


SPLIT = json.dumps({"result": {"pane": {"pane_id": "w1:p2"}}})


class RegistryTest(unittest.TestCase):
    def test_argv_per_style(self):
        self.assertEqual(agents.oneshot_argv("claude", "m", "high", "x"), ["claude", "-p", "--model", "m", "--effort", "high", "x"])
        self.assertEqual(agents.oneshot_argv("pi", "m", "high", "-x"), ["pi", "-p", "--model", "m", "--thinking", "high", "--", "-x"])
        self.assertEqual(agents.oneshot_argv("hermes", None, None, "x"), ["hermes", "-z", "x"])
        self.assertEqual(agents.oneshot_argv("codex", "m", "high", "x"), ["codex", "exec", "-m", "m", "-c", 'model_reasoning_effort="high"', "x"])
        self.assertEqual(agents.interactive_argv("hermes", "m", None, "x"), ["hermes", "chat", "-m", "m", "-q", "x"])

    def test_unknown_agent_dash_prompt_and_unconfirmed_herdr_kind_are_refused(self):
        for call in (lambda: agents.oneshot_argv("nope", None, None, "x"),
                     lambda: agents.oneshot_argv("claude", None, None, "-x"),
                     lambda: agents.herdr_start_args("claude", None, None)):
            with self.assertRaises(UnsupportedHost):
                call()


class HerdrAdapterTest(unittest.TestCase):
    def test_start_splits_starts_prompts_in_order(self):
        with mock.patch("subprocess.run", side_effect=[done(SPLIT), done(), done()]) as run:
            receipt = HerdrAdapter().start(req(name="n1", cwd=Path("/w")))
        self.assertEqual([c.args[0] for c in run.call_args_list], [
            ["herdr", "pane", "split", "--current", "--direction", "right", "--no-focus", "--cwd", "/w"],
            ["herdr", "agent", "start", "n1", "--kind", "codex", "--pane", "w1:p2", "--",
             "-m", "m", "-c", 'model_reasoning_effort="high"'],
            ["herdr", "agent", "prompt", "n1", "do it"]])
        self.assertEqual((receipt.status, receipt.session, receipt.handle), (KNOWN, "w1:p2", "n1"))

    def test_unsupported_agent_refused_without_subprocess(self):
        with mock.patch("subprocess.run") as run:
            with self.assertRaises(UnsupportedHost):
                HerdrAdapter().start(req("claude"))
        run.assert_not_called()

    def test_split_failure_is_retryable_launch_failure(self):
        for first in (done("", 3, "err"), done("garbage")):
            with mock.patch("subprocess.run", return_value=first) as run:
                with self.assertRaises(LaunchFailed):
                    HerdrAdapter().start(req())
            self.assertEqual(run.call_count, 1)
        with mock.patch("subprocess.run", side_effect=FileNotFoundError("herdr")):
            with self.assertRaises(LaunchFailed):
                HerdrAdapter().start(req())

    def test_failure_after_pane_is_unknown_and_prompt_is_not_resent(self):
        for second, expected in ((done("", 1, "agent_not_ready"), 2), (OSError("x"), 2)):
            with mock.patch("subprocess.run", side_effect=[done(SPLIT), second]) as run:
                receipt = HerdrAdapter().start(req())
            self.assertEqual((receipt.status, run.call_count), (UNKNOWN, expected))
        with mock.patch("subprocess.run", side_effect=[done(SPLIT), done(), done("", 1, "timeout")]) as run:
            receipt = HerdrAdapter().start(req())
        self.assertEqual((receipt.status, run.call_count), (UNKNOWN, 3))

    def test_read_and_rename(self):
        receipt = Receipt("herdr", "codex", KNOWN, "pane", "w1:p2", "n1")
        with mock.patch("subprocess.run", return_value=done("out")) as run:
            self.assertEqual(HerdrAdapter().read(receipt, 5), "out")
        self.assertEqual(run.call_args.args[0], ["herdr", "agent", "read", "n1", "--source", "recent-unwrapped", "--lines", "5"])
        with mock.patch("subprocess.run", return_value=done("", 1)):
            with self.assertRaises(HostError):
                HerdrAdapter().read(receipt)
        with self.assertRaises(UnsupportedHost):
            HerdrAdapter().rename(receipt, "T")


class HereAdapterTest(unittest.TestCase):
    def test_runs_interactive_argv_and_reports_exit(self):
        with mock.patch("subprocess.run", return_value=done()) as run:
            receipt = HereAdapter().start(req("pi", cwd=Path("/w")))
        self.assertEqual(run.call_args.args[0], ["pi", "--model", "m", "--thinking", "high", "--", "do it"])
        self.assertEqual((receipt.status, receipt.kind), (KNOWN, "terminal"))
        with mock.patch("subprocess.run", return_value=done("", 4)) as run:
            receipt = HereAdapter().start(req())  # ran, so not a retry-safe failure
        self.assertEqual((receipt.status, receipt.stderr, run.call_count), (UNKNOWN, "codex exited 4", 1))

    def test_unsupported_and_missing_binary_and_read_rename(self):
        with mock.patch("subprocess.run") as run:
            with self.assertRaises(UnsupportedHost):
                HereAdapter().start(req("nope"))
        run.assert_not_called()
        with mock.patch("subprocess.run", side_effect=FileNotFoundError("codex")):
            with self.assertRaises(LaunchFailed):
                HereAdapter().start(req())
        receipt = Receipt("here", "codex", KNOWN, "terminal")
        for call in (lambda: HereAdapter().read(receipt), lambda: HereAdapter().rename(receipt, "T")):
            with self.assertRaises(HostError):
                call()


class BackgroundAdapterTest(unittest.TestCase):
    def test_spawns_wrapper_with_output_file_and_reads_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "run" / "out.txt"
            with mock.patch("subprocess.Popen", return_value=mock.Mock(pid=77)) as popen:
                receipt = BackgroundAdapter().start(req("hermes", output=out))
            argv = popen.call_args.args[0]
            self.assertEqual(argv[:4], ["/bin/sh", "-c", '"$@"; echo $? > "$0.exit"', str(out)])
            self.assertEqual(argv[4:], ["hermes", "-m", "m", "--reasoning", "high", "-z", "do it"])
            self.assertEqual((receipt.status, receipt.session, receipt.handle), (KNOWN, "77", str(out)))
            out.write_text("answer")
            self.assertEqual(BackgroundAdapter().read(receipt), "[running]\nanswer")
            Path(str(out) + ".exit").write_text("0\n")
            self.assertEqual(BackgroundAdapter().read(receipt), "[exit 0]\nanswer")
            out.unlink()
            with self.assertRaises(HostError):
                BackgroundAdapter().read(receipt)
            with self.assertRaises(HostError):
                BackgroundAdapter().rename(receipt, "T")

    def test_refusals_spawn_nothing(self):
        with mock.patch("subprocess.Popen") as popen:
            with self.assertRaises(LaunchFailed):
                BackgroundAdapter().start(req())  # no output path
            with self.assertRaises(UnsupportedHost):
                BackgroundAdapter().start(req("nope", output=Path("/x")))
        popen.assert_not_called()

    def test_spawn_oserror_is_launch_failed(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch("subprocess.Popen", side_effect=OSError("x")):
            with self.assertRaises(LaunchFailed):
                BackgroundAdapter().start(req(output=Path(tmp) / "o"))


class RegistryLookupTest(unittest.TestCase):
    def test_get_adapter_for_new_hosts(self):
        for host, cls in (("herdr", HerdrAdapter), ("here", HereAdapter), ("background", BackgroundAdapter)):
            self.assertIsInstance(get_adapter(host), cls)


if __name__ == "__main__":
    unittest.main()
