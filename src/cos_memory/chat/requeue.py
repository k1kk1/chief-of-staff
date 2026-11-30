"""Durable, append-only chat retry requests and attempt outcomes."""
from __future__ import annotations

import hashlib
import json
import sqlite3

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
    conn.execute('''CREATE TABLE IF NOT EXISTS chat_retry_evidence (
        request_id INTEGER PRIMARY KEY REFERENCES chat_retry_requests(request_id),
        snapshot_json TEXT NOT NULL)''')
    conn.execute("CREATE TRIGGER IF NOT EXISTS chat_retry_evidence_no_update BEFORE UPDATE ON chat_retry_evidence BEGIN SELECT RAISE(ABORT,'retry evidence is immutable'); END")
    conn.execute("CREATE TRIGGER IF NOT EXISTS chat_retry_evidence_no_delete BEFORE DELETE ON chat_retry_evidence BEGIN SELECT RAISE(ABORT,'retry evidence is immutable'); END")
    conn.execute('''CREATE TABLE IF NOT EXISTS chat_candidate_execution_evidence (
        metric_id INTEGER PRIMARY KEY REFERENCES audit_metrics(metric_id),
        job_id INTEGER NOT NULL REFERENCES chat_learn_jobs(job_id),
        source_binding TEXT NOT NULL, snapshot_json TEXT NOT NULL)''')
    conn.execute("CREATE TRIGGER IF NOT EXISTS chat_candidate_evidence_no_update BEFORE UPDATE ON chat_candidate_execution_evidence BEGIN SELECT RAISE(ABORT,'candidate evidence is immutable'); END")
    conn.execute("CREATE TRIGGER IF NOT EXISTS chat_candidate_evidence_no_delete BEFORE DELETE ON chat_candidate_execution_evidence BEGIN SELECT RAISE(ABORT,'candidate evidence is immutable'); END")


def _selected_rows(rows, candidate):
    if isinstance(candidate, dict) and candidate.get('selection') == 'exact_ids':
        wanted = set(json.loads(candidate['message_ids_json']))
        return [row for row in rows if row['source_uid'] in wanted]
    return rows


def binding(conn, job, candidate_override=None):
    """Fingerprint current source identity and content; never guess a candidate."""
    if job['log_id'].startswith('candidate-job:'):
        candidates = ([candidate_override] if candidate_override is not None else
                      [c for c in conn.execute('SELECT * FROM chat_triage_candidates')
                       if 'candidate-job:' + hashlib.sha256(c['candidate_id'].encode()).hexdigest() == job['log_id']])
        if len(candidates) != 1:
            return None
        c = candidates[0]
        if 'candidate-job:' + hashlib.sha256(c['candidate_id'].encode()).hexdigest() != job['log_id']:
            return None
        from .requeue_preview import _candidate_valid
        if not _candidate_valid(conn, c):
            return None
        metadata = [c['candidate_id'], c['log_id'], c['source_id'], c['generation'], c['start_seq'], c['end_seq'], c['message_ids_json'], c['message_ids_hash']]
        rows = conn.execute('SELECT m.seq,m.source_id,m.source_uid,m.body_id,b.body FROM messages m JOIN message_bodies b ON b.body_id=m.body_id WHERE m.log_id=? AND m.source_id=? AND m.seq BETWEEN ? AND ? ORDER BY m.seq',
                            (c['log_id'], c['source_id'], c['start_seq'], c['end_seq'])).fetchall()
        rows = _selected_rows(rows, c)
    else:
        metadata = [job['log_id'], job['start_seq'], job['end_seq']]
        rows = conn.execute('SELECT m.seq,m.source_id,m.source_uid,m.body_id,b.body FROM messages m JOIN message_bodies b ON b.body_id=m.body_id WHERE m.log_id=? AND m.seq BETWEEN ? AND ? ORDER BY m.seq',
                            (job['log_id'], job['start_seq'], job['end_seq'])).fetchall()
        if (job['start_seq'] < 0 or [r['seq'] for r in rows] != list(range(job['start_seq'], job['end_seq'] + 1))
                or len({r['source_id'] for r in rows}) != 1 or not rows[0]['source_id']):
            return None
    payload = json.dumps([metadata, [list(r) for r in rows]], ensure_ascii=False, separators=(',', ':'))
    return hashlib.sha256(payload.encode()).hexdigest()


