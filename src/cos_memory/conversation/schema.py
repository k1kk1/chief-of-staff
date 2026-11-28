"""会話木の表（schema 9 CT-DD-01）。既存の表は変えず CREATE ... IF NOT EXISTS だけで足す。"""

from __future__ import annotations

import sqlite3

CONV_ID = "main"   # v0.1 は会話1本だけ


def validate_conv_id(value: str) -> str:
    """Accept legacy main and only the stable COS Orchestrator identifiers."""
    import re
    if value == CONV_ID or value == "cos-orchestrator:global":
        return value
    if re.fullmatch(r"cos-orchestrator:project:[a-z0-9][a-z0-9-]{0,62}", value):
        return value
    raise ValueError("会話IDは main / cos-orchestrator:global / cos-orchestrator:project:<slug> のいずれか")

DDL = (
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
)


def create_tables(conn: sqlite3.Connection) -> None:
    """schema 8 → 9（migrate.MIGRATIONS[9]）。"""
    for stmt in DDL:
        conn.execute(stmt)
