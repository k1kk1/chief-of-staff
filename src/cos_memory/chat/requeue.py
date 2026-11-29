"""Durable, append-only chat retry requests and attempt outcomes."""
from __future__ import annotations

import hashlib
import json

from ..util import now_iso


def ensure_schema(conn):
    request_sql = """CREATE TABLE {name} (
        request_id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES chat_learn_jobs(job_id),
        metric_id INTEGER NOT NULL REFERENCES audit_metrics(metric_id), outcome TEXT NOT NULL,
        source_binding TEXT NOT NULL, source_identity TEXT NOT NULL, failed_time_unknown INTEGER NOT NULL,
        requested_at TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'pending',
        UNIQUE(job_id,metric_id), UNIQUE(source_identity,metric_id), CHECK(state IN ('pending','completed')))"""
    attempt_sql = """CREATE TABLE {name} (
        attempt_id INTEGER PRIMARY KEY, request_id INTEGER NOT NULL REFERENCES {parent}(request_id),
        outcome TEXT NOT NULL, result TEXT, recorded_at TEXT NOT NULL)"""
    exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_retry_requests'").fetchone()
    old_unique = False
    if exists:
        for index in conn.execute('PRAGMA index_list(chat_retry_requests)').fetchall():
            if index[2] and not index[4]:
                cols = [r[2] for r in conn.execute('PRAGMA index_info(' + '"' + index[1].replace('"','""') + '"' + ')')]
                old_unique |= cols == ['source_identity']
    if old_unique:
        # Rebuild both FK-linked tables atomically; preserve every row and id.
        conn.execute('SAVEPOINT migrate_chat_retry')
        try:
            conn.execute(request_sql.format(name='chat_retry_requests_new'))
            conn.execute(attempt_sql.format(name='chat_retry_attempts_new', parent='chat_retry_requests_new'))
            conn.execute('INSERT INTO chat_retry_requests_new SELECT * FROM chat_retry_requests')
            conn.execute('INSERT INTO chat_retry_attempts_new SELECT * FROM chat_retry_attempts')
            conn.execute('DROP TABLE chat_retry_attempts')
            conn.execute('DROP TABLE chat_retry_requests')
            conn.execute('ALTER TABLE chat_retry_requests_new RENAME TO chat_retry_requests')
            conn.execute('ALTER TABLE chat_retry_attempts_new RENAME TO chat_retry_attempts')
            conn.execute('RELEASE migrate_chat_retry')
        except BaseException:
            conn.execute('ROLLBACK TO migrate_chat_retry')
            conn.execute('RELEASE migrate_chat_retry')
            raise
    elif not exists:
        conn.execute(request_sql.format(name='chat_retry_requests'))
        conn.execute(attempt_sql.format(name='chat_retry_attempts', parent='chat_retry_requests'))
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS chat_retry_one_pending ON chat_retry_requests(source_identity) WHERE state='pending'")


def binding(conn, job):
    """Fingerprint current source identity and content; never guess a candidate."""
    if job['log_id'].startswith('candidate-job:'):
        candidates = [c for c in conn.execute('SELECT * FROM chat_triage_candidates')
                      if 'candidate-job:' + hashlib.sha256(c['candidate_id'].encode()).hexdigest() == job['log_id']]
        if len(candidates) != 1:
            return None
        c = candidates[0]
        from .requeue_preview import _candidate_valid
        if not _candidate_valid(conn, c):
            return None
        metadata = [c['candidate_id'], c['log_id'], c['source_id'], c['generation'], c['start_seq'], c['end_seq'], c['message_ids_json'], c['message_ids_hash']]
        rows = conn.execute('SELECT m.seq,m.source_id,m.source_uid,m.body_id,b.body FROM messages m JOIN message_bodies b ON b.body_id=m.body_id WHERE m.log_id=? AND m.source_id=? AND m.seq BETWEEN ? AND ? ORDER BY m.seq',
                            (c['log_id'], c['source_id'], c['start_seq'], c['end_seq'])).fetchall()
    else:
        metadata = [job['log_id'], job['start_seq'], job['end_seq']]
        rows = conn.execute('SELECT m.seq,m.source_id,m.source_uid,m.body_id,b.body FROM messages m JOIN message_bodies b ON b.body_id=m.body_id WHERE m.log_id=? AND m.seq BETWEEN ? AND ? ORDER BY m.seq',
                            (job['log_id'], job['start_seq'], job['end_seq'])).fetchall()
        if (job['start_seq'] < 0 or [r['seq'] for r in rows] != list(range(job['start_seq'], job['end_seq'] + 1))
                or len({r['source_id'] for r in rows}) != 1 or not rows[0]['source_id']):
            return None
    payload = json.dumps([metadata, [list(r) for r in rows]], ensure_ascii=False, separators=(',', ':'))
    return hashlib.sha256(payload.encode()).hexdigest()


