"""Interval-based learn input from the shared chat tree (never from legacy ct_*)."""
from __future__ import annotations

import hashlib
import json
import sqlite3

MAX_SEGMENT_CHARS = 4000


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS fold_queue (
        log_id TEXT NOT NULL, level INTEGER NOT NULL, node_index INTEGER NOT NULL,
        priority INTEGER NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
        next_attempt_at TEXT, failure_reason TEXT,
        PRIMARY KEY(log_id,level,node_index))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS chat_learn_jobs (
        job_id INTEGER PRIMARY KEY, log_id TEXT NOT NULL, start_seq INTEGER NOT NULL,
        end_seq INTEGER NOT NULL, state TEXT NOT NULL, result TEXT, created_at TEXT NOT NULL,
        UNIQUE(log_id,start_seq,end_seq), CHECK(start_seq <= end_seq))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS chat_learn_proposals (
        proposal_id TEXT PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES chat_learn_jobs(job_id),
        knowledge_id TEXT, version INTEGER, scope TEXT NOT NULL, summary TEXT NOT NULL,
        candidate_text TEXT NOT NULL, state TEXT NOT NULL, created_at TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS chat_knowledge_origins (
        knowledge_id TEXT NOT NULL, version INTEGER NOT NULL, log_id TEXT NOT NULL,
        start_seq INTEGER NOT NULL, end_seq INTEGER NOT NULL,
        PRIMARY KEY(knowledge_id,version,log_id,start_seq,end_seq),
        CHECK(start_seq <= end_seq))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS chat_origin_history (
        history_id INTEGER PRIMARY KEY, knowledge_id TEXT NOT NULL, version INTEGER NOT NULL,
        log_id TEXT NOT NULL, start_seq INTEGER NOT NULL, end_seq INTEGER NOT NULL,
        reason TEXT NOT NULL, message_ids_json TEXT NOT NULL, message_ids_hash TEXT NOT NULL,
        recorded_at TEXT NOT NULL,
        UNIQUE(knowledge_id,version,log_id,start_seq,end_seq,reason,message_ids_hash))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS chat_source_sessions (
        source_key TEXT NOT NULL, log_id TEXT NOT NULL, PRIMARY KEY(source_key,log_id))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS chat_source_inventory (
        source_key TEXT PRIMARY KEY, signature TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS chat_message_generations (
        log_id TEXT NOT NULL, source_id TEXT NOT NULL, source_uid TEXT NOT NULL,
        generation INTEGER NOT NULL, PRIMARY KEY(log_id,source_id,source_uid))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS chat_source_generation_state (
        source_id TEXT PRIMARY KEY, generation INTEGER NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS chat_source_generation_proofs (
        source_id TEXT PRIMARY KEY, native_source_id TEXT NOT NULL, generation INTEGER NOT NULL,
        committed_offset INTEGER NOT NULL, fingerprint TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS chat_triage_candidates (
        candidate_id TEXT PRIMARY KEY, log_id TEXT NOT NULL, agent TEXT NOT NULL,
        source_id TEXT NOT NULL, generation INTEGER NOT NULL,
        start_seq INTEGER NOT NULL, end_seq INTEGER NOT NULL,
        message_ids_json TEXT NOT NULL, message_ids_hash TEXT NOT NULL,
        UNIQUE(log_id,source_id,generation,message_ids_hash),
        CHECK(start_seq <= end_seq))""")


def interval_id(log_id: str, start_seq: int, end_seq: int) -> str:
    if start_seq < 0 or end_seq < start_seq:
        raise ValueError("invalid inclusive sequence interval")
    return "chat-interval:" + hashlib.sha256(f"{log_id}|{start_seq}|{end_seq}".encode()).hexdigest()[:16]


def render_segment(conn: sqlite3.Connection, log_id: str, start_seq: int, end_seq: int,
                   *, max_chars: int = MAX_SEGMENT_CHARS) -> str | None:
    """Return a complete inclusive interval cover, or queue missing folded nodes and return None."""
    if start_seq < 0 or end_seq < start_seq or max_chars <= 0:
        raise ValueError("invalid interval or character budget")
    rows = conn.execute("SELECT seq FROM messages WHERE log_id=? AND seq BETWEEN ? AND ? ORDER BY seq",
                        (log_id, start_seq, end_seq)).fetchall()
    if [int(r[0]) for r in rows] != list(range(start_seq, end_seq + 1)):
        raise ValueError("interval is not fully present")
    ensure_schema(conn)
    # Greedily select the largest aligned cached node wholly inside the interval.
    result: list[tuple[int, str]] = []
    pos = start_seq
    while pos <= end_seq:
        selected = None
        max_level = (end_seq - pos + 1).bit_length() - 1
        for level in range(max_level, -1, -1):
            width = 1 << level
            if pos % width:
                continue
            index = pos // width
            row = conn.execute("SELECT text,method FROM chat_nodes WHERE log_id=? AND level=? AND node_index=?",
                               (log_id, level, index)).fetchone()
            if row is None or row[1] == "provisional":
                # A real lower-level cover may fit the learn budget; only queue the fold
                # if the complete interval cannot be rendered from cached descendants.
                if level == 0:
                    raise ValueError(f"missing leaf at seq {pos}")
                continue
            selected = (width, row[0])
            break
        if selected is None:
            raise ValueError("cannot cover interval")
        width, text = selected
        result.append((pos, f"{pos}+{width}|{text}"))
        pos += width
    rendered = "\n".join(line for _, line in result)
    if len(rendered) > max_chars:
        # Queue a real parent only when its full aligned range is inside [a,b].
        for pos, _ in result:
            row = conn.execute("SELECT level,node_index FROM chat_nodes WHERE log_id=? AND level=0 AND node_index=?",
                               (log_id, pos)).fetchone()
            if row is None:
                continue
            level, index = 0, pos
            while (index % 2 == 0 and pos + (2 << level) - 1 <= end_seq):
                level += 1
                index //= 2
            if level:
                conn.execute("INSERT INTO fold_queue(log_id,level,node_index,priority) VALUES(?,?,?,3) ON CONFLICT DO NOTHING",
                             (log_id, level, index))
        return None
    return rendered


def triage_intervals(conn: sqlite3.Connection, log_id: str, projects, *, pending_sources=()) -> tuple[list[tuple[int, int]], list[str]]:
    """Map existing triage segments to exact chat sequence ranges without constructing digests."""
    from datetime import datetime, timezone, timedelta
    ensure_schema(conn)
    from ..compress.digest import process_session_events
    from ..store.digests import session_decisions
    log = conn.execute("SELECT agent,title,project FROM logs WHERE log_id=?", (log_id,)).fetchone()
    if log is None:
        return [], ["chat_log_missing"]
    if log["agent"] in ("pi", "hermes"):
        from pathlib import Path
        pending = {key for key in pending_sources if key.startswith(log['agent'] + ':')}
        if log['agent'] == 'pi' and any(conn.execute(
                "SELECT 1 FROM chat_source_inventory WHERE source_key=? AND signature='unreadable'", (key,)).fetchone()
                for key in pending):
            return [], ['triage_chat_sync_pending']
        # Shared sources can contain sessions that have not yet reached the row loop.
        members = {row[0] for row in conn.execute(
            'SELECT source_key FROM chat_source_sessions WHERE log_id=?', (log_id,))}
        if log['agent'] == 'hermes' and pending & members:
            return [], ['triage_chat_sync_pending']
        if log['agent'] == 'hermes':
            from .ingest import _sqlite_source_signature
            for key in pending:
                path = Path(key.partition(':')[2])
                if path.suffix not in ('.db','.sqlite','.sqlite3'):
                    continue
                inventory = conn.execute('SELECT signature FROM chat_source_inventory WHERE source_key=?', (key,)).fetchone()
                if inventory is None or _sqlite_source_signature(path) != inventory[0]:
                    return [], ['triage_chat_sync_pending']
        mappings = conn.execute("SELECT source_id,source_path FROM chat_sources WHERE log_id=?", (log_id,)).fetchall()
        mapped = {f"{log['agent']}:{Path(row['source_path']).expanduser().resolve()}" for row in mappings}
        if pending & members - mapped:
            return [], ['triage_chat_sync_pending']
        blocked_ids = {row['source_id'] for row in mappings
            if f"{log['agent']}:{Path(row['source_path']).expanduser().resolve()}" in pending}
        rows = conn.execute("""SELECT m.seq,m.kind,m.occurred_at,m.source_id,n.text,n.node_index FROM messages m
            LEFT JOIN chat_nodes n ON n.log_id=m.log_id AND n.level=0 AND n.node_index=m.seq
            WHERE m.log_id=? ORDER BY m.seq""", (log_id,)).fetchall()
        if any(row["node_index"] is None for row in rows):
            return [], ["chat_leaf_missing"]
        # Handoff text has no structured call/result outcome in the saved tree; treat it
        # as assistant text rather than inventing a tool result or success/failure.
        kind_map = {"user":"user_message", "talk":"assistant_message", "tool":"assistant_message",
                    "delegate":"assistant_message", "return":"assistant_message"}
        if any(row["kind"] not in kind_map for row in rows):
            return [], ["chat_message_kind_unmapped"]
        events = []
        for row in rows:
            kind = kind_map[row["kind"]]
            events.append({"event_id": f"chat:{row['seq']}", "kind": kind,
                           "payload": {"text": row["text"]}, "seq": int(row["seq"]),
                           "occurred_at": row["occurred_at"]})
        latest = max((row["occurred_at"] for row in rows if row["occurred_at"]), default=None)
        close_unfinished = False
        if latest:
            try:
                stamp = datetime.fromisoformat(latest.replace("Z", "+00:00"))
                close_unfinished = stamp <= datetime.now(timezone.utc) - timedelta(minutes=30)
            except ValueError:
                pass
        decisions = process_session_events(events, agent_kind=log["agent"],
                                           session_project_id=log["project"],
                                           resolve_project=lambda _: log["project"],
                                           close_unfinished=close_unfinished)
        intervals, errors = [], []
        for decision in decisions:
            if not decision['candidate']:
                continue
            start, end = int(decision['events'][0]['seq']), int(decision['events'][-1]['seq'])
            if any(row['source_id'] in blocked_ids for row in rows if start <= row['seq'] <= end):
                errors.append('triage_chat_sync_pending')
            else:
                intervals.append((start, end))
        return sorted(intervals), errors
    if log["agent"] not in ("codex", "claude_code"):
        return [], ["triage_segment_contract_unavailable"]
    native_prefix = f"session:{log['agent']}:"
    native_id = log_id[len(native_prefix):] if log_id.startswith(native_prefix) else log_id
    session = conn.execute("SELECT session_id,project_id FROM sessions WHERE agent_kind=? AND native_session_id=?",
                           (log["agent"], native_id)).fetchone()
    if session is None or session["project_id"] != log["project"]:
        return [], ["triage_session_unavailable"]
    errors: list[str] = []
    if log["agent"] == "codex":
        boundary_rows = conn.execute("SELECT kind,occurred_at,source_id,generation,byte_start FROM events WHERE session_id=? ORDER BY source_id,generation,byte_start,event_id",
                                     (session["session_id"],)).fetchall()
        if not boundary_rows:
            return [], ["codex_source_events_unavailable"]
        has_start = any(row["kind"] == "turn_start" for row in boundary_rows)
        has_end = any(row["kind"] == "turn_end" for row in boundary_rows)
        latest = max((row["occurred_at"] for row in boundary_rows if row["occurred_at"]), default=None)
        timed_out = False
        if latest:
            try:
                stamp = datetime.fromisoformat(latest.replace("Z", "+00:00"))
                timed_out = stamp <= datetime.now(timezone.utc) - timedelta(minutes=30)
            except ValueError:
                pass
        if not has_start or not has_end:
            return [], ["codex_turn_boundaries_missing"]
        open_by_stream = {}
        for event in boundary_rows:
            key = (event["source_id"], event["generation"])
            opened = open_by_stream.get(key, 0)
            if event["kind"] == "turn_start":
                opened += 1
            elif event["kind"] == "turn_end" and opened:
                opened -= 1
            open_by_stream[key] = opened
        if not timed_out and any(open_by_stream.values()):
            errors.append("codex_turn_boundary_unclosed")
    intervals: list[tuple[int, int]] = []
    sources = conn.execute("SELECT source_id,path FROM log_sources WHERE session_id=?", (session["session_id"],)).fetchall()
    from pathlib import Path
    canonical = lambda value: str(Path(value).expanduser().resolve())
    source_paths = {row["source_id"]: canonical(row["path"]) for row in sources}
    chat_sources = {canonical(row["source_path"]): row["source_id"] for row in conn.execute(
        "SELECT source_path,source_id FROM chat_sources WHERE log_id=?", (log_id,))}
    for decision_session, decision in session_decisions(conn, projects):
        if decision_session["session_id"] != session["session_id"] or not decision["candidate"]:
            continue
        segment = decision["events"]
        first, last = segment[0], segment[-1]
        paths = {source_paths.get(event["source_id"]) for event in segment}
        if len(paths) != 1 or None in paths:
            errors.append("triage_stream_unmappable")
            continue
        path = next(iter(paths))
        sync_pending = f"{log['agent']}:{path}" in pending_sources
        if sync_pending:
            errors.append("triage_chat_sync_pending")
            continue
        chat_source_id = chat_sources.get(path)
        if chat_source_id is None:
            errors.append("triage_source_missing_from_chat_log")
            continue
        rows = conn.execute("""SELECT m.seq,o.byte_start,o.byte_end,m.source_id FROM messages m
            LEFT JOIN chat_message_offsets o ON o.log_id=m.log_id AND o.source_id=m.source_id AND o.source_uid=m.source_uid
            WHERE m.log_id=? AND m.source_id=? ORDER BY o.byte_start,m.seq""",
            (log_id, chat_source_id)).fetchall()
        if any(row["byte_start"] is None or row["byte_end"] is None for row in rows):
            errors.append("chat_source_offsets_missing")
            continue
        covered = [row for row in rows if row["byte_end"] > first["byte_start"]
                   and row["byte_start"] < last["byte_end"]]
        if not covered:
            errors.append("triage_segment_has_no_chat_messages")
            continue
        start, end = min(row["seq"] for row in covered), max(row["seq"] for row in covered)
        mixed = conn.execute("SELECT 1 FROM messages WHERE log_id=? AND seq BETWEEN ? AND ? AND source_id<>? LIMIT 1",
                             (log_id, start, end, chat_source_id)).fetchone()
        if mixed:
            errors.append("triage_segments_interleave_chat_sources")
            continue
        intervals.append((int(start), int(end)))
    intervals.sort()
    for previous, current in zip(intervals, intervals[1:]):
        if current[0] <= previous[1]:
            errors.append("triage_intervals_overlap")
            intervals = []
            break
    return intervals, errors


def _extract_native_triage_candidates(conn: sqlite3.Connection, log_id: str, projects, *, pending_sources=()) -> tuple[list[dict], list[str]]:
    """Resolve native Codex/Claude decisions to exact source IDs, even across interleaved seqs."""
    from pathlib import Path
    from ..store.digests import session_decisions
    log = conn.execute("SELECT agent,project FROM logs WHERE log_id=?", (log_id,)).fetchone()
    agent = log["agent"]
    native_id = log_id[len(f"session:{agent}:"):] if log_id.startswith(f"session:{agent}:") else log_id
    session = conn.execute("SELECT session_id,project_id FROM sessions WHERE agent_kind=? AND native_session_id=?",
                           (agent, native_id)).fetchone()
    if session is None or session["project_id"] != log["project"]:
        return [], ["triage_session_unavailable"]
    canonical = lambda value: str(Path(value).expanduser().resolve())
    native_rows = conn.execute("SELECT source_id,path FROM log_sources WHERE session_id=?", (session["session_id"],)).fetchall()
    chat_rows = conn.execute("SELECT source_path,source_id FROM chat_sources WHERE log_id=?", (log_id,)).fetchall()
    native_paths = {row["source_id"]: canonical(row["path"]) for row in native_rows}
    path_to_chat = {canonical(row["source_path"]): row["source_id"] for row in chat_rows}
    if len(set(native_paths.values())) != len(native_rows) or len(path_to_chat) != len(chat_rows):
        return [], ["candidate_source_lineage_ambiguous"]
    candidates, errors = [], []
    for decision_session, decision in session_decisions(conn, projects):
        if decision_session["session_id"] != session["session_id"] or not decision["candidate"]:
            continue
        events = decision["events"]
        stream_keys = {(event["source_id"], int(event["generation"])) for event in events}
        if len(stream_keys) != 1:
            errors.append("candidate_stream_ambiguous")
            continue
        native_source, generation = next(iter(stream_keys))
        path = native_paths.get(native_source)
        if path and f"{agent}:{path}" in pending_sources:
            continue
        source_id = path_to_chat.get(path) if path else None
        if source_id is None:
            errors.append("candidate_source_lineage_missing")
            continue
        first, last = events[0], events[-1]
        proof = conn.execute("""SELECT p.generation,p.committed_offset FROM chat_source_generation_proofs p
            JOIN chat_sources cs ON cs.source_id=p.source_id AND cs.fingerprint=p.fingerprint
            WHERE cs.log_id=? AND p.source_id=? AND p.native_source_id=?""",
            (log_id, source_id, native_source)).fetchone()
        if proof is None or int(proof['generation']) != generation or int(proof['committed_offset']) < events[-1]['byte_end']:
            errors.append('candidate_generation_unverified')
            continue
        rows = conn.execute("""SELECT m.seq,m.source_id,m.source_uid,o.byte_start,o.byte_end
            FROM messages m JOIN chat_message_generations g
            ON g.log_id=m.log_id AND g.source_id=m.source_id AND g.source_uid=m.source_uid AND g.generation=?
            LEFT JOIN chat_message_offsets o
            ON o.log_id=m.log_id AND o.source_id=m.source_id AND o.source_uid=m.source_uid
            WHERE m.log_id=? AND m.source_id=? ORDER BY m.seq""", (generation, log_id, source_id)).fetchall()
        decision_start, decision_end = first["byte_start"], last["byte_end"]
        known = [row for row in rows if row["byte_start"] is not None and row["byte_end"] is not None]
        monotonic = all(a["byte_start"] <= b["byte_start"] and a["byte_end"] <= b["byte_end"]
                       for a, b in zip(known, known[1:]))
        has_missing_offsets = any(row["source_uid"] is None or row["byte_start"] is None or row["byte_end"] is None
                                  for row in rows)
        if not monotonic and has_missing_offsets:
            errors.append("chat_source_offsets_nonmonotonic")
            continue
        unresolved = False
        for row in rows:
            if row["source_uid"] is None:
                if row["byte_start"] is None or row["byte_end"] is None or (
                        row["byte_end"] > decision_start and row["byte_start"] < decision_end):
                    unresolved = True
            elif row["byte_start"] is None or row["byte_end"] is None:
                prev = next((item for item in reversed(rows) if item["seq"] < row["seq"]
                             and item["byte_start"] is not None and item["byte_end"] is not None), None)
                following = next((item for item in rows if item["seq"] > row["seq"]
                                  and item["byte_start"] is not None and item["byte_end"] is not None), None)
                proven_before = monotonic and following is not None and following["byte_end"] <= decision_start
                proven_after = monotonic and prev is not None and prev["byte_start"] >= decision_end
                if not (proven_before or proven_after):
                    unresolved = True
        if unresolved:
            errors.append("chat_source_offsets_missing")
            continue
        covered = [row for row in known if row["byte_end"] > decision_start and row["byte_start"] < decision_end]
        if not covered:
            # Decisions without corresponding ingested chat messages are not learn candidates.
            continue
        ids = [str(row["source_uid"]) for row in covered]
        if len(set(ids)) != len(ids):
            errors.append("candidate_message_identity_ambiguous")
            continue
        encoded = json.dumps(ids, ensure_ascii=False, separators=(",", ":"))
        digest = hashlib.sha256(encoded.encode()).hexdigest()
        start, end = int(covered[0]["seq"]), int(covered[-1]["seq"])
        candidate_id = "chat-candidate:" + hashlib.sha256(
            f"{log_id}|{source_id}|{generation}|{digest}".encode()).hexdigest()[:24]
        conn.execute("""INSERT INTO chat_triage_candidates VALUES (?,?,?,?,?,?,?,?,?)
            ON CONFLICT(candidate_id) DO UPDATE SET start_seq=excluded.start_seq,end_seq=excluded.end_seq,
            message_ids_json=excluded.message_ids_json,message_ids_hash=excluded.message_ids_hash""",
            (candidate_id, log_id, agent, source_id, generation, start, end, encoded, digest))
        candidates.append({"candidate_id":candidate_id,"log_id":log_id,"agent":agent,"source_id":source_id,
                           "generation":generation,"start_seq":start,"end_seq":end,
                           "message_ids":ids,"message_ids_hash":digest})
    # A missing mapping/offset invalidates only that decision. Retain complete
    # candidates found in this pass while pruning stale rows for the log.
    keep = [candidate["candidate_id"] for candidate in candidates]
    if keep:
        marks = ",".join("?" for _ in keep)
        conn.execute(f"DELETE FROM chat_triage_candidates WHERE log_id=? AND candidate_id NOT IN ({marks})", (log_id,*keep))
    else:
        conn.execute("DELETE FROM chat_triage_candidates WHERE log_id=?", (log_id,))
    return candidates, errors


def extract_triage_candidates(conn: sqlite3.Connection, log_id: str, projects, *, pending_sources=()) -> tuple[list[dict], list[str]]:
    """Persist and return candidates with exact ordered message identities and source lineage.

    IDs are content-stable over the source/generation/message identity set, not seq coordinates.
    Incomplete or cross-source intervals are rejected rather than broadened.
    """
    ensure_schema(conn)
    log_row = conn.execute("SELECT agent FROM logs WHERE log_id=?", (log_id,)).fetchone()
    if log_row is not None and log_row["agent"] in ("codex", "claude_code"):
        return _extract_native_triage_candidates(conn, log_id, projects, pending_sources=pending_sources)
    intervals, errors = triage_intervals(conn, log_id, projects, pending_sources=pending_sources)
    if errors:
        # A stale, formerly exact candidate must not remain consumable after its source
        # mapping becomes incomplete. Published origins live in separate tables.
        conn.execute("DELETE FROM chat_triage_candidates WHERE log_id=?", (log_id,))
        return [], errors
    log = conn.execute("SELECT agent FROM logs WHERE log_id=?", (log_id,)).fetchone()
    candidates = []
    for start, end in intervals:
        rows = conn.execute("""SELECT m.seq,m.source_id,m.source_uid,o.byte_start,o.byte_end
            FROM messages m LEFT JOIN chat_message_offsets o
            ON o.log_id=m.log_id AND o.source_id=m.source_id AND o.source_uid=m.source_uid
            WHERE m.log_id=? AND m.seq BETWEEN ? AND ? ORDER BY m.seq""",
            (log_id, start, end)).fetchall()
        if len(rows) != end - start + 1 or len({r['source_id'] for r in rows}) != 1:
            errors.append('candidate_source_or_message_set_incomplete')
            continue
        source_id = str(rows[0]['source_id'])
        if any(r['source_uid'] is None for r in rows):
            errors.append('candidate_message_identity_missing')
            continue
        # Generation is derived only when offsets map to one native event stream;
        # Chat-only sources use generation zero.
        generation = 0
        if log['agent'] in ('codex', 'claude_code'):
            native_prefix = f"session:{log['agent']}:"
            native_id = log_id[len(native_prefix):] if log_id.startswith(native_prefix) else log_id
            source = conn.execute("""SELECT s.session_id,ls.source_id FROM chat_sources cs
                JOIN logs l ON l.log_id=cs.log_id
                JOIN sessions s ON s.agent_kind=l.agent AND s.native_session_id=?
                JOIN log_sources ls ON ls.session_id=s.session_id
                WHERE cs.log_id=? AND cs.source_id=? AND ls.path=cs.source_path""", (native_id, log_id, source_id)).fetchone()
            if source is None:
                errors.append('candidate_source_lineage_missing')
                continue
            generations = set()
            if rows[0]['byte_start'] is None or rows[-1]['byte_end'] is None:
                errors.append('candidate_source_offsets_missing')
                continue
            for event in conn.execute("SELECT generation,byte_start,byte_end FROM events WHERE session_id=? AND source_id=? AND byte_end>? AND byte_start<?",
                                      (source['session_id'], source['source_id'], rows[0]['byte_start'], rows[-1]['byte_end'])):
                generations.add(int(event['generation']))
            if len(generations) != 1:
                errors.append('candidate_generation_ambiguous')
                continue
            generation = generations.pop()
        identities = [str(r['source_uid']) for r in rows]
        encoded = json.dumps(identities, ensure_ascii=False, separators=(',', ':'))
        digest = hashlib.sha256(encoded.encode()).hexdigest()
        candidate_id = 'chat-candidate:' + hashlib.sha256(
            f"{log_id}|{source_id}|{generation}|{digest}".encode()).hexdigest()[:24]
        conn.execute("""INSERT INTO chat_triage_candidates VALUES (?,?,?,?,?,?,?,?,?)
            ON CONFLICT(candidate_id) DO UPDATE SET start_seq=excluded.start_seq,end_seq=excluded.end_seq""",
            (candidate_id, log_id, log['agent'], source_id, generation, start, end, encoded, digest))
        candidates.append({'candidate_id':candidate_id, 'log_id':log_id, 'agent':log['agent'],
                           'source_id':source_id, 'generation':generation, 'start_seq':start,
                           'end_seq':end, 'message_ids':identities, 'message_ids_hash':digest})
    if errors:
        conn.execute("DELETE FROM chat_triage_candidates WHERE log_id=?", (log_id,))
        return [], errors
    keep = [candidate['candidate_id'] for candidate in candidates]
    if keep:
        placeholders = ','.join('?' for _ in keep)
        conn.execute(f"DELETE FROM chat_triage_candidates WHERE log_id=? AND candidate_id NOT IN ({placeholders})",
                     (log_id, *keep))
    else:
        conn.execute("DELETE FROM chat_triage_candidates WHERE log_id=?", (log_id,))
    return candidates, errors


def process_fold_queue(conn: sqlite3.Connection, log_id: str, summarize) -> bool:
    """Fold one queued node using cached summaries where present; return whether progress occurred."""
    ensure_schema(conn)
    item = conn.execute("SELECT level,node_index FROM fold_queue WHERE log_id=? ORDER BY priority,level,node_index LIMIT 1",
                        (log_id,)).fetchone()
    if item is None:
        return False
    level, index = int(item[0]), int(item[1])
    cached = conn.execute("SELECT text,method FROM chat_nodes WHERE log_id=? AND level=? AND node_index=?",
                          (log_id, level, index)).fetchone()
    if cached is not None and cached[1] in ("summary", "concat"):
        conn.execute("DELETE FROM fold_queue WHERE log_id=? AND level=? AND node_index=?", (log_id, level, index))
        return True
    if cached is not None and cached[1] == "provisional":
        conn.execute("UPDATE fold_queue SET attempts=attempts+1,failure_reason='summary_unavailable' WHERE log_id=? AND level=? AND node_index=?",
                     (log_id, level, index))
        return False
    children = conn.execute("SELECT text FROM chat_nodes WHERE log_id=? AND level=? AND node_index IN (?,?) ORDER BY node_index",
                             (log_id, level-1, index*2, index*2+1)).fetchall()
    if len(children) != 2:
        if level <= 1:
            return False
        for child_index in (index * 2, index * 2 + 1):
            exists = conn.execute("SELECT 1 FROM chat_nodes WHERE log_id=? AND level=? AND node_index=?",
                                  (log_id, level - 1, child_index)).fetchone()
            if exists is None:
                conn.execute("INSERT INTO fold_queue(log_id,level,node_index,priority) VALUES(?,?,?,3) ON CONFLICT DO NOTHING",
                             (log_id, level - 1, child_index))
        return True
    texts = [str(row[0]) for row in children]
    joined = " ".join(texts)
    if len(joined.encode("utf-8")) <= 512:
        result, method = joined, "concat"
    else:
        try:
            response = summarize(texts)
        except Exception as exc:
            conn.execute("UPDATE fold_queue SET attempts=attempts+1,failure_reason=? WHERE log_id=? AND level=? AND node_index=?",
                         (type(exc).__name__, log_id, level, index))
            return False
        result = response[0] if isinstance(response, tuple) else response
        if not isinstance(result, str) or not result.strip():
            conn.execute("UPDATE fold_queue SET attempts=attempts+1,failure_reason='invalid_summary' WHERE log_id=? AND level=? AND node_index=?",
                         (log_id, level, index))
            return False
        result = result.strip()
        if len(result.encode("utf-8")) > 512:
            return False
        method = "summary"
    from .store import now
    conn.execute("INSERT INTO chat_nodes VALUES (?,?,?,?,?,?) ON CONFLICT(log_id,level,node_index) DO UPDATE SET text=excluded.text,method=excluded.method,created_at=excluded.created_at",
                 (log_id, level, index, result, method, now()))
    conn.execute("DELETE FROM fold_queue WHERE log_id=? AND level=? AND node_index=?", (log_id, level, index))
    return True


def record_origin(conn: sqlite3.Connection, knowledge_id: str, version: int, log_id: str,
                  start_seq: int, end_seq: int) -> None:
    if start_seq < 0 or end_seq < start_seq:
        raise ValueError("invalid inclusive sequence interval")
    ensure_schema(conn)
    conn.execute("INSERT OR IGNORE INTO chat_knowledge_origins VALUES (?,?,?,?,?)",
                 (knowledge_id, version, log_id, start_seq, end_seq))


def read_origins(conn: sqlite3.Connection, knowledge_id: str, version: int) -> list[tuple[str, int, int]]:
    ensure_schema(conn)
    return [tuple(row) for row in conn.execute(
        "SELECT log_id,start_seq,end_seq FROM chat_knowledge_origins WHERE knowledge_id=? AND version=? ORDER BY log_id,start_seq,end_seq",
        (knowledge_id, version))]
