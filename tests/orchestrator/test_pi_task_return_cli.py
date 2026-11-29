"""The removed collect/verify CLI redirects users to task returns and task-brief."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class PiTaskReturnCliTest(unittest.TestCase):
    def test_collect_and_verify_are_warning_only_for_legacy_arguments(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "cos"
            env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "COS_HOME": str(home)}
            for command, args, expected in (
                ("collect", ["--workspace", str(Path(tmp) / "no-task"), "--session", "s"], "returns/"),
                ("verify", ["--workspace", str(Path(tmp) / "no-task"), "--session", "s",
                            "--done-when-met", "yes", "--evidence", "e"], "task-brief"),
            ):
                with self.subTest(command=command):
                    result = subprocess.run([sys.executable, "-m", "cos_orchestrator", command, *args],
                                            cwd=tmp, env=env, text=True, capture_output=True)
                    self.assertEqual(result.returncode, 2)
                    self.assertIn("廃止", result.stderr)
                    self.assertIn(expected, result.stderr)
                    self.assertEqual(result.stdout, "")
            self.assertFalse(home.exists())

    def test_verify_help_is_a_retirement_notice_not_old_parser_help(self):
        result = subprocess.run([sys.executable, "-m", "cos_orchestrator", "verify", "--help"],
                                cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn("廃止", result.stderr)
        self.assertNotIn("usage:", result.stderr)


if __name__ == "__main__":
    unittest.main()
