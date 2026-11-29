"""schema_version による移行（詳細設計 §4・§6）。

schema_version 1：schema.sql の全体（search_index を除く）。schema_version 2：review lease fencing。FTS5 は未確認環境があるため作成しない。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Callable, Mapping

from ..conversation.schema import create_tables as _create_conversation_tables
from .db import write_transaction

SCHEMA_VERSION = 14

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
