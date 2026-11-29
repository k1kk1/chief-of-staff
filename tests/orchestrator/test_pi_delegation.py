"""The legacy Pi delegate module is a warning-only compatibility entry."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class PiDelegationTest(unittest.TestCase):
    def test_pi_delegate_warns_without_creating_task_state_or_launching(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "cos"
            env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "COS_HOME": str(home)}
            args = [sys.executable, "-m", "cos_orchestrator.pi_delegate", "--goal", "g",
                    "--context", "c", "--constraints", "x", "--done-when", "d"]
            result = subprocess.run(args, cwd=tmp, env=env, text=True, capture_output=True)
            self.assertEqual(result.returncode, 2)
            self.assertIn("廃止", result.stderr)
            self.assertIn("task-brief", result.stderr)
            self.assertEqual(result.stdout, "")
            self.assertFalse(home.exists())

    def test_pi_delegate_help_is_also_a_retirement_notice(self):
        result = subprocess.run([sys.executable, "-m", "cos_orchestrator.pi_delegate", "--help"],
                                cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn("廃止", result.stderr)
        self.assertEqual(result.stdout, "")


if __name__ == "__main__":
    unittest.main()
