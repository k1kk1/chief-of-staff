"""COS-012: [orca] stale_tab renames the old same-title tab when a new orchestrator is opened (fake orca only)."""
from __future__ import annotations

import contextlib
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from cos_command import start as cos_start
from cos_command.hosts.orca import OrcaAdapter
from cos_orchestrator import config, start
from . import fake_orca

ROOT = Path(__file__).resolve().parents[2]
TITLE = "COS Orchestrator | 全体"
PATTERN = "旧 | {title} {until}まで"
UPDATED = 1795399613340  # epoch ms, as orca agent list reports updatedAt
NOW = datetime(2026, 11, 29, 0, 15, tzinfo=timezone.utc)


def local(moment: datetime) -> str:
    return moment.astimezone().strftime("%m/%d %H:%M")


OLD_NAME = f"旧 | {TITLE} {local(datetime.fromtimestamp(UPDATED / 1000, timezone.utc))}まで"
OPEN = [{"orcaSessionId": "s-old", "title": TITLE, "state": "done", "updatedAt": UPDATED}]


class Fixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.cos = self.tmp / "cos"
        self.cos.mkdir()
        self.memory = self.tmp / "memory"
        (self.memory / "conversation").mkdir(parents=True)
        (self.memory / "conversation" / "index.md").write_text("- 会話: 1\n", encoding="utf-8")
        self.orca = fake_orca.install(self.tmp / "bin")
        self.env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "PATH": f"{self.tmp / 'bin'}:{os.environ['PATH']}",
                    "HOME": str(self.tmp), "COS_HOME": str(self.cos), "COS_MEMORY_HOME": str(self.memory),
                    "CHIEF_OF_STAFF_WORKSPACE_ROOT": str(self.tmp / "ws"),
                    "ORCA_LAUNCH_COUNT": str(self.tmp / "count.txt"), "ORCA_AGENTS": json.dumps(OPEN)}
        self.configure(PATTERN)

    def configure(self, pattern):
        text = '[default]\nagent = "pi"\n'
        if pattern:
            text += f"\n[orca]\nstale_tab = {json.dumps(pattern, ensure_ascii=False)}\n"
        (self.cos / "config.toml").write_text(text, encoding="utf-8")

    def calls(self, *prefix):
        return [call["argv"] for call in fake_orca.calls(self.orca) if call["argv"][:len(prefix)] == list(prefix)]

    def renames(self):
        return [argv[argv.index("--session") + 1:argv.index("--name") + 2]
                for argv in self.calls("chat", "rename")]


class LegacyStartTest(Fixture):
    """python3 -m cos_orchestrator start (the second start route) with the fake orca on PATH."""

    def run_cli(self, *args):
        return subprocess.run([sys.executable, "-m", "cos_orchestrator", "start", *args], cwd=ROOT, env=self.env,
                              text=True, capture_output=True)

    def test_new_renames_the_old_tab_then_names_the_new_one(self):
        result = self.run_cli("--new")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.renames(), [["s-old", "--name", OLD_NAME], ["synthetic-pi", "--name", TITLE]])
        self.assertEqual(len(self.calls("agent", "launch")), 1)
        self.assertEqual(self.calls("chat", "close") + self.calls("terminal", "close"), [])  # never closed

    def test_without_stale_tab_only_the_new_tab_is_named(self):
        self.configure(None)
        result = self.run_cli("--new")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.renames(), [["synthetic-pi", "--name", TITLE]])

    def test_plain_start_points_to_the_open_tab_and_renames_nothing(self):
        result = self.run_cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("already open (orca_session_id:s-old", result.stderr)
        self.assertEqual((self.calls("agent", "launch"), self.renames()), ([], []))


class CosStartTest(Fixture):
    """cos start (cos_command.start), the route the installed command runs, with the real Orca adapter."""

    def run_cos(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                mock.patch.dict(os.environ, self.env):  # the fake orca reads its agents from the environment
            code = cos_start.main(["--global", *args], env=self.env, clock=lambda: NOW,
                                  adapter_for=lambda host: OrcaAdapter(str(self.orca)),
                                  sessions=lambda: start.sessions(str(self.orca)))
        return code, err.getvalue()

    def test_new_renames_the_old_tab_then_names_the_new_one(self):
        code, err = self.run_cos("--new")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.renames(), [["s-old", "--name", OLD_NAME], ["synthetic-pi", "--name", TITLE]])
        self.assertIn(f"renamed the previous {TITLE!r}", err)

    def test_without_stale_tab_only_the_new_tab_is_named(self):
        self.configure(None)
        code, err = self.run_cos("--new")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.renames(), [["synthetic-pi", "--name", TITLE]])

    def test_plain_start_points_to_the_open_tab_and_renames_nothing(self):
        code, err = self.run_cos()
        self.assertEqual(code, 0, err)
        self.assertIn("already open", err)
        self.assertEqual((self.calls("agent", "launch"), self.renames()), ([], []))

    def test_unknown_last_use_falls_back_to_now_and_failed_rename_still_names_the_new_tab(self):
        self.env["ORCA_AGENTS"] = json.dumps([{"orcaSessionId": "orca_session_id:s-old", "title": TITLE}])
        code, err = self.run_cos("--new")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.renames()[0], ["s-old", "--name", f"旧 | {TITLE} {local(NOW)}まで"])
        self.env["ORCA_RENAME_FAIL"] = "1"
        code, err = self.run_cos("--new")
        self.assertIn("was not renamed", err)


class StaleTabConfigTest(unittest.TestCase):
    def load(self, text):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "config.toml"
            path.write_text(text, encoding="utf-8")
            return config.load(path)

    def test_pattern_is_read_and_checked(self):
        self.assertEqual(config.stale_tab(self.load(f'[orca]\nstale_tab = "{PATTERN}"\n')), PATTERN)
        self.assertIsNone(config.stale_tab(self.load("")))
        for bad in ('[orca]\nstale_tab = "{name}"\n', '[orca]\nstale_tab = ""\n', '[orca]\nstale_tab = "{"\n',
                    '[orca]\nstale_tab = 1\n', '[orca]\nother = "x"\n'):
            with self.assertRaises(ValueError):
                self.load(bad)

    def test_example_line_is_a_valid_pattern(self):
        example = (ROOT / "src" / "cos_orchestrator" / "home" / "config.example.toml").read_text(encoding="utf-8")
        [line] = [line.removeprefix("# ") for line in example.splitlines() if line.startswith("# stale_tab =")]
        self.assertEqual(config.stale_tab(self.load(f"[orca]\n{line}\n")), PATTERN)


if __name__ == "__main__":
    unittest.main()
