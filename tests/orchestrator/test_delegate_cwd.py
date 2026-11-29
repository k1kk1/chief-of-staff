"""The removed delegate entry must not launch from any working directory."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class DelegateCwdTest(unittest.TestCase):
    def test_delegate_warns_and_does_not_launch(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "COS_HOME": str(Path(tmp) / "cos")}
            result = subprocess.run([sys.executable, "-m", "cos_orchestrator", "delegate",
                                     "--goal", "g", "--context", "c", "--constraints", "x",
                                     "--done-when", "d"], cwd=tmp, env=env, text=True, capture_output=True)
            self.assertEqual(result.returncode, 2)
            self.assertIn("廃止", result.stderr)
            self.assertIn("task-brief", result.stderr)
            self.assertEqual(result.stdout, "")
            self.assertFalse((Path(tmp) / "cos").exists())


if __name__ == "__main__":
    unittest.main()
