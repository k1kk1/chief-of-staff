"""Tests for `cos` CLI routing to the core commands and `bin/cos` / script entry."""
from __future__ import annotations

import contextlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch

from cos_command import dispatcher

ROOT = Path(__file__).resolve().parents[2]
BIN = ROOT / "bin" / "cos"

REMOVED_COMMANDS = (
    "setup", "init", "restart", "ct", "delegate", "collect", "verify",
    "launch", "discover", "ingest", "run", "triage", "replay", "hint", "judge-reject",
)


def _env(**extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env.update(extra)
    return env


class DispatcherTests(unittest.TestCase):
    def test_memory_verbs_forward_argv_and_exit_code(self):
        self.assertEqual(dispatcher.MEMORY_VERBS, frozenset({"chat", "learn", "knowledge", "hook", "schedule", "backup"}))
        for verb in sorted(dispatcher.MEMORY_VERBS):
            with self.subTest(verb=verb), patch("cos_memory.cli.main", return_value=17) as run:
                self.assertEqual(dispatcher.main([verb, "--some-option", "value"]), 17)
                run.assert_called_once_with([verb, "--some-option", "value"], prog="cos")

    def test_start_and_bare_cos_forward_to_start_main(self):
        with patch("cos_command.start.main", return_value=9) as run:
            self.assertEqual(dispatcher.main(["start", "--print", "--global"]), 9)
        run.assert_called_once_with(["--print", "--global"])

        with patch("cos_command.start.main", return_value=0) as run:
            self.assertEqual(dispatcher.main([]), 0)
        run.assert_called_once_with([])

        for code in (0, 1, 2, 3):
            with self.subTest(code=code), patch("cos_command.start.main", return_value=code):
                self.assertEqual(dispatcher.main(["start"]), code)

    def test_status_dispatches_read_only_overview(self):
        with patch("cos_orchestrator.status.main", return_value=11) as overview:
            self.assertEqual(dispatcher.main(["status", "--help"]), 11)
        overview.assert_called_once_with(["--help"])

    def test_removed_and_unknown_commands_exit_2_without_dispatching(self):
        for verb in (*REMOVED_COMMANDS, "not-a-command"):
            out, err = io.StringIO(), io.StringIO()
            with self.subTest(verb=verb), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                    patch("cos_command.start.main", side_effect=AssertionError("dispatched start")), \
                    patch("cos_orchestrator.status.main", side_effect=AssertionError("dispatched status")), \
                    patch("cos_memory.cli.main", side_effect=AssertionError("dispatched memory")):
                self.assertEqual(dispatcher.main([verb, "--help"]), 2)
            self.assertEqual(out.getvalue(), "")
            self.assertIn("unknown command", err.getvalue())

    def test_project_and_task_dispatch(self):
        for verb, target in (("project", "cos_command.project.main"), ("task", "cos_command.task.main")):
            with self.subTest(verb=verb), patch(target, return_value=4) as run:
                self.assertEqual(dispatcher.main([verb, "list", "--json"]), 4)
            run.assert_called_once_with(["list", "--json"])

    def test_top_level_help_lists_only_core_commands(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(dispatcher.main(["--help"]), 0)
        commands = out.getvalue().split("commands:")[1].split("Run `cos")[0]
        command_names = [line.split()[0] for line in commands.splitlines() if line.strip()]
        self.assertEqual(command_names, ["start", "status", "project", "task", "chat", "learn", "knowledge", "hook", "schedule", "backup"])
        with patch("builtins.print") as output:
            self.assertEqual(dispatcher.main(["--help"]), 0)
            self.assertEqual(dispatcher.main(["help"]), 0)
        self.assertEqual(output.call_count, 2)

    def test_memory_command_help_names_cos_subcommand(self):
        for words, usage in ((["chat", "sync"], "usage: cos chat sync "),
                             (["learn"], "usage: cos learn "),
                             (["knowledge", "revoke"], "usage: cos knowledge revoke "),
                             (["hook"], "usage: cos hook "),
                             (["schedule", "install"], "usage: cos schedule install "),
                             (["backup"], "usage: cos backup ")):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as raised:
                dispatcher.main([*words, "--help"])
            self.assertEqual(raised.exception.code, 0)
            self.assertTrue(out.getvalue().startswith(usage), out.getvalue().splitlines()[0])


class EntryPointTests(unittest.TestCase):
    def test_bin_cos_executable_and_symlink_entry(self):
        self.assertTrue(os.access(BIN, os.X_OK))
        self.assertTrue(BIN.read_text(encoding="utf-8").startswith("#!/usr/bin/env python3"))
        with tempfile.TemporaryDirectory() as tmp:
            link = Path(tmp) / "cos"
            link.symlink_to(BIN)
            ok = subprocess.run([sys.executable, str(link), "--help"], cwd=tmp, env=_env(),
                                capture_output=True, text=True)
            bad = subprocess.run([sys.executable, str(link), "no-such-verb"], cwd=tmp, env=_env(),
                                 capture_output=True, text=True)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertIn("usage: cos", ok.stdout)
        self.assertEqual(bad.returncode, 2)
        self.assertNotIn("ModuleNotFoundError", bad.stderr)

    def test_pyproject_script_points_to_dispatcher_main(self):
        data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(data["project"]["scripts"], {"cos": "cos_command.dispatcher:main"})
        code = "import sys; from cos_command.dispatcher import main; sys.exit(main(['--help']))"
        with tempfile.TemporaryDirectory() as tmp:
            done = subprocess.run([sys.executable, "-c", code], cwd=tmp,
                                  env=_env(PYTHONPATH=str(ROOT / "src")),
                                  capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)


if __name__ == "__main__":
    unittest.main()
