"""Read-only identification of auditable chat learn outcomes.

This is a preview only: it does not authorize, enqueue, or execute a retry.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


def parse_since(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise ValueError('since must be ISO8601 with a timezone') from None


def _timestamp(value: str) -> datetime | None:
    try:
        return parse_since(value)
    except (ValueError, TypeError, AttributeError):
        return None


def _candidate_valid(conn: sqlite3.Connection, candidate: sqlite3.Row) -> bool:
    try:
        ids = json.loads(candidate['message_ids_json'])
        encoded = json.dumps(ids, ensure_ascii=False, separators=(',', ':'))
        if (not isinstance(ids, list) or not ids or any(not isinstance(i, str) or not i for i in ids)
                or len(set(ids)) != len(ids) or encoded != candidate['message_ids_json']
                or hashlib.sha256(encoded.encode()).hexdigest() != candidate['message_ids_hash']
                or not candidate['source_id']):
            return False
        rows = conn.execute('SELECT seq,source_uid FROM messages WHERE log_id=? AND source_id=? AND seq BETWEEN ? AND ? ORDER BY seq',
                            (candidate['log_id'], candidate['source_id'], candidate['start_seq'], candidate['end_seq'])).fetchall()
        if isinstance(candidate, dict) and candidate.get('selection') == 'exact_ids':
            wanted = set(ids)
            rows = [row for row in rows if row['source_uid'] in wanted]
            return (bool(rows) and rows[0]['seq'] == candidate['start_seq'] and rows[-1]['seq'] == candidate['end_seq']
                    and [r['source_uid'] for r in rows] == ids)
        return [r['source_uid'] for r in rows] == ids
    except (TypeError, ValueError):
        return False


def _legacy_snapshot(backup, current, job, candidate):
    """Prove old native-source messages against persisted generation evidence.

    This path is only for schemas without message generations; it never fills
    missing evidence or modifies either database.
    """
    from .requeue import binding, make_snapshot
    tables = {r[0] for r in backup.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if ('chat_message_generations' in tables or not {'chat_message_offsets', 'events', 'watermarks', 'log_sources'} <= tables
            or candidate['agent'] not in ('codex', 'claude_code') or candidate['generation'] < 1):
        return None
    if not _candidate_valid(backup, candidate) or not binding(backup, job, candidate_override=candidate):
        return None
    log_id, source, generation = candidate['log_id'], candidate['source_id'], candidate['generation']
    ids = json.loads(candidate['message_ids_json'])
    all_rows = current.execute('SELECT seq,source_uid FROM messages WHERE log_id=? AND source_id=? ORDER BY seq',
                               (log_id, source)).fetchall()
    wanted = set(ids)
    selected = [row for row in all_rows if row['source_uid'] in wanted]
    if [r['source_uid'] for r in selected] != ids:
        return None
    mapped = dict(candidate, start_seq=selected[0]['seq'], end_seq=selected[-1]['seq'])
    inside = [row for row in all_rows if mapped['start_seq'] <= row['seq'] <= mapped['end_seq']]
    if len(inside) != len(selected):
        mapped['selection'] = 'exact_ids'
    if not _candidate_valid(current, mapped):
        return None
    snap = make_snapshot(current, job, candidate_override=mapped)
    fingerprint = binding(current, job, candidate_override=mapped)
    if not snap or not fingerprint:
        return None
    old_log = backup.execute('SELECT project,agent FROM logs WHERE log_id=?', (log_id,)).fetchone()
    if not old_log or old_log['project'] != snap['project'] or old_log['agent'] != snap['agent']:
        return None
    old_source = backup.execute('SELECT source_path FROM chat_sources WHERE log_id=? AND source_id=?', (log_id, source)).fetchone()
    proof = current.execute('''SELECT p.native_source_id,p.generation,p.committed_offset
        FROM chat_source_generation_proofs p JOIN chat_sources s ON s.source_id=p.source_id AND s.fingerprint=p.fingerprint
        WHERE s.log_id=? AND p.source_id=?''', (log_id, source)).fetchone()
    if not old_source or not proof or proof['generation'] != generation:
        return None
    native = proof['native_source_id']
    sources = []
    for db in (backup, current):
        row = db.execute('''SELECT ls.source_id,ls.path,ls.agent_kind,ls.session_id,s.project_id,s.native_session_id
            FROM log_sources ls JOIN sessions s ON s.session_id=ls.session_id WHERE ls.source_id=?''', (native,)).fetchone()
        if not row or row['path'] != old_source['source_path'] or row['agent_kind'] != candidate['agent'] or row['project_id'] != snap['project']:
            return None
        sources.append(tuple(row))
    native_id = log_id[len(f"session:{candidate['agent']}:"):] if log_id.startswith(f"session:{candidate['agent']}:") else log_id
    if sources[0] != sources[1] or sources[0][-1] != native_id:
        return None
    old_wm = backup.execute('SELECT * FROM watermarks WHERE source_id=? AND generation=?', (native, generation)).fetchone()
    new_wm = current.execute('SELECT * FROM watermarks WHERE source_id=? AND generation=?', (native, generation)).fetchone()
    if not old_wm or not new_wm:
        return None
    keys = ('source_id', 'generation', 'ino', 'dev', 'head_len', 'head_hash', 'parser_version')
    if (any(old_wm[k] != new_wm[k] for k in keys) or not old_wm['ino'] or old_wm['head_len'] <= 0
            or len(old_wm['head_hash']) != 64 or new_wm['committed_offset'] < old_wm['committed_offset']):
        return None
    old_rows = backup.execute('''SELECT m.seq,m.source_id,m.source_uid,b.body,o.byte_start,o.byte_end,m.kind,m.source_position FROM messages m
        JOIN message_bodies b ON b.body_id=m.body_id JOIN chat_message_offsets o
        ON o.log_id=m.log_id AND o.source_id=m.source_id AND o.source_uid=m.source_uid
        WHERE m.log_id=? AND m.source_id=? AND m.seq BETWEEN ? AND ? ORDER BY m.seq''',
        (log_id, source, candidate['start_seq'], candidate['end_seq'])).fetchall()
    new_rows = current.execute('''SELECT m.seq,m.source_id,m.source_uid,b.body,o.byte_start,o.byte_end,m.kind,m.source_position FROM messages m
        JOIN message_bodies b ON b.body_id=m.body_id JOIN chat_message_offsets o
        ON o.log_id=m.log_id AND o.source_id=m.source_id AND o.source_uid=m.source_uid
        WHERE m.log_id=? AND m.source_id=? AND m.seq BETWEEN ? AND ? ORDER BY m.seq''',
        (log_id, source, mapped['start_seq'], mapped['end_seq'])).fetchall()
    if mapped.get('selection') == 'exact_ids':
        new_rows = [row for row in new_rows if row['source_uid'] in wanted]
    if ([tuple(r)[1:] for r in old_rows] != [tuple(r)[1:] for r in new_rows] or [r['source_uid'] for r in old_rows] != ids):
        return None
    for row in old_rows:
        start, end = row['byte_start'], row['byte_end']
        if start < 0 or end <= start or end > old_wm['committed_offset'] or end > proof['committed_offset']:
            return None
        events = []
        for db in (backup, current):
            events.append([tuple(r) for r in db.execute('''SELECT * FROM events WHERE source_id=? AND generation=? AND session_id=?
                AND byte_end>? AND byte_start<? ORDER BY byte_start,byte_end,event_id''', (native, generation, sources[0][3], start, end))])
        if not events[0] or events[0] != events[1]:
            return None
        covered = start
        for event in events[0]:
            if event[4] > covered:
                break
            covered = max(covered, event[5])
        if covered < end:
            return None
    return snap, fingerprint


def preview(path: Path, outcome: str, since: str, evidence_db: Path | None = None) -> dict:
    """Return conservative counts; no migrations, locks, providers, or data writes.

    A failed job without a newly identifiable failure audit has no recoverable
    execution time; it is reported separately and never included in targets.
    """
    if outcome not in ('no_learn', 'failed'):
        raise ValueError('invalid outcome')
    threshold = parse_since(since)
    conn = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)
    conn.row_factory = sqlite3.Row
    backup = None
    try:
        if evidence_db is not None:
            backup = sqlite3.connect(Path(evidence_db).resolve().as_uri() + '?mode=ro', uri=True)
            backup.row_factory = sqlite3.Row
            backup.execute('PRAGMA query_only=ON')
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        required = {'chat_learn_jobs', 'audit_metrics', 'chat_triage_candidates', 'messages'}
        if not required <= tables:
            raise ValueError('chat learn audit schema unavailable; migration is not performed by preview')
        candidates = {}
        for candidate in conn.execute('SELECT * FROM chat_triage_candidates'):
            key = 'candidate-job:' + hashlib.sha256(candidate['candidate_id'].encode()).hexdigest()
            candidates.setdefault(key, []).append(candidate)
        if {'chat_retry_requests', 'chat_retry_evidence'} <= tables:
            for saved in conn.execute('''SELECT j.log_id,e.snapshot_json FROM chat_retry_evidence e
                JOIN chat_retry_requests r ON r.request_id=e.request_id
                JOIN chat_learn_jobs j ON j.job_id=r.job_id ORDER BY r.request_id DESC'''):
                if saved['log_id'] in candidates:
                    continue
                try:
                    snap = json.loads(saved['snapshot_json'])
                    candidate = snap.get('candidate')
                    if (isinstance(candidate, dict) and 'candidate-job:' + hashlib.sha256(candidate['candidate_id'].encode()).hexdigest() == saved['log_id']):
                        candidates[saved['log_id']] = [candidate]
                except (ValueError, TypeError, KeyError, AttributeError):
                    continue
        if 'chat_candidate_execution_evidence' in tables:
            for saved in conn.execute('''SELECT j.log_id,e.snapshot_json FROM chat_candidate_execution_evidence e
                JOIN chat_learn_jobs j ON j.job_id=e.job_id ORDER BY e.metric_id DESC'''):
                if saved['log_id'] in candidates:
                    continue
                try:
                    candidate = json.loads(saved['snapshot_json']).get('candidate')
                    if (isinstance(candidate, dict) and 'candidate-job:' + hashlib.sha256(candidate['candidate_id'].encode()).hexdigest() == saved['log_id']):
                        candidates[saved['log_id']] = [candidate]
                except (ValueError, TypeError, KeyError, AttributeError):
                    continue
        recovered = {}
        if backup is not None:
            for item in backup.execute('SELECT * FROM chat_triage_candidates'):
                candidate = dict(item)
                key = 'candidate-job:' + hashlib.sha256(candidate['candidate_id'].encode()).hexdigest()
                if key not in candidates:
                    recovered.setdefault(key, []).append(candidate)
        refs = {}
        backup_evidence = {}
        unknown_failed = 0
        invalid_source = 0
        candidate_unrecoverable = 0
        evidence_mismatch = 0
        for job in conn.execute('SELECT * FROM chat_learn_jobs'):
            if job['log_id'].startswith('candidate-job:'):
                matches = candidates.get(job['log_id'], [])
                from_backup = not matches and job['log_id'] in recovered
                if from_backup:
                    matches = recovered[job['log_id']]
                if len(matches) != 1 or job['start_seq'] != 0 or job['end_seq'] != 0:
                    candidate_unrecoverable += 1
                    if job['state'] == 'failed':
                        unknown_failed += 1
                    continue
                candidate = matches[0]
                base = 'candidate:' + candidate['candidate_id']
                valid = _candidate_valid(conn, candidate)
            else:
                base = 'chat-job:' + str(job['job_id'])
                rows = conn.execute('SELECT seq,source_id,source_uid FROM messages WHERE log_id=? AND seq BETWEEN ? AND ? ORDER BY seq',
                                    (job['log_id'], job['start_seq'], job['end_seq'])).fetchall()
                valid = (job['start_seq'] >= 0 and [r['seq'] for r in rows] == list(range(job['start_seq'], job['end_seq'] + 1))
                         and len({r['source_id'] for r in rows}) == 1 and bool(rows[0]['source_id'])
                         and all(r['source_uid'] for r in rows)
                         and len({r['source_uid'] for r in rows}) == len(rows))
            audit = conn.execute("SELECT metric_id,job_ref,recorded_at FROM audit_metrics WHERE job_kind='learn' AND job_ref IN (?,?,?) ORDER BY metric_id DESC LIMIT 1",
                                 (base, base + ':failed', base + ':usage_limit')).fetchone()
            if job['state'] == 'failed' and (audit is None or audit['job_ref'] != base + ':failed'
                                             or _timestamp(audit['recorded_at']) is None):
                unknown_failed += 1
            expected = (job['state'] == 'completed' and job['result'] in ('learn_none', 'needs_evidence')
                        and audit is not None and audit['job_ref'] == base) if outcome == 'no_learn' else (
                            job['state'] == 'failed' and audit is not None and audit['job_ref'] == base + ':failed')
            if {'chat_retry_requests', 'chat_retry_attempts'} <= tables:
                latest = conn.execute("""SELECT a.metric_id,a.recorded_at,t.outcome,t.result FROM chat_retry_requests r
                    JOIN chat_retry_attempts t ON t.request_id=r.request_id
                    JOIN audit_metrics a ON a.job_kind='learn' AND a.job_ref='retry-attempt:' || t.attempt_id
                    WHERE r.job_id=? ORDER BY a.metric_id DESC LIMIT 1""", (job['job_id'],)).fetchone()
                if latest is not None and (audit is None or latest['metric_id'] > audit['metric_id']):
                    audit = latest
                    if outcome == 'failed':
                        expected = latest['outcome'] == 'failed'
                    else:
                        try:
                            payload = json.loads(latest['result'])
                        except (ValueError, TypeError):
                            payload = None
                        expected = (latest['outcome'] == 'completed' and isinstance(payload, dict)
                                    and payload.get('action') in ('learn_none', 'needs_evidence')
                                    and payload.get('failed') == 0)
            if not expected:
                continue
            if job['log_id'].startswith('candidate-job:') and 'chat_candidate_execution_evidence' in tables:
                history = conn.execute('''SELECT snapshot_json,source_binding FROM chat_candidate_execution_evidence
                    WHERE job_id=? AND metric_id=?''', (job['job_id'], audit['metric_id'])).fetchone()
                if history:
                    try:
                        from .requeue import make_snapshot, binding
                        snapshot = json.loads(history['snapshot_json'])
                        saved_candidate = snapshot['candidate']
                        valid = (valid and candidate['candidate_id'] == saved_candidate['candidate_id']
                                 and make_snapshot(conn, job, candidate_override=saved_candidate) == snapshot
                                 and binding(conn, job, candidate_override=saved_candidate) == history['source_binding'])
                    except (ValueError, TypeError, KeyError, sqlite3.Error):
                        valid = False
            when = _timestamp(audit['recorded_at'])
            if when is None or when < threshold:
                continue
            if job['log_id'].startswith('candidate-job:') and from_backup:
                try:
                    from .requeue import make_snapshot, binding
                    saved_job = backup.execute('SELECT * FROM chat_learn_jobs WHERE job_id=?', (job['job_id'],)).fetchone()
                    saved_audit = backup.execute('SELECT * FROM audit_metrics WHERE metric_id=?', (audit['metric_id'],)).fetchone()
                    current_audit = conn.execute('SELECT * FROM audit_metrics WHERE metric_id=?', (audit['metric_id'],)).fetchone()
                    legacy = not backup.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_message_generations'").fetchone()
                    if legacy:
                        verified = _legacy_snapshot(backup, conn, job, candidate)
                        snap, fingerprint = verified if verified else (None, None)
                        if verified:
                            candidate = snap['candidate']
                            valid = _candidate_valid(conn, candidate)
                    else:
                        snap = make_snapshot(backup, job, candidate_override=candidate)
                        fingerprint = binding(backup, job, candidate_override=candidate)
                    if (saved_job is None or dict(saved_job) != dict(job) or saved_audit is None
                            or current_audit is None or dict(saved_audit) != dict(current_audit)
                            or snap is None or not fingerprint or make_snapshot(conn, job, candidate_override=candidate) != snap
                            or binding(conn, job, candidate_override=candidate) != fingerprint):
                        evidence_mismatch += 1
                        continue
                    backup_evidence[job['job_id']] = {'snapshot': snap, 'source_binding': fingerprint,
                                                      'job': dict(job), 'audit': dict(current_audit)}
                except (KeyError, TypeError, ValueError, sqlite3.Error):
                    evidence_mismatch += 1
                    continue
            if not valid:
                invalid_source += 1
                continue
            refs[job['job_id']] = audit['metric_id']
        return {'matched': len(refs), 'job_metrics': refs, 'invalid_source': invalid_source,
                'failed_time_unknown': unknown_failed, 'candidate_unrecoverable': candidate_unrecoverable,
                'evidence_mismatch': evidence_mismatch, 'backup_evidence': backup_evidence}
    finally:
        if backup is not None:
            backup.close()
        conn.close()
