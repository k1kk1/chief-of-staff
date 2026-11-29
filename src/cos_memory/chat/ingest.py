"""Idempotent session import from the four supported log formats."""
from __future__ import annotations
import hashlib, json, sqlite3, time
from pathlib import Path
from . import store


def _text(value):
    if isinstance(value,str): return value
    if isinstance(value,list): return '\n'.join(x.get('text','') for x in value if isinstance(x,dict) and isinstance(x.get('text'),str))
    return ''


def _rows(agent: str, path: Path):
    if agent=='hermes' and path.suffix in ('.db','.sqlite','.sqlite3'):
        yield from _sqlite_session_rows(path); return
    if agent=='pi':
        from ..conversation.pi_jsonl import read
        parsed,_,_=read(str(path),0,None,full=True,strict_header=True)
        for session,uid,role,stamp,text,pos in parsed:
            yield uid,'user' if role=='user' else 'talk',str(stamp),text,pos,session,None
        return
    for line_no,raw in enumerate(path.read_bytes().splitlines(),1):
        try: rec=json.loads(raw)
        except (ValueError,UnicodeDecodeError): continue
        if not isinstance(rec,dict): continue
        uid=rec.get('id') or rec.get('uuid'); stamp=rec.get('timestamp')
        payload=rec.get('payload') if isinstance(rec.get('payload'),dict) else {}
        if agent=='claude_code':
            if rec.get('type') not in ('user','assistant'): continue
            role=rec['type']; text=_text((rec.get('message') or {}).get('content'))
        elif agent=='codex':
            typ=payload.get('type')
            if rec.get('type')=='response_item' and typ in ('message','user_message','assistant_message'):
                role=payload.get('role') or ('user' if typ=='user_message' else 'assistant')
                text=_text(payload.get('content') or payload.get('message'))
            elif rec.get('type')=='event_msg' and typ in ('user_message','agent_message'):
                role='user' if typ=='user_message' else 'assistant'; text=_text(payload.get('message'))
            else: continue
            uid=uid or payload.get('id') or str(line_no)
        elif agent=='hermes':
            if rec.get('role') not in ('user','assistant'): continue
            role=rec['role']; text=_text(rec.get('content')); uid=uid or rec.get('message_uid')
        else: continue
        if role not in ('user','assistant') or not isinstance(uid,(str,int)) or not text.strip(): continue
        session=rec.get('sessionId') or rec.get('session_id') or payload.get('session_id') or (payload.get('id') if rec.get('type')=='session_meta' else None) or path.stem
        yield str(uid),'user' if role=='user' else 'talk',str(stamp or ''),text,line_no,str(session),rec.get('cos_memory_ref') or payload.get('cos_memory_ref')


def _sqlite_session_rows(path):
    from ..conversation import hdb
    source=hdb.open_readonly(path)
    try:
        for msg in hdb.read_messages(source,('local',),0):
            row,_=hdb.adopt(msg.rows)
            if row is None or row['role'] not in ('user','assistant'): continue
            body=(row['content'] or '').strip()
            if body: yield msg.uid,'user' if row['role']=='user' else 'talk',hdb.iso_from_timestamp(row['timestamp']),body,row['id'],msg.session_id,None
    finally: source.close()


def get_body(conn,log_id,seq):
    row=conn.execute('SELECT b.body FROM messages m JOIN message_bodies b USING(body_id) WHERE m.log_id=? AND m.seq=?',(log_id,seq)).fetchone()
    return None if row is None else row[0]


def discover_sources(home: Path,cfg):
    found=[]
    for src in cfg.sources:
        if not src.enabled: continue
        root=Path(src.root).expanduser()
        for pattern in src.globs: found.extend((src.agent_kind,p) for p in root.glob(pattern) if p.is_file())
    pi_root=Path(home)/'.pi/agent/sessions'
    if pi_root.exists(): found.extend(('pi',p) for p in pi_root.rglob('*.jsonl') if p.is_file())
    if cfg.conversation.hermes_db and Path(cfg.conversation.hermes_db).is_file(): found.append(('hermes',Path(cfg.conversation.hermes_db)))
    unique={(agent,str(path.resolve())):(agent,path) for agent,path in found}
    return sorted(unique.values(),key=lambda x:(x[0],str(x[1])))


