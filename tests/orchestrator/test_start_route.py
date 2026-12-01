"""COS-008: `cos start` picks the orchestrator from the directory it runs in; a fake orca, no agent is started."""
from __future__ import annotations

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
        (self.tmp / 'memory/config.toml').write_text(
            f'[[projects]]\nid = "alpha"\npaths = ["{self.repo}"]\nscope = "project"\n')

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

    def test_unregistered_folder_is_registered_without_a_question(self):
        other = self.tmp / "elsewhere"
        other.mkdir()
        done = self.cos_start(other)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("cos project remove elsewhere", done.stderr)
        with patch.dict(os.environ, {"HOME": str(self.tmp)}):
            self.assertEqual(projects.load(self.cos, "elsewhere").root, other)
        self.assertEqual(self.titles(), ["COS Orchestrator | elsewhere"])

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
        with (self.tmp / 'memory/config.toml').open('a') as output:
            output.write(f'[[projects]]\nid = "beta"\npaths = ["{beta}"]\nscope = "project"\n')
        done = self.cos_start(self.repo, "--project", "beta")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.titles()[-1], "COS Orchestrator | beta")

    def test_register_flag_registers_then_opens(self):
        other = self.tmp / "gamma"
        other.mkdir()
        done = self.cos_start(other, "--register", "--project", "gamma")
        self.assertEqual(done.returncode, 0, done.stderr)
        with patch.dict(os.environ, {"HOME": str(self.tmp)}):
            self.assertEqual(projects.load(self.cos, "gamma").root, other)
        self.assertEqual(self.titles(), ["COS Orchestrator | gamma"])


if __name__ == "__main__":
    unittest.main()
