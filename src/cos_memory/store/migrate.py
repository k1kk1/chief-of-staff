"""schema_version による移行（詳細設計 §4・§6）。

schema_version 1：schema.sql の全体（search_index を除く）。schema_version 2：review lease fencing。FTS5 は未確認環境があるため作成しない。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Callable, Mapping

from .db import write_transaction

SCHEMA_VERSION = 15


def _create_conversation_tables(conn: sqlite3.Connection) -> None:
    """schema 8 -> 9: preserve historical conversation-tree DDL for existing DB upgrades."""
    for stmt in (
        """CREATE TABLE IF NOT EXISTS ct_conversations (
            conv_id TEXT PRIMARY KEY, created_at TEXT NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS ct_sources (
            source_key TEXT PRIMARY KEY, kind TEXT NOT NULL CHECK (kind IN ('hermes')), created_at TEXT NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS ct_source_metadata (
            source_key TEXT PRIMARY KEY REFERENCES ct_sources(source_key),
            adapter_kind TEXT NOT NULL CHECK (adapter_kind IN ('hermes','claude_jsonl')),
            fingerprint TEXT, byte_offset INTEGER NOT NULL DEFAULT 0)""",
        """CREATE TABLE IF NOT EXISTS ct_watermarks (
            source_key TEXT PRIMARY KEY REFERENCES ct_sources(source_key),
            last_rowid INTEGER NOT NULL, fingerprint TEXT, updated_at TEXT NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS ct_items (
            conv_id TEXT NOT NULL REFERENCES ct_conversations(conv_id),
            seq INTEGER NOT NULL CHECK (seq >= 0),
            source_key TEXT NOT NULL REFERENCES ct_sources(source_key),
            session_id TEXT NOT NULL, message_uid TEXT NOT NULL, part TEXT NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('user','assistant','delegate','return')),
            occurred_at TEXT NOT NULL, appended_at TEXT NOT NULL,
            content_hash TEXT NOT NULL, byte_len INTEGER NOT NULL,
            late INTEGER NOT NULL DEFAULT 0 CHECK (late IN (0,1)),
            PRIMARY KEY (conv_id, seq),
            UNIQUE (source_key, session_id, message_uid, part))""",
        """CREATE TABLE IF NOT EXISTS ct_nodes (
            conv_id TEXT NOT NULL REFERENCES ct_conversations(conv_id),
            level INTEGER NOT NULL CHECK (level >= 0), idx INTEGER NOT NULL CHECK (idx >= 0),
            kind TEXT NOT NULL CHECK (kind IN ('verbatim','summary','concat','omitted')),
            line TEXT NOT NULL, line_bytes INTEGER NOT NULL,
            reason TEXT CHECK (reason IS NULL OR reason IN ('source_gone','source_changed','redaction_overflow')),
            provider TEXT, model TEXT, effort TEXT, created_at TEXT NOT NULL,
            PRIMARY KEY (conv_id, level, idx))""",
        """CREATE TRIGGER IF NOT EXISTS ct_nodes_no_update BEFORE UPDATE ON ct_nodes
            BEGIN SELECT RAISE(ABORT, 'ct_nodes は書き換えない'); END""",
        """CREATE TRIGGER IF NOT EXISTS ct_nodes_no_delete BEFORE DELETE ON ct_nodes
            BEGIN SELECT RAISE(ABORT, 'ct_nodes は削除しない'); END""",
        """CREATE TABLE IF NOT EXISTS ct_refs (
            conv_id TEXT NOT NULL, seq INTEGER NOT NULL, ordinal INTEGER NOT NULL,
            ref_type TEXT NOT NULL CHECK (ref_type IN ('knowledge','task','log')),
            ref_id TEXT NOT NULL, version TEXT, range_start INTEGER, range_end INTEGER, ident TEXT,
            PRIMARY KEY (conv_id, seq, ordinal))""",
        "CREATE INDEX IF NOT EXISTS ct_refs_by_ref ON ct_refs (ref_type, ref_id, version)",
        """CREATE TABLE IF NOT EXISTS ct_projects (
            conv_id TEXT NOT NULL, level INTEGER NOT NULL, idx INTEGER NOT NULL, rule_version TEXT NOT NULL,
            state TEXT NOT NULL CHECK (state IN ('unknown','none','set')),
            PRIMARY KEY (conv_id, level, idx, rule_version))""",
        """CREATE TABLE IF NOT EXISTS ct_project_members (
            conv_id TEXT NOT NULL, level INTEGER NOT NULL, idx INTEGER NOT NULL, rule_version TEXT NOT NULL,
            project_id TEXT NOT NULL,
            PRIMARY KEY (conv_id, level, idx, rule_version, project_id))""",
        """CREATE TABLE IF NOT EXISTS ct_work (
            conv_id TEXT NOT NULL, level INTEGER NOT NULL, idx INTEGER NOT NULL,
            state TEXT NOT NULL CHECK (state IN ('ready','retry_wait','failed')),
            attempts INTEGER NOT NULL DEFAULT 0, next_attempt_at TEXT, last_error TEXT,
            created_at TEXT NOT NULL,
            PRIMARY KEY (conv_id, level, idx))""",
        """CREATE TABLE IF NOT EXISTS ct_views (
            view_id INTEGER PRIMARY KEY, conv_id TEXT NOT NULL, total INTEGER NOT NULL,
            size INTEGER NOT NULL, body TEXT NOT NULL, created_at TEXT NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS ct_view_entries (
            view_id INTEGER NOT NULL REFERENCES ct_views(view_id), ord INTEGER NOT NULL,
            level INTEGER NOT NULL, idx INTEGER NOT NULL, pending INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (view_id, ord))""",
    ):
        conn.execute(stmt)

def _add_review_lease_token(conn: sqlite3.Connection) -> None:
    conn.execute("ALTER TABLE review_jobs ADD COLUMN lease_token TEXT")


# バージョン → 1 つ前のバージョンから上げる関数。
MIGRATIONS: dict[int, Callable[[sqlite3.Connection], None]] = {2: _add_review_lease_token}

def _add_triage_decisions(conn: sqlite3.Connection) -> None:
    conn.execute("""CREATE TABLE triage_decisions (
        decision_key TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions,
        first_event_id TEXT NOT NULL, last_event_id TEXT NOT NULL, policy_version TEXT NOT NULL,
        candidate INTEGER NOT NULL CHECK(candidate IN (0,1)), score REAL NOT NULL,
        reasons TEXT NOT NULL, created_at TEXT NOT NULL)""")

MIGRATIONS[3] = _add_triage_decisions


def _add_knowledge_tombstones(conn: sqlite3.Connection) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS knowledge_tombstones (knowledge_id TEXT PRIMARY KEY, deleted_at TEXT NOT NULL, reason TEXT NOT NULL)")

MIGRATIONS[4] = _add_knowledge_tombstones


def _add_knowledge_exclusions(conn: sqlite3.Connection) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS knowledge_exclusions (
        knowledge_id TEXT PRIMARY KEY, actor TEXT NOT NULL, reason TEXT NOT NULL, excluded_at TEXT NOT NULL
    )""")

MIGRATIONS[5] = _add_knowledge_exclusions


def _add_knowledge_quarantine(conn: sqlite3.Connection) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS knowledge_quarantine (
        proposal_id TEXT PRIMARY KEY REFERENCES knowledge_proposals(proposal_id),
        reason TEXT NOT NULL, quarantined_at TEXT NOT NULL
    )""")
    # Legacy pending rows have no reliable distinction between uncertainty and
    # human-requested approval; quarantine them without changing proposal history.
    conn.execute("""INSERT INTO knowledge_quarantine(proposal_id,reason,quarantined_at)
        SELECT proposal_id,'legacy_pending_approval',created_at
        FROM knowledge_proposals WHERE state='pending_approval'""")

MIGRATIONS[6] = _add_knowledge_quarantine

def _add_knowledge_origins(conn: sqlite3.Connection) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS knowledge_origins (
        knowledge_id TEXT NOT NULL, version INTEGER NOT NULL,
        origin TEXT NOT NULL CHECK (origin IN ('manual','auto')),
        author TEXT NOT NULL, note TEXT, created_at TEXT NOT NULL,
        PRIMARY KEY (knowledge_id, version)
    )""")
    # 既存の版はすべて自動で作られたものとして埋める。
    conn.execute("INSERT OR IGNORE INTO knowledge_origins(knowledge_id,version,origin,author,note,created_at) SELECT memory_id,version,'auto','auto',NULL,created_at FROM memory_entries")
    conn.execute("INSERT OR IGNORE INTO knowledge_origins(knowledge_id,version,origin,author,note,created_at) SELECT skill_id,version,'auto','auto',NULL,created_at FROM skill_versions")

MIGRATIONS[7] = _add_knowledge_origins


def _add_origin_provider_model(conn: sqlite3.Connection) -> None:
    columns = {row[1] for row in conn.execute("PRAGMA table_info(knowledge_origins)")}
    for column in ("provider", "model", "effort"):
        if column not in columns:
            conn.execute(f"ALTER TABLE knowledge_origins ADD COLUMN {column} TEXT")

MIGRATIONS[8] = _add_origin_provider_model

# schema 9：会話木の表（既存の表と行は変えない）
MIGRATIONS[9] = _create_conversation_tables


def _add_conversation_source_metadata(conn: sqlite3.Connection) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS ct_source_metadata (
        source_key TEXT PRIMARY KEY REFERENCES ct_sources(source_key),
        adapter_kind TEXT NOT NULL CHECK (adapter_kind IN ('hermes','claude_jsonl')),
        fingerprint TEXT, byte_offset INTEGER NOT NULL DEFAULT 0)""")
    conn.execute("INSERT OR IGNORE INTO ct_source_metadata(source_key,adapter_kind) SELECT source_key,'hermes' FROM ct_sources")

MIGRATIONS[10] = _add_conversation_source_metadata


def _add_pi_registry(conn: sqlite3.Connection) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS ct_pi_registry (
        path TEXT PRIMARY KEY, conv_id TEXT NOT NULL, session_id TEXT NOT NULL, leaf_id TEXT,
        source_key TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL)""")

