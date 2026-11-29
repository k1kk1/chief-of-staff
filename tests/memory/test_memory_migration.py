from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from cos_memory.migration_v2 import (
    MigrationError,
    activate_staged_migration,
    prepare_migration,
)


class MigrationStagingTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.old = self.root / ".cos-memory"
        self.old.mkdir(mode=0o700)
        self.dest = self.root / ".cos"
        for name, content in {
            "config.toml": "timezone = 'UTC'\n",
            "redact.key": "synthetic-key",
            "AGENTS.local.md": "local rules",
            "user.txt": "keep me",
            "memory.toml": "old-setting",
        }.items():
            (self.old / name).write_text(content)
        (self.old / "skills").mkdir()
        (self.old / "skills" / "sample.md").write_text("skill")
        (self.old / "logs").mkdir()
        (self.old / "logs" / "run.log").write_text("log")
        db = sqlite3.connect(self.old / "companion.sqlite3")
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript("""
            CREATE TABLE knowledge(id TEXT PRIMARY KEY, body TEXT);
            CREATE TABLE skill_versions(id TEXT PRIMARY KEY, body TEXT);
            CREATE TABLE ct_items(id TEXT PRIMARY KEY, body TEXT);
            CREATE TABLE digests(id TEXT PRIMARY KEY, body TEXT);
            INSERT INTO knowledge VALUES ('k1','preserve');
            INSERT INTO skill_versions VALUES ('s1','skill-preserve');
            INSERT INTO ct_items VALUES ('main','hermes-main');
            INSERT INTO digests VALUES ('d1','legacy-digest');
        """)
        db.commit()
        # A deliberately uncheckpointed committed transaction exercises backup().
        db.execute("INSERT INTO knowledge VALUES ('wal-row','visible')")
        db.commit()
        db.close()

    def tearDown(self):
        self.temp.cleanup()

    def test_online_backup_and_candidate_preserve_content_without_schema_drop(self):
        staged = prepare_migration(legacy_home=self.old, destination=self.dest)
        self.assertEqual(staged.schema_transformed, False)
        self.assertTrue(staged.backup.is_dir())
        self.assertTrue(self.old.exists())
        self.assertEqual((staged.staging / "user.txt").read_text(), "keep me")
        self.assertEqual((staged.staging / "redact.key").stat().st_mode & 0o777, 0o600)
        self.assertTrue((staged.staging / "skills/sample.md").exists())
        for db_path in (staged.backup / "companion.sqlite3", staged.staging / "cos.sqlite3"):
            conn = sqlite3.connect(db_path)
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone(), ("ok",))
            self.assertEqual(conn.execute("SELECT body FROM knowledge WHERE id='wal-row'").fetchone(), ("visible",))
            self.assertEqual(conn.execute("SELECT body FROM ct_items WHERE id='main'").fetchone(), ("hermes-main",))
            self.assertEqual(conn.execute("SELECT body FROM digests WHERE id='d1'").fetchone(), ("legacy-digest",))
            conn.close()
        with self.assertRaises(MigrationError):
            activate_staged_migration(staged)
        self.assertFalse(self.dest.exists())

    def test_destination_collision_and_existing_backup_are_refused(self):
        self.dest.mkdir()
        with self.assertRaises(MigrationError):
            prepare_migration(legacy_home=self.old, destination=self.dest)
        self.dest.rmdir()
        (self.root / ".cos-memory.backup").mkdir()
        with self.assertRaises(MigrationError):
            prepare_migration(legacy_home=self.old, destination=self.dest)

    def test_symlink_legacy_home_and_destination_are_refused(self):
        link = self.root / "old-link"
        link.symlink_to(self.old, target_is_directory=True)
        with self.assertRaises(MigrationError):
            prepare_migration(legacy_home=link, destination=self.dest)
        dest_link = self.root / "dest-link"
        dest_link.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(MigrationError):
            prepare_migration(legacy_home=self.old, destination=dest_link)

    def test_non_directory_legacy_source_is_refused(self):
        with self.assertRaises(MigrationError):
            prepare_migration(legacy_home=self.root / "missing", destination=self.dest)

    def test_backup_failure_cleans_partial_outputs_without_touching_source(self):
        db = self.old / "companion.sqlite3"
        db.write_bytes(b"not sqlite")
        with self.assertRaises(Exception):
            prepare_migration(legacy_home=self.old, destination=self.dest)
        self.assertEqual(db.read_bytes(), b"not sqlite")
        self.assertFalse((self.root / ".cos-memory.backup").exists())
        self.assertFalse(self.dest.exists())


if __name__ == "__main__":
    unittest.main()
