"""Stable M2 chat storage contract; additive tables only, legacy ct_* is untouched."""
from __future__ import annotations

import hashlib
import sqlite3
from datetime import datetime, timezone

REF_EVIDENCE_DDL = "CREATE TABLE IF NOT EXISTS chat_ref_evidence (source_log_id TEXT NOT NULL, source_seq INTEGER NOT NULL, ref_type TEXT NOT NULL, candidate TEXT NOT NULL, origin TEXT NOT NULL CHECK(origin IN ('target','sender','unknown')), PRIMARY KEY(source_log_id,source_seq,ref_type,candidate))"

DDL = (
    "CREATE TABLE IF NOT EXISTS logs (log_id TEXT PRIMARY KEY, agent TEXT NOT NULL, project TEXT, title TEXT, cwd TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, total INTEGER NOT NULL DEFAULT 0)",
    "CREATE TABLE IF NOT EXISTS chat_sources (log_id TEXT NOT NULL REFERENCES logs(log_id), source_id TEXT NOT NULL, source_path TEXT NOT NULL, fingerprint TEXT, byte_offset INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(log_id,source_id))",
    "CREATE TABLE IF NOT EXISTS message_bodies (body_id TEXT PRIMARY KEY, body TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS messages (log_id TEXT NOT NULL REFERENCES logs(log_id), seq INTEGER NOT NULL, kind TEXT NOT NULL, occurred_at TEXT, source_id TEXT NOT NULL, source_position TEXT NOT NULL, source_uid TEXT NOT NULL, body_id TEXT NOT NULL REFERENCES message_bodies(body_id), byte_len INTEGER NOT NULL, PRIMARY KEY(log_id,seq), UNIQUE(log_id,source_id,source_uid))",
    "CREATE TABLE IF NOT EXISTS refs (source_log_id TEXT NOT NULL, source_seq INTEGER NOT NULL, target_log_id TEXT, state TEXT NOT NULL CHECK(state IN ('linked','unlinked')), ref_type TEXT NOT NULL, candidate TEXT, PRIMARY KEY(source_log_id,source_seq,target_log_id,ref_type))",
    REF_EVIDENCE_DDL,
    "CREATE TABLE IF NOT EXISTS chat_message_offsets (log_id TEXT NOT NULL, source_id TEXT NOT NULL, source_uid TEXT NOT NULL, byte_start INTEGER NOT NULL, byte_end INTEGER NOT NULL, PRIMARY KEY(log_id,source_id,source_uid))",
    "CREATE INDEX IF NOT EXISTS messages_by_body ON messages(body_id)",
    "CREATE INDEX IF NOT EXISTS refs_by_target ON refs(target_log_id)",
)


def ensure_ref_evidence(conn: sqlite3.Connection) -> None:
    conn.execute(REF_EVIDENCE_DDL)


def ensure_schema(conn: sqlite3.Connection) -> None:
    for statement in DDL:
        conn.execute(statement)


def put_body(conn: sqlite3.Connection, text: str) -> str:
    body_id = hashlib.sha256(text.encode('utf-8')).hexdigest()
    conn.execute('INSERT OR IGNORE INTO message_bodies(body_id,body) VALUES (?,?)', (body_id,text))
    return body_id


def now() -> str:
    return datetime.now(timezone.utc).isoformat()
