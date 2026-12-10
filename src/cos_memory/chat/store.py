"""Message bodies and timestamps shared by the chat modules (tables: ../store/schema.sql)."""
from __future__ import annotations

import hashlib
import sqlite3
from datetime import datetime, timezone

def put_body(conn: sqlite3.Connection, text: str) -> str:
    body_id = hashlib.sha256(text.encode('utf-8')).hexdigest()
    conn.execute('INSERT OR IGNORE INTO message_bodies(body_id,body) VALUES (?,?)', (body_id,text))
    return body_id


def now() -> str:
    return datetime.now(timezone.utc).isoformat()
