"""Interval-based learn input from the shared chat tree (never from legacy ct_*)."""
from __future__ import annotations

import hashlib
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
            if row is None:
                if level > 0:
                    conn.execute("INSERT INTO fold_queue(log_id,level,node_index,priority) VALUES(?,?,?,3) ON CONFLICT DO NOTHING",
                                 (log_id, level, index))
                    return None
                raise ValueError(f"missing leaf at seq {pos}")
            if row[1] == "provisional":
                conn.execute("INSERT INTO fold_queue(log_id,level,node_index,priority) VALUES(?,?,?,3) ON CONFLICT DO NOTHING",
                             (log_id, level, index))
                return None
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
