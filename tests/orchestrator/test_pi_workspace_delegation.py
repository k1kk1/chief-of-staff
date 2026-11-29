"""Removed Pi worktree delegation stays inert; task-workspace library is tested separately."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class PiWorkspaceDelegationTest(unittest.TestCase):
    def test_legacy_pi_workspace_invocation_does_not_touch_workspace_or_launch(self):
        with tempfile.TemporaryDirectory() as tmp:
            task = Path(tmp) / "task"
            home = Path(tmp) / "cos"
            env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "COS_HOME": str(home)}
            args = [sys.executable, "-m", "cos_orchestrator.pi_delegate", "--goal", "g",
                    "--context", "c", "--constraints", "x", "--done-when", "d",
                    "--workspace", str(task), "--repo-alias", "main"]
            result = subprocess.run(args, cwd=tmp, env=env, text=True, capture_output=True)
            self.assertEqual(result.returncode, 2)
            self.assertIn("廃止", result.stderr)
            self.assertIn("task-brief", result.stderr)
            self.assertEqual(result.stdout, "")
            self.assertFalse(task.exists())
            self.assertFalse(home.exists())

    def test_legacy_pi_workspace_help_does_not_enter_old_argument_parser(self):
        result = subprocess.run([sys.executable, "-m", "cos_orchestrator.pi_delegate", "--help"],
                                cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn("廃止", result.stderr)
        self.assertNotIn("usage:", result.stderr)


if __name__ == "__main__":
    unittest.main()