MIGRATIONS[11] = _add_pi_registry


def _add_chat_tables(conn: sqlite3.Connection) -> None:
    from ..chat.store import ensure_schema as create_chat_tables
    create_chat_tables(conn)

MIGRATIONS[12] = _add_chat_tables


def _add_chat_view_tables(conn: sqlite3.Connection) -> None:
    from ..chat.view import ensure_schema
    ensure_schema(conn)

MIGRATIONS[13] = _add_chat_view_tables


def _add_chat_learn_tables(conn: sqlite3.Connection) -> None:
    from ..chat.store import ensure_schema as ensure_chat_schema
    from ..chat.segment import ensure_schema as ensure_learn_schema
    ensure_chat_schema(conn)
    ensure_learn_schema(conn)

MIGRATIONS[14] = _add_chat_learn_tables


def _drop_legacy_herdr_and_fold_queue(conn: sqlite3.Connection) -> None:
    conn.execute("DROP TABLE IF EXISTS hints")
    conn.execute("DROP TABLE IF EXISTS fold_queue")
    columns = {row[1] for row in conn.execute("PRAGMA table_info(sessions)")}
    if "herdr_pane_id" in columns:
        conn.execute("ALTER TABLE sessions DROP COLUMN herdr_pane_id")


MIGRATIONS[15] = _drop_legacy_herdr_and_fold_queue

