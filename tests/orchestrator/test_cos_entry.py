from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BIN = ROOT / "bin" / "cos"


def _env(**extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env.update(extra)
    return env


class BinCosTests(unittest.TestCase):
    def test_help_from_other_cwd_without_pythonpath(self):
        with tempfile.TemporaryDirectory() as tmp:
            done = subprocess.run([sys.executable, str(BIN), "--help"], cwd=tmp, env=_env(),
                                  capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("usage", (done.stdout + done.stderr).lower())

    def test_symlink_entry_resolves_repo_and_keeps_exit_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            link = Path(tmp) / "cos"
            link.symlink_to(BIN)
            done = subprocess.run([sys.executable, str(link), "no-such-verb"], cwd=tmp, env=_env(),
                                  capture_output=True, text=True)
            ok = subprocess.run([sys.executable, str(link), "--help"], cwd=tmp, env=_env(),
                                capture_output=True, text=True)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertNotEqual(done.returncode, 0)
        self.assertNotIn("ModuleNotFoundError", done.stderr)

    def test_executable_with_shebang(self):
        self.assertTrue(os.access(BIN, os.X_OK))
        self.assertTrue(BIN.read_text().startswith("#!/usr/bin/env python3"))


class ScriptEntryTests(unittest.TestCase):
    def test_pyproject_script_points_to_dispatcher_main(self):
        data = tomllib.loads((ROOT / "pyproject.toml").read_text())
        self.assertEqual(data["project"]["scripts"]["cos"], "cos_command.dispatcher:main")
        self.assertEqual(data["project"]["scripts"], {"cos": "cos_command.dispatcher:main"})

    def test_script_target_importable_and_runs_from_other_cwd(self):
        code = ("import sys; from cos_command.dispatcher import main; "
                "sys.exit(main(['--help']))")
        with tempfile.TemporaryDirectory() as tmp:
            done = subprocess.run([sys.executable, "-c", code], cwd=tmp,
                                  env=_env(PYTHONPATH=str(ROOT / "src")),
                                  capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)


if __name__ == "__main__":
    unittest.main()
