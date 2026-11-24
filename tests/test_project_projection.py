from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import helpers  # noqa: F401
from ai_companion.project_projection import publish
from ai_companion.store import db, migrate


class ProjectProjectionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        # Resolve macOS /var -> /private/var and any temp-root aliases so the
        # fixture itself has no symlink ancestors.
        base = Path(self.tmp.name).resolve()
        self.conn = db.connect(base / "synthetic.sqlite3")
        self.addCleanup(self.conn.close)
        migrate.ensure_schema(self.conn)
        self.conn.execute("INSERT INTO projects VALUES('project-a','[]','project','now')")
        self.conn.execute("INSERT INTO projects VALUES('project-b','[]','project','now')")
        self.conn.execute("INSERT INTO memory_entries VALUES('a',1,'project-a','Synthetic A','published','now')")
        self.conn.execute("INSERT INTO memory_entries VALUES('b',1,'project-b','Synthetic B','published','now')")
        self.conn.execute("INSERT INTO memory_entries VALUES('g',1,'global','Synthetic global','published','now')")
        self.root = base / "managed"
        self.root.mkdir()

    def test_cross_process_reads_current_and_rebuild_drops_revoked_knowledge(self):
        current = publish(self.conn, "project-a", self.root)
        script = "from pathlib import Path; p=Path(r'''" + str(current) + "'''); print((p/'CONTEXT.md').read_text()); print((p/'manifest.json').read_text())"
        result = subprocess.run([sys.executable, "-c", script], check=True, capture_output=True, text=True,
                                env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")})
        self.assertIn("Synthetic A", result.stdout)
        self.assertNotIn("Synthetic B", result.stdout)
        self.assertNotIn("Synthetic global", result.stdout)
        self.conn.execute("UPDATE memory_entries SET status='revoked' WHERE memory_id='a'")
        publish(self.conn, "project-a", self.root)
        self.assertNotIn("Synthetic A", current.joinpath("CONTEXT.md").read_text())

    def test_rejects_symlink_in_management_root_ancestor(self):
        actual = Path(self.tmp.name).resolve() / "actual"
        actual.mkdir()
        root = actual / "managed"
        root.mkdir()
        alias = actual.parent / "managed-alias"
        alias.symlink_to(actual, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "symlink component"):
            publish(self.conn, "project-a", alias / "managed")
        self.assertFalse((root / "project-a").exists())

    def test_rejects_traversal_symlink_and_existing_current_file(self):
        for project in ("../escape", "global", ""):
            with self.assertRaises(ValueError):
                publish(self.conn, project, self.root)
        (self.root / "project-a").symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(ValueError):
            publish(self.conn, "project-a", self.root)
        (self.root / "project-a").unlink()
        (self.root / "project-a").mkdir()
        (self.root / "project-a" / "current").write_text("unmanaged")
        with self.assertRaises(FileExistsError):
            publish(self.conn, "project-a", self.root)

    def test_rejects_symlink_in_release_and_preserves_current(self):
        current = publish(self.conn, "project-a", self.root)
        old_link = os.readlink(current)
        release = current.resolve()
        outside = self.root / "outside"
        outside.mkdir()
        (release / "escape").symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "symlinks are not allowed"):
            publish(self.conn, "project-a", self.root)
        self.assertEqual(os.readlink(current), old_link)

    def test_current_replace_failure_preserves_old_current(self):
        current = publish(self.conn, "project-a", self.root)
        old_link = os.readlink(current)
        self.conn.execute("UPDATE memory_entries SET statement='Synthetic A updated' WHERE memory_id='a'")
        with patch("ai_companion.project_projection.os.replace", side_effect=OSError("synthetic replace failure")):
            with self.assertRaisesRegex(OSError, "synthetic replace failure"):
                publish(self.conn, "project-a", self.root)
        self.assertEqual(os.readlink(current), old_link)
        self.assertIn("Synthetic A", current.joinpath("CONTEXT.md").read_text())

    def test_failed_generation_preserves_old_current(self):
        current = publish(self.conn, "project-a", self.root)
        old_link = os.readlink(current)
        self.conn.execute("INSERT INTO memory_entries VALUES('huge',1,'project-a',?,'published','now')", ("x" * 2500,))
        with self.assertRaises(ValueError):
            publish(self.conn, "project-a", self.root)
        self.assertEqual(os.readlink(current), old_link)
        self.assertIn("Synthetic A", current.joinpath("CONTEXT.md").read_text())


if __name__ == "__main__":
    unittest.main()
