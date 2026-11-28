"""COS-010: `cos delegate` without --workspace targets the repository it runs in, not this checkout."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from cos_orchestrator import delegate

from . import fake_orca

ROOT = Path(__file__).resolve().parents[2]
GIT = {"GIT_AUTHOR_NAME": "Synthetic", "GIT_AUTHOR_EMAIL": "synthetic@example.invalid",
       "GIT_COMMITTER_NAME": "Synthetic", "GIT_COMMITTER_EMAIL": "synthetic@example.invalid"}


class DelegateCwdTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name).resolve()
        self.repo = self.tmp / "other"
        (self.repo / "sub").mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        (self.repo / "sub" / "new.txt").write_text("x\n", encoding="utf-8")
        self.cos = self.tmp / "cos"
        self.cos.mkdir()
        (self.cos / "config.toml").write_text('[default]\nagent = "pi"\n', encoding="utf-8")
        self.orca = fake_orca.install(self.tmp / "bin")

    def test_current_root_is_the_git_top_or_the_folder(self):
        self.assertEqual(delegate.current_root(self.repo / "sub"), self.repo)
        outside = self.tmp / "plain"
        outside.mkdir()
        self.assertEqual(delegate.current_root(outside), outside)

    def test_delegate_launches_in_the_cwd_repository_with_its_git_status(self):
        env = {**os.environ, **GIT, "PYTHONPATH": str(ROOT / "src"), "COS_HOME": str(self.cos),
               "COS_MEMORY_HOME": str(self.tmp / "mem"), "PATH": f"{self.tmp / 'bin'}:{os.environ['PATH']}"}
        result = subprocess.run([sys.executable, "-m", "cos_orchestrator", "delegate", "--goal", "g",
                                 "--context", "c", "--constraints", "k", "--done-when", "d"],
                                cwd=self.repo / "sub", env=env, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        launch = [call for call in fake_orca.calls(self.orca) if call["argv"][:2] == ["agent", "launch"]][-1]
        self.assertEqual(Path(launch["cwd"]).resolve(), self.repo)
        prompt = launch["argv"][launch["argv"].index("--prompt") + 1]
        self.assertIn("?? sub/new.txt", prompt)
        self.assertNotIn("src/cos_orchestrator", prompt)


if __name__ == "__main__":
    unittest.main()
