"""store：PRAGMA・スキーマ・移行・書き込みトランザクション・書き手のロック・hint の追記専用の経路。"""

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import helpers  # noqa: F401  sys.path の設定
from cos_memory.store import db, migrate
from cos_memory.store.migrate import SchemaError


def fresh(tmp: Path) -> sqlite3.Connection:
    conn = db.connect(tmp / "x.sqlite3")
    migrate.ensure_schema(conn)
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

    def test_schema_has_section_6_tables_without_search_index(self):
        conn = fresh(self.tmp)
        self.addCleanup(conn.close)
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        for name in ("meta", "projects", "sessions", "log_sources", "watermarks", "events", "hints", "quarantine",
                     "ingest_stats", "log_templates", "digests", "review_jobs", "audit_metrics",
                     "knowledge_proposals", "memory_entries", "skills", "skill_versions", "approvals", "provenance",
                     "projections"):
            self.assertIn(name, tables)
        self.assertNotIn("search_index", tables)   # FTS5 が未確認の環境でも P1 を動かす（P2 の移行で作成）
        self.assertTrue(all("fts5" not in (r[0] or "").lower() for r in conn.execute("SELECT sql FROM sqlite_master")))

    def test_schema_version_is_recorded_and_ensure_is_idempotent(self):
        conn = db.connect(self.tmp / "x.sqlite3")
        self.addCleanup(conn.close)
        self.assertIsNone(migrate.current_version(conn))
        self.assertEqual(migrate.ensure_schema(conn), (14, "created"))
        self.assertEqual(migrate.ensure_schema(conn), (14, "current"))
        self.assertEqual(migrate.current_version(conn), 14)
        self.assertIn("lease_token", {row[1] for row in conn.execute("PRAGMA table_info(review_jobs)")})
        self.assertIn("triage_decisions", {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")})

    def test_schema_v1_migrates_by_adding_review_lease_token(self):
        conn = db.connect(self.tmp / "old.sqlite3")
        self.addCleanup(conn.close)
        self.assertEqual(migrate.ensure_schema(conn, target=1), (1, "created"))
        self.assertNotIn("lease_token", {row[1] for row in conn.execute("PRAGMA table_info(review_jobs)")})
        self.assertEqual(migrate.ensure_schema(conn, target=2), (2, "migrated"))
        self.assertIn("lease_token", {row[1] for row in conn.execute("PRAGMA table_info(review_jobs)")})
        self.assertEqual(migrate.ensure_schema(conn), (14, "migrated"))

    def test_schema_v2_migration_preserves_existing_rows(self):
        conn = db.connect(self.tmp / "v2-preserve.sqlite3")
        self.addCleanup(conn.close)
        migrate.ensure_schema(conn, target=2)
        conn.execute("INSERT INTO projects VALUES ('keep','[]','project','now')")
        self.assertEqual(migrate.ensure_schema(conn), (14, "migrated"))
        self.assertEqual(conn.execute("SELECT project_id FROM projects").fetchone()[0], "keep")
        self.assertEqual(conn.execute("SELECT count(*) FROM triage_decisions").fetchone()[0], 0)

    def test_schema_v14_adds_chat_learn_tables_to_v12_database(self):
        conn = db.connect(self.tmp / "v12.sqlite3")
        self.addCleanup(conn.close)
        self.assertEqual(migrate.ensure_schema(conn, target=12), (12, "created"))
        self.assertIsNone(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_nodes'").fetchone())
        self.assertEqual(migrate.ensure_schema(conn), (14, "migrated"))
        self.assertIsNotNone(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_nodes'").fetchone())
        self.assertIsNotNone(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_summary_usage'").fetchone())
        self.assertIsNotNone(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_learn_jobs'").fetchone())

    def test_newer_database_is_refused(self):
        conn = fresh(self.tmp)
        self.addCleanup(conn.close)
        conn.execute("UPDATE meta SET value = '15' WHERE key = 'schema_version'")
        with self.assertRaises(SchemaError):
            migrate.ensure_schema(conn)

    def test_migrations_apply_in_order_inside_one_transaction(self):
        conn = db.connect(self.tmp / "migrate-order.sqlite3")
        self.addCleanup(conn.close)
        migrate.ensure_schema(conn, target=1)
        calls = []

        def to2(c):
            calls.append(2)
            c.execute("CREATE TABLE added2 (x)")

        def to3(c):
            calls.append(3)
            raise RuntimeError("移行の失敗")

        with self.assertRaises(RuntimeError):
            migrate.ensure_schema(conn, target=3, migrations={2: to2, 3: to3})
        self.assertEqual(calls, [2, 3])
        self.assertEqual(migrate.current_version(conn), 1)         # 失敗したらすべて戻る
        self.assertIsNone(conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'added2'").fetchone())

        self.assertEqual(migrate.ensure_schema(conn, target=2, migrations={2: to2}), (2, "migrated"))
        self.assertEqual(migrate.current_version(conn), 2)

    def test_missing_migration_is_an_error(self):
        conn = db.connect(self.tmp / "missing-migration.sqlite3")
        self.addCleanup(conn.close)
        migrate.ensure_schema(conn, target=2)
        with self.assertRaises(SchemaError):
            migrate.ensure_schema(conn, target=3, migrations={})

    def test_foreign_keys_and_checks_are_enforced(self):
        conn = fresh(self.tmp)
        self.addCleanup(conn.close)
        with self.assertRaises(sqlite3.IntegrityError):   # sessions が無い
            conn.execute("INSERT INTO events VALUES ('e', 'nosess', 'nosrc', 1, 0, 1, 'k', NULL, '{}', 0, '1', 'p')")
        with self.assertRaises(sqlite3.IntegrityError):   # CHECK
            conn.execute("INSERT INTO projects VALUES ('p', '[]', 'team', 't')")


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
                self.conn.execute("INSERT INTO projects VALUES ('p', '[]', 'bad-scope', 't')")
        self.assertIsNone(self.conn.execute("SELECT 1 FROM meta WHERE key = 'first'").fetchone())

    def test_on_conflict_do_nothing_ignores_duplicates_only(self):
        with db.write_transaction(self.conn):
            for _ in range(2):
                self.conn.execute("INSERT INTO meta VALUES ('dup', 'v') ON CONFLICT(key) DO NOTHING")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM meta WHERE key = 'dup'").fetchone()[0], 1)


class LockAndHintTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def test_writer_lock_is_exclusive_and_nonblocking(self):
        lock = self.tmp / "lock"
        with db.WriterLock(lock):
            with self.assertRaises(db.LockBusy):
                with db.WriterLock(lock):
                    self.fail("2 つ目のロックは取れない")
        with db.WriterLock(lock):   # 解放後は取れる
            pass
        self.assertEqual(oct(lock.stat().st_mode & 0o777), "0o600")

    def test_hint_append_does_not_take_the_lock_and_touches_only_hints(self):
        conn = fresh(self.tmp)
        conn.close()
        path = self.tmp / "x.sqlite3"
        with db.WriterLock(self.tmp / "lock"):    # 書き手がロックを持っていても hint は追記できる
            first = db.append_hint(path, "herdr", "pane.agent_detected", {"pane_id": "w1:p1"})
            second = db.append_hint(path, "manual", "x")
        self.assertEqual((first, second), (1, 2))
        conn = sqlite3.connect(path)
        self.addCleanup(conn.close)
        rows = conn.execute("SELECT origin, name, detail, consumed_at FROM hints ORDER BY hint_id").fetchall()
        self.assertEqual(rows[0][:2], ("herdr", "pane.agent_detected"))
        self.assertEqual(json.loads(rows[0][2]), {"pane_id": "w1:p1"})
        self.assertIsNone(rows[1][2])
        self.assertIsNone(rows[0][3])
        for table in ("events", "sessions", "log_sources", "watermarks", "quarantine", "ingest_stats"):
            self.assertEqual(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0)

    def test_hint_requires_an_initialized_database(self):
        with self.assertRaises(db.DatabaseMissing):
            db.append_hint(self.tmp / "none.sqlite3", "manual", "x")

    def test_query_only_connection_cannot_write(self):
        conn = fresh(self.tmp)
        conn.close()
        ro = db.connect(self.tmp / "x.sqlite3", query_only=True)
        self.addCleanup(ro.close)
        with self.assertRaises(sqlite3.OperationalError):
            ro.execute("INSERT INTO meta VALUES ('k', 'v')")


if __name__ == "__main__":
    unittest.main()
