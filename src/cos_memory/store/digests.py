"""Persist triage decisions, safe digests and judge jobs idempotently."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone

from ..compress.digest import POLICY_VERSION, digest_id, process_session_events
from ..util import normalize_cwd, now_iso, sha256_hex
from .db import write_transaction


def session_decisions(conn: sqlite3.Connection, projects):
    """Yield pure triage decisions for persisted event segments without writing digests or jobs."""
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

    sessions = conn.execute("SELECT s.session_id,s.project_id,s.agent_kind,s.herdr_pane_id FROM sessions s ORDER BY s.session_id").fetchall()
    for session in sessions:
            db_events = conn.execute(
                """SELECT e.event_id,e.kind,e.safe_payload,e.redaction_hits,e.byte_start,e.byte_end,
                          e.source_id,e.generation,e.occurred_at FROM events e WHERE e.session_id=? ORDER BY e.byte_start,e.event_id""",
                (session["session_id"],),
            ).fetchall()
            events = []
            for row in db_events:
                payload = json.loads(row["safe_payload"])
                events.append({"event_id": row["event_id"], "kind": row["kind"], "payload": payload,
                               "byte_start": row["byte_start"], "byte_end": row["byte_end"],
                               "source_id": row["source_id"], "generation": row["generation"],
                               "redaction_hits": row["redaction_hits"],
                               "occurred_at": row["occurred_at"],
                               "stream": (row["source_id"], row["generation"]),
                               "ref": f'{row["source_id"]}#{row["generation"]}:{row["byte_start"]}-{row["byte_end"]}'})
            latest = max((e["occurred_at"] for e in events if e["occurred_at"]), default=None)
            timed_out = False
            if latest:
                try:
                    stamp = datetime.fromisoformat(latest.replace("Z", "+00:00"))
                    timed_out = stamp <= datetime.now(timezone.utc) - timedelta(minutes=30)
                except ValueError:
                    pass
            hinted = False
            if session["herdr_pane_id"]:
                hints = conn.execute("SELECT name,detail,received_at FROM hints WHERE consumed_at IS NULL AND received_at >= ? ORDER BY hint_id",
                                     (latest or "",)).fetchall()
                for hint in hints:
                    try:
                        detail = json.loads(hint["detail"] or "{}")
                    except ValueError:
                        continue
                    status = detail.get("agent_status", detail.get("status"))
                    if detail.get("pane_id") == session["herdr_pane_id"] and status in ("idle", "done"):
                        hinted = True
                        break
            # Byte offsets order events only within one file generation; a session
            # also owns its subagent files, so segment each stream on its own.
            streams: dict[tuple[str, int], list[dict]] = {}
            for event in events:
                streams.setdefault(event["stream"], []).append(event)
            decisions = []
            for stream in streams.values():
                decisions.extend(process_session_events(stream, agent_kind=session["agent_kind"],
                    session_project_id=session["project_id"], resolve_project=resolve,
                    close_unfinished=timed_out or hinted))
            for decision in decisions:
                yield session, decision


def triage_events(conn: sqlite3.Connection, projects, *, policy_version: str = POLICY_VERSION) -> dict[str, int]:
    """Process only persisted safe event payloads. Caller owns WriterLock."""
    total = {"segments": 0, "candidates": 0, "skipped": 0, "jobs": 0}
    with write_transaction(conn):
        for session, decision in session_decisions(conn, projects):
                segment = decision["events"]
                first, last = segment[0]["event_id"], segment[-1]["event_id"]
                key = sha256_hex(f'{session["session_id"]}|{first}|{last}|{policy_version}')
                cur = conn.execute("""INSERT INTO triage_decisions
                    (decision_key,session_id,first_event_id,last_event_id,policy_version,candidate,score,reasons,created_at)
                    VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(decision_key) DO NOTHING""",
                    (key, session["session_id"], first, last, policy_version, int(decision["candidate"]),
                     decision["score"], json.dumps(decision["reasons"], ensure_ascii=False), now_iso()))
                if cur.rowcount == 0:
                    continue
                total["segments"] += 1
                total["candidates" if decision["candidate"] else "skipped"] += 1
                if not decision["candidate"]:
                    continue
                did = digest_id(segment, policy_version)
                scope = session["project_id"]
                conn.execute("""INSERT INTO digests
                    (digest_id,session_id,project_id,first_event_id,last_event_id,triage_score,triage_reasons,safe_digest,policy_version,created_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(digest_id) DO NOTHING""",
                    (did, session["session_id"], scope, first, last, decision["score"],
                     json.dumps(decision["reasons"], ensure_ascii=False),
                     json.dumps(decision["digest"], ensure_ascii=False, separators=(",", ":")), policy_version, now_iso()))
                job_key = f"{did}|{policy_version}|{scope}"
                job = conn.execute("""INSERT INTO review_jobs
                    (idempotency_key,digest_id,tier,priority,state,created_at,updated_at)
                    VALUES (?,?,'judge',?,'queued',?,?) ON CONFLICT(idempotency_key) DO NOTHING""",
                    (job_key, did, int(decision["score"]), now_iso(), now_iso()))
                total["jobs"] += job.rowcount
    return total
