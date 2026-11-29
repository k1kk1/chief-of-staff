"""Idempotent session import from synthetic/real-format read-only log files."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

from . import store


def _text(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return '\n'.join(x.get('text','') for x in value if isinstance(x,dict) and isinstance(x.get('text'),str))
    return ''


def _rows(agent: str, path: Path):
    """Yield stable source IDs and body text. Parser deliberately ignores uncertain records."""
    data = path.read_bytes()
    for line_no, raw in enumerate(data.splitlines(), 1):
        try: rec=json.loads(raw)
        except (ValueError, UnicodeDecodeError): continue
        if not isinstance(rec,dict): continue
        uid = rec.get('id') or rec.get('uuid')
        stamp = rec.get('timestamp')
        kind = 'talk'
        if agent == 'pi':
            if rec.get('type') != 'message': continue
            msg=rec.get('message') or {}; uid=uid or rec.get('id'); role=msg.get('role')
            if role not in ('user','assistant'): continue
            kind='user' if role=='user' else 'talk'; text=_text(msg.get('content'))
            stamp=rec.get('timestamp')
        elif agent == 'claude_code':
            if rec.get('type') not in ('user','assistant'): continue
            role=rec['type']; kind='user' if role=='user' else 'talk'
            text=_text((rec.get('message') or {}).get('content'))
        elif agent == 'codex':
            payload=rec.get('payload') or {}; typ=payload.get('type'); role=''
            if rec.get('type')=='response_item' and typ in ('message','user_message','assistant_message'):
                role=payload.get('role') or ('user' if typ=='user_message' else 'assistant')
                text=_text(payload.get('content') or payload.get('message'))
            elif rec.get('type')=='event_msg' and typ in ('user_message','agent_message'):
                role='user' if typ=='user_message' else 'assistant'; text=_text(payload.get('message'))
            else: continue
            kind='user' if role=='user' else 'talk'; uid=uid or payload.get('id') or f'{line_no}'
        else: # Hermes rows are expected to be an exported synthetic JSONL fixture; live DB is handled by its native reader in a later layer.
            if rec.get('role') not in ('user','assistant'): continue
            kind='user' if rec['role']=='user' else 'talk'; text=_text(rec.get('content')); uid=uid or rec.get('message_uid') or rec.get('id')
        if not isinstance(uid,(str,int)) or not text.strip(): continue
        yield str(uid),kind,str(stamp or ''),text,line_no


def ingest_file(conn: sqlite3.Connection, agent: str, path: str | Path, redactor, *, project: str | None = None) -> dict:
    if agent not in {'pi','claude_code','codex','hermes'}: raise ValueError('unsupported agent')
    file=Path(path).expanduser(); source_id=f'{agent}:'+hashlib.sha256(str(file.resolve()).encode()).hexdigest()[:24]
    fingerprint=hashlib.sha256(file.read_bytes()).hexdigest()
    log_id=f'session:{agent}:{file.stem}'
    store.ensure_schema(conn)
    now=store.now()
    conn.execute('INSERT OR IGNORE INTO logs(log_id,agent,project,title,created_at,updated_at) VALUES (?,?,?,?,?,?)',(log_id,agent,project,file.stem,now,now))
    conn.execute('INSERT OR IGNORE INTO log_sources(log_id,source_id,source_path,fingerprint) VALUES (?,?,?,?)',(log_id,source_id,str(file),fingerprint))
    n=0
    for uid,kind,stamp,body,pos in _rows(agent,file):
        safe=redactor.redact_text(body)[0]
        body_id=store.put_body(conn,safe)
        cursor=conn.execute('INSERT OR IGNORE INTO messages(log_id,seq,kind,occurred_at,source_id,source_position,source_uid,body_id,byte_len) VALUES (?,(SELECT COALESCE(MAX(seq)+1,0) FROM messages WHERE log_id=?),?,?,?,?,?,?,?)',(log_id,log_id,kind,stamp,source_id,str(pos),uid,body_id,len(safe.encode())))
        n += cursor.rowcount
    total=conn.execute('SELECT COUNT(*) FROM messages WHERE log_id=?',(log_id,)).fetchone()[0]
    conn.execute('UPDATE logs SET updated_at=?,total=? WHERE log_id=?',(now,total,log_id))
    conn.execute('UPDATE log_sources SET fingerprint=? WHERE source_id=?',(fingerprint,source_id))
    return {'log_id':log_id,'added':n,'total':total}


def sync(conn, sources, redactor):
    return [ingest_file(conn,agent,path,redactor) for agent,path in sources]
