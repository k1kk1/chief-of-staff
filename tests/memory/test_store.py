"""store：PRAGMA・スキーマ・移行・書き込みトランザクション・書き手のロック。"""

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
        for name in ("meta", "projects", "sessions", "log_sources", "watermarks", "events", "quarantine",
                     "ingest_stats", "log_templates", "digests", "review_jobs", "audit_metrics",
                     "knowledge_proposals", "memory_entries", "skills", "skill_versions", "approvals", "provenance",
                     "projections"):
            self.assertIn(name, tables)
        self.assertNotIn("hints", tables)
        self.assertNotIn("fold_queue", tables)
        self.assertNotIn("herdr_pane_id", {r[1] for r in conn.execute("PRAGMA table_info(sessions)")})
        self.assertNotIn("search_index", tables)   # FTS5 が未確認の環境でも P1 を動かす（P2 の移行で作成）
        self.assertTrue(all("fts5" not in (r[0] or "").lower() for r in conn.execute("SELECT sql FROM sqlite_master")))

    def test_schema_version_is_recorded_and_ensure_is_idempotent(self):
        conn = db.connect(self.tmp / "x.sqlite3")
        self.addCleanup(conn.close)
        self.assertIsNone(migrate.current_version(conn))
        self.assertEqual(migrate.ensure_schema(conn), (15, "created"))
        self.assertEqual(migrate.ensure_schema(conn), (15, "current"))
        self.assertEqual(migrate.current_version(conn), 15)
        self.assertIn("lease_token", {row[1] for row in conn.execute("PRAGMA table_info(review_jobs)")})
        self.assertIn("triage_decisions", {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")})

    def test_schema_v1_migrates_by_adding_review_lease_token(self):
        conn = db.connect(self.tmp / "old.sqlite3")
        self.addCleanup(conn.close)
        self.assertEqual(migrate.ensure_schema(conn, target=1), (1, "created"))
        self.assertNotIn("lease_token", {row[1] for row in conn.execute("PRAGMA table_info(review_jobs)")})
        self.assertEqual(migrate.ensure_schema(conn, target=2), (2, "migrated"))
        self.assertIn("lease_token", {row[1] for row in conn.execute("PRAGMA table_info(review_jobs)")})
        self.assertEqual(migrate.ensure_schema(conn), (15, "migrated"))

    def test_schema_v2_migration_preserves_existing_rows(self):
        conn = db.connect(self.tmp / "v2-preserve.sqlite3")
        self.addCleanup(conn.close)
        migrate.ensure_schema(conn, target=2)
        conn.execute("INSERT INTO projects VALUES ('keep','[]','project','now')")
        self.assertEqual(migrate.ensure_schema(conn), (15, "migrated"))
        self.assertEqual(conn.execute("SELECT project_id FROM projects").fetchone()[0], "keep")
        self.assertEqual(conn.execute("SELECT count(*) FROM triage_decisions").fetchone()[0], 0)

    def test_schema_v14_adds_chat_learn_tables_to_v12_database(self):
        conn = db.connect(self.tmp / "v12.sqlite3")
        self.addCleanup(conn.close)
        self.assertEqual(migrate.ensure_schema(conn, target=12), (12, "created"))
        self.assertIsNone(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_nodes'").fetchone())
        self.assertEqual(migrate.ensure_schema(conn), (15, "migrated"))
        self.assertIsNotNone(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_nodes'").fetchone())
        self.assertIsNotNone(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_summary_usage'").fetchone())
        self.assertIsNotNone(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_learn_jobs'").fetchone())

    def test_schema_v15_drops_legacy_hints_fold_queue_and_herdr_pane_id_preserving_rows(self):
        conn = db.connect(self.tmp / "v14-legacy.sqlite3")
        self.addCleanup(conn.close)
        self.assertEqual(migrate.ensure_schema(conn, target=14), (14, "created"))
        with db.write_transaction(conn):
            conn.execute("ALTER TABLE sessions ADD COLUMN herdr_pane_id TEXT")
            conn.execute(
                "CREATE TABLE hints (hint_id INTEGER PRIMARY KEY, origin TEXT NOT NULL, "
                "name TEXT NOT NULL, detail TEXT, received_at TEXT NOT NULL, consumed_at TEXT)"
            )
            conn.execute(
                "INSERT INTO hints (origin, name, detail, received_at) "
                "VALUES ('herdr', 'pane.agent_status_changed', NULL, '2026-01-01T00:00:00Z')"
            )
            conn.execute(
                "CREATE TABLE fold_queue (log_id TEXT NOT NULL, level INTEGER NOT NULL, "
                "node_index INTEGER NOT NULL, priority INTEGER NOT NULL, "
                "attempts INTEGER NOT NULL DEFAULT 0, next_attempt_at TEXT, failure_reason TEXT, "
                "PRIMARY KEY(log_id, level, node_index))"
            )
            conn.execute(
                "INSERT INTO fold_queue (log_id, level, node_index, priority) "
                "VALUES ('log:1', 1, 0, 1)"
            )
            conn.execute("INSERT INTO projects VALUES ('p1', '[\"/work/p1\"]', 'project', '2026-01-01T00:00:00Z')")
            conn.execute(
                "INSERT INTO sessions "
                "(session_id, agent_kind, native_session_id, project_id, cwd, status, "
                "herdr_pane_id, first_seen_at, last_seen_at) "
                "VALUES ('sess:1', 'codex', 'nat-1', 'p1', '/work/p1', 'active', "
                "'%42', '2026-01-01T00:00:00Z', '2026-01-01T00:00:01Z')"
            )
        tables_before = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertIn("hints", tables_before)
        self.assertIn("fold_queue", tables_before)
        self.assertIn("herdr_pane_id", {r[1] for r in conn.execute("PRAGMA table_info(sessions)")})

        self.assertEqual(migrate.ensure_schema(conn), (15, "migrated"))
        tables_after = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertNotIn("hints", tables_after)
        self.assertNotIn("fold_queue", tables_after)
        self.assertNotIn("herdr_pane_id", {r[1] for r in conn.execute("PRAGMA table_info(sessions)")})
        row = conn.execute(
            "SELECT session_id, agent_kind, native_session_id, project_id, cwd, status, first_seen_at, last_seen_at "
            "FROM sessions WHERE session_id = 'sess:1'"
        ).fetchone()
        self.assertEqual(
            tuple(row),
            ("sess:1", "codex", "nat-1", "p1", "/work/p1", "active", "2026-01-01T00:00:00Z", "2026-01-01T00:00:01Z"),
        )
        self.assertEqual(
            conn.execute("SELECT project_id FROM projects WHERE project_id = 'p1'").fetchone()[0],
            "p1",
        )
        self.assertEqual(migrate.ensure_schema(conn), (15, "current"))
        migrate._drop_legacy_herdr_and_fold_queue(conn)

    def test_newer_database_is_refused(self):
        conn = fresh(self.tmp)
        self.addCleanup(conn.close)
        conn.execute("UPDATE meta SET value = '16' WHERE key = 'schema_version'")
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
