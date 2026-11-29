"""COS-008: `cos start` picks the orchestrator from the directory it runs in; a fake orca, no agent is started."""
from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from cos_command import start
from cos_orchestrator import projects
from . import fake_orca
from .test_cos_start import FakeAdapter

ROOT = Path(__file__).resolve().parents[2]
COS = ROOT / "bin" / "cos"


class StartRouteTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name).resolve()
        self.cos = self.tmp / "cos"
        (self.cos / "projects").mkdir(parents=True)
        (self.cos / "config.toml").write_text('[default]\nagent = "pi"\n', encoding="utf-8")
        self.orca = fake_orca.install(self.tmp / "bin")
        self.env = {**os.environ, "PATH": f"{self.tmp / 'bin'}:{os.environ['PATH']}", "HOME": str(self.tmp),
                    "COS_HOME": str(self.cos), "COS_MEMORY_HOME": str(self.tmp / "memory"),
                    "CHIEF_OF_STAFF_WORKSPACE_ROOT": str(self.tmp / "ws"),
                    "ORCA_LAUNCH_COUNT": str(self.tmp / "count.txt"),
                    "GIT_AUTHOR_NAME": "Synthetic", "GIT_AUTHOR_EMAIL": "synthetic@example.invalid",
                    "GIT_COMMITTER_NAME": "Synthetic", "GIT_COMMITTER_EMAIL": "synthetic@example.invalid"}
        self.env.pop("PYTHONPATH", None)
        self.repo = self.tmp / "src" / "alpha"
        (self.repo / "pkg").mkdir(parents=True)
        self.git("init", "-q")
        self.git("commit", "-q", "--allow-empty", "-m", "init")
        (self.cos / "projects" / "alpha.md").write_text(f"# Alpha\n- ルート: {self.repo}\n", encoding="utf-8")
        fake_orca.finish_setup(self.cos, self.tmp / "memory")

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), *args], check=True, env=self.env, capture_output=True)

    def cos_start(self, cwd, *args):
        return subprocess.run([sys.executable, str(COS), "start", *args], cwd=cwd, env=self.env, text=True,
                              capture_output=True, stdin=subprocess.DEVNULL)

    def calls(self, *prefix):
        return [c["argv"] for c in fake_orca.calls(self.orca) if c["argv"][:len(prefix)] == list(prefix)]

    def titles(self):
        return [argv[-2] for argv in self.calls("chat", "rename")]

    def test_inside_registered_root_opens_that_project(self):
        done = self.cos_start(self.repo / "pkg")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.titles(), ["COS Orchestrator | alpha"])
        launch = self.calls("agent", "launch")[0]
        self.assertIn(f"path:{self.cos / 'projects' / 'alpha'}", launch)

    def test_worktree_of_registered_repo_opens_that_project(self):
        tree = self.tmp / "trees" / "alpha-feature"
        self.git("worktree", "add", "-q", "-b", "feature", str(tree))
        done = self.cos_start(tree)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.titles(), ["COS Orchestrator | alpha"])

    def test_open_project_tab_is_reused_not_doubled(self):
        self.env["ORCA_AGENTS"] = json.dumps([{"title": "COS Orchestrator | alpha", "orcaSessionId": "s-9",
                                               "state": "idle"}])
        done = self.cos_start(self.repo)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("s-9", done.stderr)
        self.assertEqual(self.calls("agent", "launch"), [])

    def test_unregistered_folder_without_terminal_stops_with_guidance(self):
        other = self.tmp / "elsewhere"
        other.mkdir()
        done = self.cos_start(other)
        self.assertEqual(done.returncode, 2)
        self.assertIn("cos start --register", done.stderr)
        self.assertIn("cos start --global", done.stderr)
        self.assertEqual((self.calls("agent", "launch"), sorted(p.name for p in (self.cos / "projects").iterdir())),
                         ([], ["alpha.md"]))

    def test_global_flag_opens_global_even_inside_a_project(self):
        done = self.cos_start(self.repo, "--global")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.titles(), ["COS Orchestrator | 全体"])

    def test_cos_home_is_global_and_project_flag_still_wins(self):
        done = self.cos_start(self.cos)
        self.assertEqual((done.returncode, self.titles()), (0, ["COS Orchestrator | 全体"]), done.stderr)
        beta = self.tmp / "src" / "beta"
        beta.mkdir()
        (self.cos / "projects" / "beta.md").write_text(f"# Beta\n- ルート: {beta}\n", encoding="utf-8")
        done = self.cos_start(self.repo, "--project", "beta")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.titles()[-1], "COS Orchestrator | beta")

    def test_register_flag_registers_then_opens(self):
        other = self.tmp / "gamma"
        other.mkdir()
        done = self.cos_start(other, "--register", "--project", "gamma")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(projects.load(self.cos, "gamma").root, other)
        self.assertEqual(self.titles(), ["COS Orchestrator | gamma"])


class InteractiveRouteTest(unittest.TestCase):
    """The question for an unregistered folder, answered by a scripted `ask`."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name).resolve()
        self.home = self.tmp / "cos"
        self.home.mkdir()
        (self.home / "config.toml").write_text('[default]\nagent = "pi"\n', encoding="utf-8")
        self.env = {"HOME": str(self.tmp), "COS_HOME": str(self.home), "COS_MEMORY_HOME": str(self.tmp / "mem"),
                    "CHIEF_OF_STAFF_WORKSPACE_ROOT": str(self.tmp / "ws")}
        self.folder = self.tmp / "Delta App"
        self.folder.mkdir()

    def run_cos(self, answers):
        answers = list(answers)
        adapter = FakeAdapter()
        with (patch.dict(os.environ, self.env, clear=True),
              contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO())):
            code = start.main([], env=self.env, adapter_for=lambda host: adapter, sessions=lambda: {},
                              orca_folder=lambda path: None, cwd=self.folder, ask=lambda prompt: answers.pop(0))
        return code, adapter

    def test_answer_register_writes_registration_and_opens_project(self):
        code, adapter = self.run_cos(["1", ""])
        self.assertEqual(code, 0)
        self.assertEqual(projects.load(self.home, "delta-app").root, self.folder)
        self.assertEqual(adapter.renamed, ["COS Orchestrator | delta-app"])

    def test_register_keeps_unrelated_outer_home_memory_sentinel_unchanged(self):
        original = self.tmp / "original-home" / ".cos" / "memory.toml"
        original.parent.mkdir(parents=True)
        sentinel = '[[projects]]\nid = "protected"\npaths = ["/protected"]\nscope = "project"\n'
        original.write_text(sentinel, encoding="utf-8")
        memory = Path(self.env["COS_MEMORY_HOME"])
        memory.mkdir()
        (memory / "config.toml").write_text('[general]\ntimezone = "UTC"\n', encoding="utf-8")

        code, _ = self.run_cos(["1", ""])

        self.assertEqual(code, 0)
        self.assertEqual(original.read_text(encoding="utf-8"), sentinel)
        self.assertIn('id = "delta-app"', (memory / "config.toml").read_text(encoding="utf-8"))

    def test_answer_global_opens_global_without_registering(self):
        code, adapter = self.run_cos(["2"])
        self.assertEqual((code, adapter.renamed), (0, ["COS Orchestrator | 全体"]))
        self.assertFalse((self.home / "projects").exists())

    def test_other_answer_starts_nothing(self):
        code, adapter = self.run_cos(["q"])
        self.assertEqual((code, adapter.started), (1, []))


if __name__ == "__main__":
    unittest.main()
