"""Synthetic safety checks for check.sh environment isolation."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class CheckRunnerIsolationTests(unittest.TestCase):
    def run_runner(self, *, status: int = 0, interrupt: bool = False):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            original_home = base / "original-home"
            original_home.mkdir()
            sentinel = original_home / ".cos" / "memory.toml"
            sentinel.parent.mkdir()
            sentinel.write_text('[[projects]]\nid = "protected"\n', encoding="utf-8")
            bin_dir = base / "bin"
            bin_dir.mkdir()
            capture = base / "captured.jsonl"
            fake_python = bin_dir / "python3"
            fake_python.write_text(
                f"#!{os.sys.executable}\n"
                "import json, os, sys\n"
                f"with open({str(capture)!r}, 'a', encoding='utf-8') as f:\n"
                " json.dump({k: os.environ.get(k) for k in ('HOME','COS_HOME','COS_MEMORY_HOME','CODEX_HOME','AI_COMPANION_HOME','XDG_DATA_HOME','CHIEF_OF_STAFF_WORKSPACE_ROOT','PYTHONPATH')}, f); f.write('\\n')\n"
                + ("os.kill(os.getppid(), 15)\n" if interrupt else f"sys.exit({status})\n"),
                encoding="utf-8",
            )
            fake_python.chmod(0o755)
            inherited = {
                **os.environ,
                "HOME": str(original_home),
                "COS_HOME": str(original_home / ".cos"),
                "COS_MEMORY_HOME": str(original_home / ".cos"),
                "CODEX_HOME": str(original_home / ".codex"),
                "AI_COMPANION_HOME": str(original_home / ".legacy"),
                "XDG_DATA_HOME": str(original_home / ".local" / "share"),
                "CHIEF_OF_STAFF_WORKSPACE_ROOT": str(original_home / "workspaces"),
                "PYTHONPATH": "existing-python-path",
                "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
            }
            proc = subprocess.run(["bash", str(ROOT / "check.sh")], cwd=base, env=inherited,
                                  capture_output=True, text=True, timeout=30)
            rows = [json.loads(line) for line in capture.read_text(encoding="utf-8").splitlines()]
            return proc, rows, sentinel.read_text(encoding="utf-8")

    def test_uses_temporary_homes_and_preserves_pythonpath_and_outer_sentinel(self):
        proc, rows, sentinel = self.run_runner()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(len(rows), 2)
        for row in rows:
            for key in ("HOME", "COS_HOME", "COS_MEMORY_HOME", "CODEX_HOME"):
                self.assertTrue(row[key])
                self.assertNotIn("original-home", row[key])
            for key in ("AI_COMPANION_HOME", "XDG_DATA_HOME", "CHIEF_OF_STAFF_WORKSPACE_ROOT"):
                self.assertIsNone(row[key])
            self.assertEqual(row["PYTHONPATH"], "src:existing-python-path")
        self.assertEqual(sentinel, '[[projects]]\nid = "protected"\n')

    def test_failure_cleans_only_runner_temporary_home(self):
        proc, rows, sentinel = self.run_runner(status=7)
        self.assertEqual(proc.returncode, 7)
        self.assertEqual(len(rows), 1)
        self.assertFalse(Path(rows[0]["HOME"]).exists())
        self.assertEqual(sentinel, '[[projects]]\nid = "protected"\n')

    def test_termination_cleans_runner_temporary_home(self):
        proc, rows, sentinel = self.run_runner(interrupt=True)
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(len(rows), 1)
        self.assertFalse(Path(rows[0]["HOME"]).exists())
        self.assertEqual(sentinel, '[[projects]]\nid = "protected"\n')


if __name__ == "__main__":
    unittest.main()
