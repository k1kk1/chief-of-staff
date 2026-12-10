"""store：PRAGMA・スキーマ・書き込みトランザクション・書き手のロック。"""

import sqlite3
import tempfile
import unittest
from pathlib import Path

import helpers
from cos_memory.chat.scope_mcp import open_mcp_db
from cos_memory.config import resolve_paths
from cos_memory.store import db
from cos_memory.store.schema import SCHEMA_VERSION, SchemaError, check_schema, create_schema


def fresh(tmp: Path) -> sqlite3.Connection:
    conn = db.connect(tmp / "x.sqlite3")
    create_schema(conn)
    return conn


class SchemaTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def test_pragmas(self):
        conn = db.connect(self.tmp / "x.sqlite3")
        self.addCleanup(conn.close)
        self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0], "wal")
        self.assertEqual(conn.execute("PRAGMA foreign_keys").fetchone()[0], 1)
        self.assertEqual(conn.execute("PRAGMA busy_timeout").fetchone()[0], 5000)
        self.assertEqual(conn.execute("PRAGMA synchronous").fetchone()[0], 1)   # NORMAL

    def test_create_and_check(self):
        path = self.tmp / "x.sqlite3"
        db.connect(path).close()
        self.assertFalse(check_schema(path))
        fresh(self.tmp).close()
        self.assertTrue(check_schema(path))

    def test_foreign_keys_and_checks_are_enforced(self):
        conn = fresh(self.tmp)
        self.addCleanup(conn.close)
        with self.assertRaises(sqlite3.IntegrityError):   # logs が無い
            conn.execute("INSERT INTO chat_nodes VALUES ('nolog', 0, 0, 'x', 'original', 'now')")
        with self.assertRaises(sqlite3.IntegrityError):   # CHECK
            conn.execute("INSERT INTO memory_entries VALUES ('m', 1, 'p', 'x', 'draft', 'now')")


class TransactionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.conn = fresh(Path(tmp.name))
        self.addCleanup(self.conn.close)

    def test_commit_and_rollback(self):
        with db.write_transaction(self.conn):
            self.conn.execute("INSERT INTO meta VALUES ('k', 'v')")
        self.assertEqual(self.conn.execute("SELECT value FROM meta WHERE key = 'k'").fetchone()[0], "v")
        with self.assertRaises(RuntimeError):
            with db.write_transaction(self.conn):
                self.conn.execute("INSERT INTO meta VALUES ('k2', 'v')")
                raise RuntimeError("途中で失敗")
        self.assertIsNone(self.conn.execute("SELECT 1 FROM meta WHERE key = 'k2'").fetchone())
        self.assertFalse(self.conn.in_transaction)

    def test_constraint_violation_rolls_everything_back(self):
        with self.assertRaises(sqlite3.IntegrityError):
            with db.write_transaction(self.conn):
                self.conn.execute("INSERT INTO meta VALUES ('first', '1')")
                self.conn.execute("INSERT INTO memory_entries VALUES ('m', 1, 'p', 'x', 'bad-status', 't')")
        self.assertIsNone(self.conn.execute("SELECT 1 FROM meta WHERE key = 'first'").fetchone())

    def test_on_conflict_do_nothing_ignores_duplicates_only(self):
        with db.write_transaction(self.conn):
            for _ in range(2):
                self.conn.execute("INSERT INTO meta VALUES ('dup', 'v') ON CONFLICT(key) DO NOTHING")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM meta WHERE key = 'dup'").fetchone()[0], 1)


class LockAndBackupTest(helpers.MemoryCase):
    def test_writer_lock_is_exclusive_and_nonblocking(self):
        lock = self.root / "lock"
        with db.WriterLock(lock):
            with self.assertRaises(db.LockBusy):
                with db.WriterLock(lock):
                    self.fail("2 つ目のロックは取れない")
        with db.WriterLock(lock):
            pass
        self.assertEqual(oct(lock.stat().st_mode & 0o777), "0o600")

    def test_query_only_connection_cannot_write(self):
        conn = fresh(self.root)
        conn.close()
        ro = db.connect(self.root / "x.sqlite3", query_only=True)
        self.addCleanup(ro.close)
        with self.assertRaises(sqlite3.OperationalError):
            ro.execute("INSERT INTO meta VALUES ('k', 'v')")

    def test_database_of_another_version_is_refused_and_left_untouched(self):
        self.write_config()
        path = self.home / "cos.sqlite3"
        for make in ("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT); INSERT INTO meta VALUES ('schema_version', '%d');"
                     % (SCHEMA_VERSION - 1),
                     "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT); INSERT INTO meta VALUES ('schema_version', '%d');"
                     % (SCHEMA_VERSION + 1),
                     "CREATE TABLE someone_elses (x);"):
            path.unlink(missing_ok=True)
            conn = sqlite3.connect(path)
            conn.executescript(make)
            conn.close()
            before = path.read_bytes()
            for argv in (("chat", "sync"), ("knowledge", "list"), ("knowledge", "add", "Fact.", "--project", "proj-a"),
                         ("learn",), ("learn", "--requeue", "failed", "--since", "2026-01-01T00:00:00Z")):
                with self.subTest(make=make, argv=argv):
                    code, _, err = self.cli(*argv)
                    self.assertEqual(code, 1, err)
                    self.assertIn("DB は変えていない", err)
                    self.assertEqual(path.read_bytes(), before)
            with self.assertRaises(SchemaError):
                open_mcp_db(resolve_paths())
            self.assertEqual(path.read_bytes(), before)

    def test_backup_creates_0600_copy_and_never_overwrites_existing(self):
        self.write_config()
        self.ok("knowledge", "add", "Keep me safely backed up.", "--project", "proj-a")
        out = self.ok("backup")
        self.assertIn("backup: path=", out)
        dest = self.root / "custom-backup.sqlite3"
        out2 = self.ok("backup", "--output", str(dest))
        self.assertIn(f"backup: path={dest}", out2)
        self.assertEqual(dest.stat().st_mode & 0o777, 0o600)
        copy = sqlite3.connect(dest)
        self.addCleanup(copy.close)
        self.assertEqual(copy.execute("SELECT COUNT(*) FROM memory_entries").fetchone()[0], 1)
        code, _, err = self.cli("backup", "--output", str(dest))
        self.assertEqual(code, 2)
        self.assertIn("上書きしない", err)


if __name__ == "__main__":
    unittest.main()
