"""schema 9（会話木の表）と移行前の控え（AIDD-063 受け入れ条件3）。一時ディレクトリだけを使う。"""

from __future__ import annotations

import os
import sqlite3
import unittest
from unittest import mock

from helpers import CompanionCase

from ai_companion.store import db, migrate


class SchemaNine(unittest.TestCase):
    def test_migration_adds_tables_and_keeps_existing_rows(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            conn = db.connect(Path(tmp) / "old.sqlite3")
            self.addCleanup(conn.close)
            migrate.ensure_schema(conn, target=8)
            conn.execute("INSERT INTO projects VALUES ('keep','[]','project','now')")
            self.assertEqual(migrate.ensure_schema(conn), (9, "migrated"))
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for name in ("ct_conversations", "ct_sources", "ct_watermarks", "ct_items", "ct_nodes", "ct_refs", "ct_projects",
                         "ct_project_members", "ct_work", "ct_views", "ct_view_entries"):
                self.assertIn(name, tables)
            self.assertEqual(conn.execute("SELECT project_id FROM projects").fetchone()[0], "keep")
            conn.execute("INSERT INTO ct_conversations VALUES ('main','now')")
            conn.execute("INSERT INTO ct_nodes (conv_id,level,idx,kind,line,line_bytes,created_at) VALUES ('main',0,0,'verbatim','a',1,'now')")
            for sql in ("UPDATE ct_nodes SET line='b'", "DELETE FROM ct_nodes"):
                with self.assertRaises(sqlite3.DatabaseError):
                    conn.execute(sql)


class BackupBeforeMigration(CompanionCase):
    def setUp(self) -> None:
        super().setUp()
        self.init()

    def to_v8(self) -> None:
        conn = self.db()
        conn.execute("UPDATE meta SET value='8' WHERE key='schema_version'")
        conn.commit()
        conn.close()
        for f in (self.home / "backups").glob("*"):
            f.unlink()

    def backups(self):
        return sorted((self.home / "backups").glob("companion-*.sqlite3"))

    def version(self, path=None) -> str:
        conn = sqlite3.connect(path or self.home / "companion.sqlite3")
        try:
            return conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0]
        finally:
            conn.close()

    def test_one_backup_whichever_command_comes_first(self):
        # 読み取り系（query_only の経路）・書き込み系（WriterLock の経路）・ct の読み書き
        for command in (("knowledge", "list"), ("status",), ("triage",), ("ct", "expand", "--id", "0", "--size", "1"), ("ct", "ingest")):
            with self.subTest(command=command):
                self.to_v8()
                self.cli(*command)
                (dest,) = self.backups()
                self.assertEqual(self.version(dest), "8")                          # 控えは移行前
                self.assertEqual(self.version(), "9")
                self.cli(*command)                                                 # 移行済みなら増えない
                self.assertEqual(len(self.backups()), 1)

    def test_init_on_old_db_makes_backup_but_new_db_and_current_db_do_not(self):
        self.assertEqual(self.backups(), [])                                       # init で作った新規 DB・移行済み DB
        self.to_v8()
        self.ok("init")
        self.assertEqual(len(self.backups()), 1)
        self.ok("init")
        self.assertEqual(len(self.backups()), 1)

    def test_backups_dir_is_created_0700_when_missing(self):
        self.to_v8()
        (self.home / "backups").rmdir()
        self.ok("knowledge", "list")
        self.assertEqual(os.stat(self.home / "backups").st_mode & 0o777, 0o700)
        self.assertEqual(len(self.backups()), 1)

    def test_no_backup_means_no_migration(self):
        self.to_v8()
        (self.home / "backups").rmdir()
        (self.home / "backups").write_text("ディレクトリでない")                    # 控えを作れない
        for command in (("knowledge", "list"), ("triage")):
            code, _, err = self.cli(*([command] if isinstance(command, str) else command))
            self.assertEqual(code, 1, err)
            self.assertIn("控え", err)
            self.assertEqual(self.version(), "8")

    def test_existing_backup_in_same_second_is_not_overwritten(self):
        self.to_v8()
        fixed = "companion-20260101T000000Z"
        keep = self.home / "backups" / f"{fixed}.sqlite3"
        keep.write_bytes(b"keep")
        with mock.patch("time.strftime", return_value=fixed):
            self.ok("knowledge", "list")
        self.assertEqual(keep.read_bytes(), b"keep")
        self.assertEqual(self.version(self.home / "backups" / f"{fixed}-1.sqlite3"), "8")

    def test_schedule_run_on_old_db_still_succeeds(self):
        self.to_v8()
        code, _, err = self.cli("schedule", "run", "--limit", "1")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.version(), "9")
        self.assertEqual(len(list((self.home / "backups").glob("auto-*.sqlite3"))), 1)


if __name__ == "__main__":
    unittest.main()
