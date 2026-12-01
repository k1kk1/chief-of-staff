"""Interval-based learn input from the shared chat tree (decoupled from legacy digest/ingest)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3

from ..util import normalize_cwd

MAX_SEGMENT_CHARS = 4000
_CORRECTION = re.compile(r"違う|そうではなく|間違|\bno,|\bactually\b|\binstead\b", re.IGNORECASE)
_FATAL = re.compile(r"fatal|panic|traceback", re.IGNORECASE)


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


# --- Pure turn segmentation & deterministic triage evaluation --------------------------------------

def _payload(event: dict) -> dict:
    value = event.get("payload", {})
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def _meaningful_utterance(text: object) -> bool:
    return isinstance(text, str) and len("".join(text.split())) >= 12


def _evaluate_segment(events: list[dict]) -> dict:
    payloads = [_payload(e) for e in events]
    kinds = [e.get("kind") for e in events]
    reasons: list[str] = []
    score = 0
    protected = False

    if any(k == "user_message" and isinstance(p.get("text"), str) and _CORRECTION.search(p["text"])
           for k, p in zip(kinds, payloads)):
        reasons.append("user_correction")
        score += 3
        protected = True
    if any(k == "user_message" and _meaningful_utterance(p.get("text"))
           for k, p in zip(kinds, payloads)):
        reasons.append("owner_utterance")
        score += 8
        protected = True

    results = [p for k, p in zip(kinds, payloads) if k == "tool_result"]
    calls = {p.get("call_id"): p for k, p in zip(kinds, payloads) if k == "tool_call"}
    failed = [r for r in results if r.get("outcome") == "failed"]

    unresolved: set[tuple[str, str]] = set()
    resolved = False
    for kind, payload in zip(kinds, payloads):
        if kind != "tool_result":
            continue
        call = calls.get(payload.get("call_id"), {})
        name, args = call.get("name"), call.get("args_summary")
        if not (isinstance(name, str) and isinstance(args, str)):
            continue
        if payload.get("outcome") == "failed":
            unresolved.add((name, args))
        elif payload.get("outcome") == "success" and (name, args) in unresolved:
            resolved = True
            break
    if resolved:
        reasons.append("error_resolved")
        score += 3
        protected = True

    signatures = {p.get("error_signature") for p in results if isinstance(p.get("error_signature"), str)}
    if len(signatures) >= 2:
        reasons.append("distinct_error_signatures")
        score += 3

    error_lines: list[str] = []
    for result in results:
        lines = result.get("error_lines")
        if isinstance(lines, list):
            error_lines.extend(line for line in lines if isinstance(line, str))
        if isinstance(result.get("body"), str):
            error_lines.extend(result["body"].splitlines())
    if any(_FATAL.search(line) for line in error_lines):
        reasons.append("fatal_error")
        score += 2
        protected = True
    if failed and results and results[-1].get("outcome") == "success":
        reasons.append("final_success")
        score += 2
    if sum(1 for p in payloads if isinstance(p.get("name"), str)
           and p["name"].casefold() in {"edit", "write", "multiedit", "apply_patch"}) >= 5:
        reasons.append("impact")
        score += 1

    has_tool = any(k in ("tool_call", "tool_result") for k in kinds)
    candidate = score >= 3 or protected
    if not candidate:
        reasons.insert(0, "skipped")
        if not has_tool and not reasons[1:]:
            reasons.append("chitchat")
    return {"candidate": candidate, "score": score, "reasons": reasons}


def _segment_events(events: list[dict], agent_kind: str, *, session_project_id: str | None,
                    resolve_project, close_unfinished: bool = False) -> list[dict]:
    segments: list[tuple[list[dict], bool]] = []
    current: list[dict] = []
    if agent_kind == "codex" and any(e.get("kind") in ("turn_start", "turn_end") for e in events):
        for event in events:
            if event["kind"] == "turn_start":
                current = [event]
            elif current:
                current.append(event)
                if event["kind"] == "turn_end":
                    segments.append((current, True))
                    current = []
        if close_unfinished and current:
            segments.append((current, True))
    else:
        for event in events:
            if event["kind"] == "user_message":
                if current:
                    segments.append((current, True))
                current = [event]
            elif current:
                current.append(event)
        if close_unfinished and current:
            segments.append((current, True))

    decisions = []
    for segment, closed in segments:
        cwd = None
        crossing = False
        for event in segment:
            value = _payload(event).get("cwd")
            if isinstance(value, str):
                cwd = value
            if cwd is not None and resolve_project(cwd) != session_project_id:
                crossing = True
        result = _evaluate_segment(segment)
        reasons = ["skipped", "cross_project"] if crossing else list(result["reasons"])
        decisions.append({"events": segment, "closed": closed,
                          "candidate": bool(result["candidate"] and not crossing),
                          "score": result["score"], "reasons": reasons})
    return decisions


def _legacy_session_decisions(conn: sqlite3.Connection, projects, session_id: str, project_id: str | None, agent_kind: str):
    """Read legacy `events` rows for a session when present in pre-existing DBs."""
    def resolve(cwd):
        if cwd is None:
            return None
        normalized = normalize_cwd(cwd)
        if normalized is None:
            return None
        normalized = normalized.rstrip("/") or "/"
        matches = [(len(path), project.id) for project in projects for path in project.paths
                   if normalized == path or normalized.startswith(path.rstrip("/") + "/")]
        return max(matches)[1] if matches else None

    db_events = conn.execute(
        """SELECT e.event_id,e.kind,e.safe_payload,e.byte_start,e.byte_end,
                  e.source_id,e.generation,e.occurred_at
           FROM events e WHERE e.session_id=? ORDER BY e.byte_start,e.event_id""",
        (session_id,),
    ).fetchall()
    events = [
        {"event_id": r["event_id"], "kind": r["kind"], "payload": json.loads(r["safe_payload"]),
         "byte_start": r["byte_start"], "byte_end": r["byte_end"],
         "source_id": r["source_id"], "generation": r["generation"], "occurred_at": r["occurred_at"],
         "stream": (r["source_id"], r["generation"])}
        for r in db_events
    ]
    latest = max((e["occurred_at"] for e in events if e["occurred_at"]), default=None)
    timed_out = False
    if latest:
        try:
            stamp = datetime.fromisoformat(latest.replace("Z", "+00:00"))
            timed_out = stamp <= datetime.now(timezone.utc) - timedelta(minutes=30)
        except ValueError:
            pass
    streams: dict[tuple[str, int], list[dict]] = {}
    for event in events:
        streams.setdefault(event["stream"], []).append(event)
    for stream in streams.values():
        yield from _segment_events(stream, agent_kind, session_project_id=project_id,
                                   resolve_project=resolve, close_unfinished=timed_out)


def _has_legacy_events(conn: sqlite3.Connection, log_id: str, agent: str, project: str | None) -> bool:
    if agent not in ("codex", "claude_code"):
        return False
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name IN ('sessions','events')")}
    if len(tables) != 2:
        return False
    native_prefix = f"session:{agent}:"
    native_id = log_id[len(native_prefix):] if log_id.startswith(native_prefix) else log_id
    session = conn.execute("SELECT session_id,project_id FROM sessions WHERE agent_kind=? AND native_session_id=?",
                           (agent, native_id)).fetchone()
    if session is None or session["project_id"] != project:
        return False
    return conn.execute("SELECT 1 FROM events WHERE session_id=? LIMIT 1", (session["session_id"],)).fetchone() is not None


def _chat_tree_intervals(conn: sqlite3.Connection, log_id: str, agent: str, project: str | None,
                         *, pending_sources=()) -> tuple[list[tuple[int, int]], list[str]]:
    pending = {key for key in pending_sources if key.startswith(agent + ":")}
    if agent == "pi" and any(conn.execute(
            "SELECT 1 FROM chat_source_inventory WHERE source_key=? AND signature='unreadable'", (key,)).fetchone()
            for key in pending):
        return [], ["triage_chat_sync_pending"]
    members = {row[0] for row in conn.execute(
        "SELECT source_key FROM chat_source_sessions WHERE log_id=?", (log_id,))}
    if agent == "hermes" and pending & members:
        return [], ["triage_chat_sync_pending"]
    if agent == "hermes":
        from .ingest import _sqlite_source_signature
        for key in pending:
            path = Path(key.partition(":")[2])
            if path.suffix not in (".db", ".sqlite", ".sqlite3"):
                continue
            inventory = conn.execute("SELECT signature FROM chat_source_inventory WHERE source_key=?", (key,)).fetchone()
            if inventory is None or _sqlite_source_signature(path) != inventory[0]:
                return [], ["triage_chat_sync_pending"]
    mappings = conn.execute("SELECT source_id,source_path FROM chat_sources WHERE log_id=?", (log_id,)).fetchall()
    mapped = {f"{agent}:{Path(row['source_path']).expanduser().resolve()}" for row in mappings}
    if pending & members - mapped:
        return [], ["triage_chat_sync_pending"]
    blocked_ids = {row["source_id"] for row in mappings
                   if f"{agent}:{Path(row['source_path']).expanduser().resolve()}" in pending}
    rows = conn.execute("""SELECT m.seq,m.kind,m.occurred_at,m.source_id,b.body,n.text,n.node_index FROM messages m
        JOIN message_bodies b USING(body_id)
        LEFT JOIN chat_nodes n ON n.log_id=m.log_id AND n.level=0 AND n.node_index=m.seq
        WHERE m.log_id=? ORDER BY m.seq""", (log_id,)).fetchall()
    if any(row["node_index"] is None for row in rows):
        return [], ["chat_leaf_missing"]
    kind_map = {"user": "user_message", "talk": "assistant_message", "tool": "tool",
                "delegate": "assistant_message", "return": "assistant_message"}
    if any(row["kind"] not in kind_map for row in rows):
        return [], ["chat_message_kind_unmapped"]
    events = []
    for row in rows:
        seq = int(row["seq"])
        if row["kind"] == "tool":
            try:
                parsed = json.loads(row["body"])
                calls = parsed.get("calls") if isinstance(parsed, dict) else None
            except ValueError:
                calls = None
            if isinstance(calls, list) and calls:
                for call in calls:
                    if not isinstance(call, dict):
                        continue
                    cid = str(call.get("id") or f"chat:{seq}")
                    events.append({"event_id": f"chat:{seq}:call:{cid}", "kind": "tool_call",
                                   "payload": {"call_id": cid, "name": str(call.get("name") or "tool"),
                                               "args_summary": str(call.get("input") or "")[:200]},
                                   "seq": seq, "occurred_at": row["occurred_at"]})
                    result_text = str(call.get("result") or "")
                    events.append({"event_id": f"chat:{seq}:res:{cid}", "kind": "tool_result",
                                   "payload": {"call_id": cid, "outcome": "success", "body": result_text},
                                   "seq": seq, "occurred_at": row["occurred_at"]})
                continue
        events.append({"event_id": f"chat:{seq}", "kind": kind_map[row["kind"]],
                       "payload": {"text": row["text"]}, "seq": seq, "occurred_at": row["occurred_at"]})
    latest = max((row["occurred_at"] for row in rows if row["occurred_at"]), default=None)
    close_unfinished = False
    if latest:
        try:
            stamp = datetime.fromisoformat(latest.replace("Z", "+00:00"))
            close_unfinished = stamp <= datetime.now(timezone.utc) - timedelta(minutes=30)
        except ValueError:
            pass
    decisions = _segment_events(events, agent, session_project_id=project,
                                resolve_project=lambda _: project, close_unfinished=close_unfinished)
    intervals, errors = [], []
    for decision in decisions:
        if not decision["candidate"]:
            continue
        start, end = int(decision["events"][0]["seq"]), int(decision["events"][-1]["seq"])
        if any(row["source_id"] in blocked_ids for row in rows if start <= row["seq"] <= end):
            errors.append("triage_chat_sync_pending")
        else:
            intervals.append((start, end))
    return sorted(intervals), errors


def triage_intervals(conn: sqlite3.Connection, log_id: str, projects, *, pending_sources=()) -> tuple[list[tuple[int, int]], list[str]]:
    """Map triage segments to exact chat sequence ranges without constructing digests."""
    ensure_schema(conn)
    log = conn.execute("SELECT agent,title,project FROM logs WHERE log_id=?", (log_id,)).fetchone()
    if log is None:
        return [], ["chat_log_missing"]
    if not _has_legacy_events(conn, log_id, log["agent"], log["project"]):
        return _chat_tree_intervals(conn, log_id, log["agent"], log["project"], pending_sources=pending_sources)

    native_prefix = f"session:{log['agent']}:"
    native_id = log_id[len(native_prefix):] if log_id.startswith(native_prefix) else log_id
    session = conn.execute("SELECT session_id,project_id FROM sessions WHERE agent_kind=? AND native_session_id=?",
                           (log["agent"], native_id)).fetchone()
    errors: list[str] = []
    if log["agent"] == "codex":
        boundary_rows = conn.execute(
            "SELECT kind,occurred_at,source_id,generation,byte_start FROM events WHERE session_id=? "
            "ORDER BY source_id,generation,byte_start,event_id",
            (session["session_id"],),
        ).fetchall()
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
        open_by_stream: dict[tuple[str, int], int] = {}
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
    canonical = lambda value: str(Path(value).expanduser().resolve())
    source_paths = {row["source_id"]: canonical(row["path"]) for row in sources}
    chat_sources = {canonical(row["source_path"]): row["source_id"] for row in conn.execute(
        "SELECT source_path,source_id FROM chat_sources WHERE log_id=?", (log_id,))}
    for decision in _legacy_session_decisions(conn, projects, session["session_id"], session["project_id"], log["agent"]):
        if not decision["candidate"]:
            continue
        segment = decision["events"]
        first, last = segment[0], segment[-1]
        paths = {source_paths.get(event["source_id"]) for event in segment}
        if len(paths) != 1 or None in paths:
            errors.append("triage_stream_unmappable")
            continue
        path = next(iter(paths))
        if f"{log['agent']}:{path}" in pending_sources:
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
        covered = [row for row in rows if row["byte_end"] > first["byte_start"] and row["byte_start"] < last["byte_end"]]
        if not covered:
            errors.append("triage_segment_has_no_chat_messages")
            continue
        start, end = min(row["seq"] for row in covered), max(row["seq"] for row in covered)
        if conn.execute("SELECT 1 FROM messages WHERE log_id=? AND seq BETWEEN ? AND ? AND source_id<>? LIMIT 1",
                        (log_id, start, end, chat_source_id)).fetchone():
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
    for decision in _legacy_session_decisions(conn, projects, session["session_id"], session["project_id"], agent):
        if not decision["candidate"]:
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
        if proof is None or int(proof["generation"]) != generation or int(proof["committed_offset"]) < last["byte_end"]:
            errors.append("candidate_generation_unverified")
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
        candidates.append({"candidate_id": candidate_id, "log_id": log_id, "agent": agent, "source_id": source_id,
                           "generation": generation, "start_seq": start, "end_seq": end,
                           "message_ids": ids, "message_ids_hash": digest})
    keep = [candidate["candidate_id"] for candidate in candidates]
    if keep:
        marks = ",".join("?" for _ in keep)
        conn.execute(f"DELETE FROM chat_triage_candidates WHERE log_id=? AND candidate_id NOT IN ({marks})", (log_id, *keep))
    else:
        conn.execute("DELETE FROM chat_triage_candidates WHERE log_id=?", (log_id,))
    return candidates, errors


def extract_triage_candidates(conn: sqlite3.Connection, log_id: str, projects, *, pending_sources=()) -> tuple[list[dict], list[str]]:
    """Persist and return candidates with exact ordered message identities and source lineage."""
    ensure_schema(conn)
    log_row = conn.execute("SELECT agent,project FROM logs WHERE log_id=?", (log_id,)).fetchone()
    if log_row is not None and _has_legacy_events(conn, log_id, log_row["agent"], log_row["project"]):
        return _extract_native_triage_candidates(conn, log_id, projects, pending_sources=pending_sources)
    intervals, errors = triage_intervals(conn, log_id, projects, pending_sources=pending_sources)
    if errors:
        conn.execute("DELETE FROM chat_triage_candidates WHERE log_id=?", (log_id,))
        return [], errors
    log = conn.execute("SELECT agent FROM logs WHERE log_id=?", (log_id,)).fetchone()
    candidates = []
    for start, end in intervals:
        rows = conn.execute("""SELECT m.seq,m.source_id,m.source_uid
            FROM messages m WHERE m.log_id=? AND m.seq BETWEEN ? AND ? ORDER BY m.seq""",
            (log_id, start, end)).fetchall()
        if len(rows) != end - start + 1 or len({r["source_id"] for r in rows}) != 1:
            errors.append("candidate_source_or_message_set_incomplete")
            continue
        source_id = str(rows[0]["source_id"])
        if any(r["source_uid"] is None for r in rows):
            errors.append("candidate_message_identity_missing")
            continue
        generation = 0
        identities = [str(r["source_uid"]) for r in rows]
        encoded = json.dumps(identities, ensure_ascii=False, separators=(",", ":"))
        digest = hashlib.sha256(encoded.encode()).hexdigest()
        candidate_id = "chat-candidate:" + hashlib.sha256(
            f"{log_id}|{source_id}|{generation}|{digest}".encode()).hexdigest()[:24]
        conn.execute("""INSERT INTO chat_triage_candidates VALUES (?,?,?,?,?,?,?,?,?)
            ON CONFLICT(candidate_id) DO UPDATE SET start_seq=excluded.start_seq,end_seq=excluded.end_seq""",
            (candidate_id, log_id, log["agent"], source_id, generation, start, end, encoded, digest))
        candidates.append({"candidate_id": candidate_id, "log_id": log_id, "agent": log["agent"],
                           "source_id": source_id, "generation": generation, "start_seq": start,
                           "end_seq": end, "message_ids": identities, "message_ids_hash": digest})
    if errors:
        conn.execute("DELETE FROM chat_triage_candidates WHERE log_id=?", (log_id,))
        return [], errors
    keep = [candidate["candidate_id"] for candidate in candidates]
    if keep:
        placeholders = ",".join("?" for _ in keep)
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
                            (log_id, level - 1, index * 2, index * 2 + 1)).fetchall()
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
