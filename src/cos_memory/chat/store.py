"""Message bodies and timestamps shared by the chat modules (tables: ../store/schema.sql)."""
from __future__ import annotations

import hashlib
import sqlite3
from datetime import datetime, timezone

# 会話（logs l）の最後のメッセージの時刻。UTC のミリ秒にそろえるので文字列のまま比べられる。
# 時刻の無い・読めないメッセージは数えず 1 件も無ければ NULL（logs.updated_at は取り込みの時刻）。
UTC_MS = "strftime('%Y-%m-%dT%H:%M:%fZ',{})"
LAST_MESSAGE_AT = f"(SELECT MAX({UTC_MS.format('m.occurred_at')}) FROM messages m WHERE m.log_id=l.log_id)"

def put_body(conn: sqlite3.Connection, text: str) -> str:
    body_id = hashlib.sha256(text.encode('utf-8')).hexdigest()
    conn.execute('INSERT OR IGNORE INTO message_bodies(body_id,body) VALUES (?,?)', (body_id,text))
    return body_id


def now() -> str:
    return datetime.now(timezone.utc).isoformat()