SCHEMA_PATH = Path(__file__).with_name("schema.sql")


class SchemaError(Exception):
    """DB のスキーマがこのコードより新しい・壊れているなど（終了コード 1）。"""


def iter_statements(sql_text: str):
    """SQL の文字列を 1 文ずつに分ける（トランザクション内で executescript の暗黙の COMMIT を避けるため）。"""
    buf = ""
    for line in sql_text.splitlines(keepends=True):
        buf += line
        if sqlite3.complete_statement(buf):
            stmt = buf.strip()
            buf = ""
            if stmt:
                yield stmt
    if buf.strip():
        yield buf.strip()


def current_version(conn: sqlite3.Connection) -> int | None:
    """meta.schema_version。meta が無い（未初期化）なら None。"""
    has_meta = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'"
    ).fetchone()
    if not has_meta:
        return None
    row = conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
    if row is None:
        raise SchemaError("meta に schema_version が無い")
    try:
        return int(row["value"])
    except ValueError:
        raise SchemaError(f"schema_version が整数でない: {row['value']!r}") from None


def ensure_schema(
    conn: sqlite3.Connection,
    *,
    target: int = SCHEMA_VERSION,
    migrations: Mapping[int, Callable[[sqlite3.Connection], None]] | None = None,
) -> tuple[int, str]:
    """未初期化なら schema.sql で作成 古ければ移行する。戻り値は (version, 'created' | 'migrated' | 'current')。"""
    migrations = MIGRATIONS if migrations is None else migrations
    version = current_version(conn)
    if version is None:
        with write_transaction(conn):
            for stmt in iter_statements(SCHEMA_PATH.read_text(encoding="utf-8")):
                conn.execute(stmt)
            conn.execute("INSERT INTO meta (key, value) VALUES ('schema_version', '1')")
            version = 1
            for step in range(version + 1, target + 1):
                _apply(conn, step, migrations)
                version = step
        return version, "created"

    if version > target:
        raise SchemaError(f"DB の schema_version（{version}）がこのコードの版（{target}）より新しい")
    if version == target:
        return version, "current"
    with write_transaction(conn):
        for step in range(version + 1, target + 1):
            _apply(conn, step, migrations)
            version = step
    return version, "migrated"


def _apply(conn: sqlite3.Connection, step: int, migrations: Mapping[int, Callable[[sqlite3.Connection], None]]) -> None:
    fn = migrations.get(step)
    if fn is None:
        raise SchemaError(f"schema_version {step} への移行が定義されていない")
    fn(conn)
    conn.execute("UPDATE meta SET value = ? WHERE key = 'schema_version'", (str(step),))