def ingest_file(conn,agent,path,redactor,*,project=None,deadline=None,clock=time.monotonic):
    if agent not in {'pi','claude_code','codex','hermes'}: raise ValueError('unsupported agent')
    file=Path(path).expanduser(); source_id=f'{agent}:'+hashlib.sha256(str(file.resolve()).encode()).hexdigest()[:24]
    fingerprint=hashlib.sha256(file.read_bytes()).hexdigest(); store.ensure_schema(conn); now=store.now()
    conn.execute('SAVEPOINT chat_ingest')
    try: rows=list(_rows(agent,file))
    except Exception:
        conn.execute('ROLLBACK TO chat_ingest'); conn.execute('RELEASE chat_ingest'); raise
    added=0; totals={}; pending=0
    try:
        for index,(uid,kind,stamp,body,pos,session,reference) in enumerate(rows):
            if deadline is not None and clock() >= deadline:
                pending=len(rows)-index
                break
            log_id=f'session:{agent}:{session}'
            conn.execute('INSERT OR IGNORE INTO logs(log_id,agent,project,title,created_at,updated_at) VALUES (?,?,?,?,?,?)',(log_id,agent,project,str(session),now,now))
            conn.execute('INSERT OR IGNORE INTO log_sources(log_id,source_id,source_path,fingerprint) VALUES (?,?,?,?)',(log_id,source_id,str(file),fingerprint))
            safe=redactor.redact_text(body)[0]; body_id=store.put_body(conn,safe)
            cur=conn.execute('INSERT OR IGNORE INTO messages(log_id,seq,kind,occurred_at,source_id,source_position,source_uid,body_id,byte_len) VALUES (?,(SELECT COALESCE(MAX(seq)+1,0) FROM messages WHERE log_id=?),?,?,?,?,?,?,?)',(log_id,log_id,kind,stamp,source_id,str(pos),uid,body_id,len(safe.encode())))
            added+=cur.rowcount; totals[log_id]=True
            if cur.rowcount and isinstance(reference,dict):
                from .links import attach
                seq=conn.execute('SELECT seq FROM messages WHERE source_id=? AND source_uid=?',(source_id,uid)).fetchone()[0]
                target=reference.get('target_log')
                if isinstance(target,str):
                    exists=conn.execute('SELECT 1 FROM logs WHERE log_id=?',(target,)).fetchone()
                    attach(conn,log_id,seq,target_log=target if exists else None,ref_type=str(reference.get('type') or 'delegate'),candidate=target if not exists else None)
                origin=reference.get('origin_log'); origin_seq=reference.get('origin_seq')
                if isinstance(origin,str) and isinstance(origin_seq,int) and not isinstance(origin_seq,bool):
                    source_exists=conn.execute('SELECT 1 FROM messages WHERE log_id=? AND seq=?',(origin,origin_seq)).fetchone()
                    if source_exists:
                        attach(conn,origin,origin_seq,target_log=log_id,ref_type=str(reference.get('type') or 'delegate'))
                    else:
                        attach(conn,log_id,seq,target_log=None,ref_type=str(reference.get('type') or 'delegate'),candidate=f'{origin}#{origin_seq}')
        for log_id in totals:
            count=conn.execute('SELECT COUNT(*) FROM messages WHERE log_id=?',(log_id,)).fetchone()[0]
            conn.execute('UPDATE logs SET updated_at=?,total=? WHERE log_id=?',(now,count,log_id))
        from .links import resolve_candidates
        resolve_candidates(conn)
        # Input with no recognized messages is not recorded as a session/source.
        conn.execute('UPDATE log_sources SET fingerprint=? WHERE source_id=?',(fingerprint,source_id))
        conn.execute('RELEASE chat_ingest')
    except BaseException:
        conn.execute('ROLLBACK TO chat_ingest'); conn.execute('RELEASE chat_ingest'); raise
    ids=sorted(totals)
    return {'log_id':ids[0] if ids else None,'log_ids':ids,'added':added,'total':sum(conn.execute('SELECT COUNT(*) FROM messages WHERE log_id=?',(i,)).fetchone()[0] for i in ids),'pending':pending}


def sync(conn,sources,redactor,*,time_budget_seconds=2.0,clock=time.monotonic):
    """Process source messages until budget expires; unprocessed records remain for next invocation."""
    deadline=clock()+max(0.0,time_budget_seconds) if time_budget_seconds is not None else None
    reports=[]
    for agent,path in sources:
        if deadline is not None and clock()>=deadline:
            reports.append({'log_id':None,'log_ids':[],'added':0,'total':0,'pending':None,'deferred':str(path)})
            continue
        reports.append(ingest_file(conn,agent,path,redactor,deadline=deadline,clock=clock))
    return reports