def source_identity(conn, job, candidate_override=None):
    """Collapse an interval and a candidate naming the same ordered messages."""
    if job['log_id'].startswith('candidate-job:'):
        candidates = ([candidate_override] if candidate_override is not None else
                      [c for c in conn.execute('SELECT * FROM chat_triage_candidates')
                       if 'candidate-job:' + hashlib.sha256(c['candidate_id'].encode()).hexdigest() == job['log_id']])
        if len(candidates) != 1:
            return None
        c = candidates[0]
        log_id = c['log_id']
        rows = conn.execute('SELECT source_id,source_uid,body_id FROM messages WHERE log_id=? AND source_id=? AND seq BETWEEN ? AND ? ORDER BY seq',
                            (log_id,c['source_id'],c['start_seq'],c['end_seq'])).fetchall()
        rows = _selected_rows(rows, c)
    else:
        log_id = job['log_id']
        rows = conn.execute('SELECT source_id,source_uid,body_id FROM messages WHERE log_id=? AND seq BETWEEN ? AND ? ORDER BY seq',
                            (log_id,job['start_seq'],job['end_seq'])).fetchall()
    if not rows:
        return None
    payload = json.dumps([log_id,[list(r) for r in rows]], ensure_ascii=False, separators=(',', ':'))
    return hashlib.sha256(payload.encode()).hexdigest()


def make_snapshot(conn, job, candidate_override=None):
    candidate = None
    if job['log_id'].startswith('candidate-job:'):
        candidates = ([candidate_override] if candidate_override is not None else
                      [dict(c) for c in conn.execute('SELECT * FROM chat_triage_candidates')
                       if 'candidate-job:' + hashlib.sha256(c['candidate_id'].encode()).hexdigest() == job['log_id']])
        if len(candidates) != 1:
            return None
        candidate = candidates[0]
        from .requeue_preview import _candidate_valid
        if not _candidate_valid(conn, candidate):
            return None
        log_id, start, end, source = candidate['log_id'], candidate['start_seq'], candidate['end_seq'], candidate['source_id']
    else:
        log_id, start, end, source = job['log_id'], job['start_seq'], job['end_seq'], None
    log = conn.execute('SELECT project,agent FROM logs WHERE log_id=?', (log_id,)).fetchone()
    if log is None or not log['project'] or (candidate is not None and candidate['agent'] != log['agent']):
        return None
    rows = conn.execute('''SELECT m.seq,m.source_id,m.source_uid,g.generation,b.body FROM messages m
        LEFT JOIN chat_message_generations g ON g.log_id=m.log_id AND g.source_id=m.source_id AND g.source_uid=m.source_uid
        LEFT JOIN message_bodies b ON b.body_id=m.body_id
        WHERE m.log_id=? AND m.seq BETWEEN ? AND ? AND (? IS NULL OR m.source_id=?) ORDER BY m.seq''',
        (log_id,start,end,source,source)).fetchall()
    if candidate is not None:
        rows = _selected_rows(rows, candidate)
    if not rows or any(not r['source_id'] or not r['source_uid'] or r['body'] is None for r in rows):
        return None
    source_ids = sorted({r['source_id'] for r in rows})
    lineage = []
    for source_id in source_ids:
        registered = conn.execute('SELECT source_path FROM chat_sources WHERE log_id=? AND source_id=?', (log_id, source_id)).fetchone()
        state = conn.execute('SELECT generation FROM chat_source_generation_state WHERE source_id=?', (source_id,)).fetchone()
        proof = conn.execute('SELECT native_source_id,generation FROM chat_source_generation_proofs WHERE source_id=?', (source_id,)).fetchone()
        if not registered or not registered[0] or (log['agent'] in ('codex', 'claude_code') and not proof):
            return None
        if proof and (any(r['generation'] != proof['generation'] for r in rows if r['source_id'] == source_id)
                      or (candidate is not None and candidate['generation'] != proof['generation'])):
            return None
        lineage.append([source_id, registered[0], list(state) if state else None, list(proof) if proof else None])
    messages = [[r['seq'], r['source_id'], r['source_uid'], r['generation'],
                 hashlib.sha256(r['body'].encode()).hexdigest()] for r in rows]
    return {'version':2, 'log_id':log_id, 'project':log['project'], 'agent':log['agent'],
            'start_seq':start, 'end_seq':end, 'candidate':candidate, 'messages':messages, 'lineage':lineage}


