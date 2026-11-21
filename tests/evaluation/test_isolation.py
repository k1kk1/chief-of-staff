import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import isolation

ROOT = Path(__file__).resolve().parent


class IsolationTests(unittest.TestCase):
    def test_local_persona_input_and_protected_reads(self):
        result = isolation.run_isolated([
            sys.executable,
            str(ROOT / "stub_persona.py"),
            str(ROOT / "run_input.json"),
        ])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("input read; answer key/Git/network denied", result.stdout)

    def test_missing_os_boundary_fails_closed(self):
        with patch.object(isolation.sys, "platform", "linux"):
            with self.assertRaisesRegex(RuntimeError, "refusing unsandboxed"):
                isolation.run_isolated([sys.executable, "-c", "pass"])

    def test_missing_answer_key_fails_before_launch(self):
        with patch.object(isolation, "KEY", ROOT / "missing-answer-key.json"):
            with patch.object(isolation.subprocess, "run") as launch:
                with self.assertRaisesRegex(RuntimeError, "answer key unavailable"):
                    isolation.run_isolated([sys.executable, "-c", "pass"])
                launch.assert_not_called()

    def test_non_regular_answer_key_fails_before_launch(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch.object(isolation, "KEY", Path(temp_dir)):
                with patch.object(isolation.subprocess, "run") as launch:
                    with self.assertRaisesRegex(RuntimeError, "not a regular file"):
                        isolation.run_isolated([sys.executable, "-c", "pass"])
                    launch.assert_not_called()

    def test_invalid_command_fails_before_launch(self):
        with self.assertRaisesRegex(ValueError, "argv sequence"):
            isolation.run_isolated("python3 -c pass")


if __name__ == "__main__":
    unittest.main()