def source_identity(conn, job):
    """Collapse an interval and a candidate naming the same ordered messages."""
    if job['log_id'].startswith('candidate-job:'):
        candidates = [c for c in conn.execute('SELECT * FROM chat_triage_candidates')
                      if 'candidate-job:' + hashlib.sha256(c['candidate_id'].encode()).hexdigest() == job['log_id']]
        if len(candidates) != 1:
            return None
        c = candidates[0]
        log_id = c['log_id']
        rows = conn.execute('SELECT source_id,source_uid,body_id FROM messages WHERE log_id=? AND source_id=? AND seq BETWEEN ? AND ? ORDER BY seq',
                            (log_id,c['source_id'],c['start_seq'],c['end_seq'])).fetchall()
    else:
        log_id = job['log_id']
        rows = conn.execute('SELECT source_id,source_uid,body_id FROM messages WHERE log_id=? AND seq BETWEEN ? AND ? ORDER BY seq',
                            (log_id,job['start_seq'],job['end_seq'])).fetchall()
    if not rows:
        return None
    payload = json.dumps([log_id,[list(r) for r in rows]], ensure_ascii=False, separators=(',', ':'))
    return hashlib.sha256(payload.encode()).hexdigest()


def enqueue(conn, preview_result, outcome):
    """Caller owns writer lock and transaction; insertion is idempotent per audit."""
    ensure_schema(conn)
    added = 0
    for job_id, metric_id in preview_result['job_metrics'].items():
        job = conn.execute('SELECT * FROM chat_learn_jobs WHERE job_id=?', (job_id,)).fetchone()
        fingerprint = binding(conn, job) if job is not None else None
        identity = source_identity(conn, job) if fingerprint is not None else None
        if identity is None:
            continue
        cur = conn.execute("""INSERT OR IGNORE INTO chat_retry_requests
            (job_id,metric_id,outcome,source_binding,source_identity,failed_time_unknown,requested_at)
            VALUES(?,?,?,?,?,?,?)""", (job_id,metric_id,outcome,fingerprint,identity,preview_result['failed_time_unknown'],now_iso()))
        added += cur.rowcount
    return added


def pending(conn):
    ensure_schema(conn)
    return conn.execute("""SELECT r.*,j.log_id,j.start_seq,j.end_seq FROM chat_retry_requests r
        JOIN chat_learn_jobs j ON j.job_id=r.job_id WHERE r.state='pending' ORDER BY r.request_id""").fetchall()


def valid_request(conn, request_id, job_id):
    req = conn.execute("SELECT * FROM chat_retry_requests WHERE request_id=? AND job_id=? AND state='pending'", (request_id,job_id)).fetchone()
    job = conn.execute('SELECT * FROM chat_learn_jobs WHERE job_id=?', (job_id,)).fetchone()
    return bool(req and job and binding(conn, job) == req['source_binding'])


def finish(conn, request_id, outcome, result, inp, out, retries, elapsed, *, complete=True):
    """Call in the publication transaction; no partial knowledge or lost attempt."""
    if not conn.execute("SELECT 1 FROM chat_retry_requests WHERE request_id=? AND state='pending'", (request_id,)).fetchone():
        raise ValueError('retry request is not pending')
    cur = conn.execute('INSERT INTO chat_retry_attempts(request_id,outcome,result,recorded_at) VALUES(?,?,?,?)',
                       (request_id,outcome,result,now_iso()))
    conn.execute("""INSERT INTO audit_metrics(job_kind,job_ref,input_tokens,output_tokens,retries,elapsed_ms,cpu_ms,recorded_at)
                    VALUES('learn',?,?,?,?,?,NULL,?)""", (f'retry-attempt:{cur.lastrowid}',inp,out,retries,elapsed,now_iso()))
    if complete:
        conn.execute("UPDATE chat_retry_requests SET state='completed' WHERE request_id=? AND state='pending'", (request_id,))