def request_snapshot(conn, request_id):
    row = conn.execute('SELECT snapshot_json FROM chat_retry_evidence WHERE request_id=?', (request_id,)).fetchone()
    if row is None:
        return None
    try:
        value = json.loads(row[0])
        return value if isinstance(value, dict) and value.get('version') == 2 else None
    except (ValueError, TypeError):
        return None


def capture_candidate_evidence(conn, job_id, metric_id, snapshot, fingerprint):
    """Record only evidence still matching the exact input when the audit commits."""
    if not snapshot or not fingerprint:
        return
    job = conn.execute('SELECT * FROM chat_learn_jobs WHERE job_id=?', (job_id,)).fetchone()
    candidate = snapshot.get('candidate')
    if (job is None or make_snapshot(conn, job, candidate_override=candidate) != snapshot
            or binding(conn, job, candidate_override=candidate) != fingerprint):
        return
    conn.execute('INSERT INTO chat_candidate_execution_evidence VALUES (?,?,?,?)',
                 (metric_id, job_id, fingerprint, json.dumps(snapshot, ensure_ascii=False, separators=(',', ':'))))


def enqueue(conn, preview_result, outcome):
    """Caller owns writer lock and transaction; insertion is idempotent per audit."""
    ensure_schema(conn)
    added = 0
    for job_id, metric_id in preview_result['job_metrics'].items():
        job = conn.execute('SELECT * FROM chat_learn_jobs WHERE job_id=?', (job_id,)).fetchone()
        candidate = None
        backup = preview_result.get('backup_evidence', {}).get(job_id)
        if backup:
            audit = conn.execute('SELECT * FROM audit_metrics WHERE metric_id=?', (metric_id,)).fetchone()
            if job is None or audit is None or dict(job) != backup['job'] or dict(audit) != backup['audit']:
                continue
        previous = conn.execute('''SELECT e.snapshot_json,r.source_binding FROM chat_retry_evidence e JOIN chat_retry_requests r
            ON r.request_id=e.request_id WHERE r.job_id=? ORDER BY r.request_id DESC LIMIT 1''', (job_id,)).fetchone()
        if not previous:
            previous = conn.execute('''SELECT snapshot_json,source_binding FROM chat_candidate_execution_evidence
                WHERE job_id=? AND metric_id=?''', (job_id, metric_id)).fetchone()
        if not previous and backup:
            previous = (json.dumps(backup['snapshot'], ensure_ascii=False, separators=(',', ':')), backup['source_binding'])
        if previous and job is not None and job['log_id'].startswith('candidate-job:'):
            try:
                candidate = json.loads(previous[0]).get('candidate')
            except (ValueError, TypeError, AttributeError):
                candidate = None
        fingerprint = binding(conn, job, candidate_override=candidate) if job is not None else None
        identity = source_identity(conn, job, candidate_override=candidate) if fingerprint is not None else None
        snapshot = make_snapshot(conn, job, candidate_override=candidate) if identity is not None else None
        if previous:
            try:
                old = json.loads(previous[0])
                if snapshot is None or fingerprint != previous[1] or snapshot != old:
                    snapshot = None
            except (ValueError, TypeError, KeyError):
                snapshot = None
        if snapshot is None:
            continue
        cur = conn.execute("""INSERT OR IGNORE INTO chat_retry_requests
            (job_id,metric_id,outcome,source_binding,source_identity,failed_time_unknown,requested_at)
            VALUES(?,?,?,?,?,?,?)""", (job_id,metric_id,outcome,fingerprint,identity,preview_result['failed_time_unknown'],now_iso()))
        added += cur.rowcount
        if cur.rowcount:
            conn.execute('INSERT INTO chat_retry_evidence VALUES (?,?)',
                         (cur.lastrowid, json.dumps(snapshot, ensure_ascii=False, separators=(',', ':'))))
    return added


def pending(conn):
    ensure_schema(conn)
    return conn.execute("""SELECT r.*,j.log_id,j.start_seq,j.end_seq FROM chat_retry_requests r
        JOIN chat_learn_jobs j ON j.job_id=r.job_id WHERE r.state='pending' ORDER BY r.request_id""").fetchall()


def request_reason(conn, request_id, job_id, projects=None):
    req = conn.execute("SELECT * FROM chat_retry_requests WHERE request_id=? AND job_id=? AND state='pending'", (request_id,job_id)).fetchone()
    job = conn.execute('SELECT * FROM chat_learn_jobs WHERE job_id=?', (job_id,)).fetchone()
    snap = request_snapshot(conn, request_id)
    if not req or not job or not snap:
        return 'missing_retry_evidence'
    try:
        log = conn.execute('SELECT project,agent FROM logs WHERE log_id=?', (snap['log_id'],)).fetchone()
        if not log or log['project'] != snap['project'] or log['agent'] != snap['agent'] or (projects is not None and snap['project'] not in projects):
            return 'retry_project_or_log_changed'
        candidate = snap['candidate']
        current = binding(conn, job, candidate_override=candidate)
        if current != req['source_binding']:
            return 'retry_source_changed'
        source = candidate['source_id'] if candidate else None
        rows = conn.execute('''SELECT m.seq,m.source_id,m.source_uid,g.generation,b.body FROM messages m
            LEFT JOIN chat_message_generations g ON g.log_id=m.log_id AND g.source_id=m.source_id AND g.source_uid=m.source_uid
            LEFT JOIN message_bodies b ON b.body_id=m.body_id
            WHERE m.log_id=? AND m.seq BETWEEN ? AND ? AND (? IS NULL OR m.source_id=?) ORDER BY m.seq''',
            (snap['log_id'],snap['start_seq'],snap['end_seq'],source,source)).fetchall()
        if candidate is not None:
            rows = _selected_rows(rows, candidate)
        if any(r['body'] is None for r in rows):
            return 'retry_source_changed'
        messages = [[r['seq'], r['source_id'], r['source_uid'], r['generation'],
                     hashlib.sha256(r['body'].encode()).hexdigest()] for r in rows]
        if messages != snap['messages']:
            return 'retry_source_generation_changed'
        for source_id, expected_path, expected_state, expected_proof in snap['lineage']:
            registered = conn.execute('SELECT source_path FROM chat_sources WHERE log_id=? AND source_id=?', (snap['log_id'], source_id)).fetchone()
            if not registered or registered[0] != expected_path:
                return 'retry_source_missing'
            state = conn.execute('SELECT generation FROM chat_source_generation_state WHERE source_id=?', (source_id,)).fetchone()
            proof = conn.execute('SELECT native_source_id,generation FROM chat_source_generation_proofs WHERE source_id=?', (source_id,)).fetchone()
            if (list(state) if state else None) != expected_state or (list(proof) if proof else None) != expected_proof:
                return 'retry_source_generation_changed'
        return None
    except (KeyError, TypeError, ValueError, sqlite3.Error):
        return 'invalid_retry_evidence'


def valid_request(conn, request_id, job_id):
    return request_reason(conn, request_id, job_id) is None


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
