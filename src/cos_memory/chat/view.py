"""Session-local OptChat-style binary views with on-demand folding."""
from __future__ import annotations

import sqlite3
from datetime import date
from typing import Callable

MAX_NODE_BYTES = 512


class SummaryNotInvoked(RuntimeError):
    """Provider resolution failed before any external completion was attempted."""

DDL = (
    "CREATE TABLE IF NOT EXISTS chat_nodes (log_id TEXT NOT NULL REFERENCES logs(log_id), level INTEGER NOT NULL, node_index INTEGER NOT NULL, text TEXT NOT NULL, method TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY(log_id,level,node_index))",
    "CREATE TABLE IF NOT EXISTS chat_views (log_id TEXT NOT NULL REFERENCES logs(log_id), budget INTEGER NOT NULL, total INTEGER NOT NULL, nodes TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY(log_id,budget))",
    "CREATE TABLE IF NOT EXISTS chat_summary_usage (usage_date TEXT PRIMARY KEY, tokens INTEGER NOT NULL DEFAULT 0)",
)


def ensure_schema(conn: sqlite3.Connection) -> None:
    for sql in DDL:
        conn.execute(sql)


def _clean(text: str) -> str:
    return " ".join(text.split())


def _leaf(body: str) -> str:
    body = _clean(body)
    raw = body.encode("utf-8")
    if len(raw) <= MAX_NODE_BYTES:
        return body
    prefix = raw[:400].decode("utf-8", "ignore")
    return f"{prefix}… ({len(raw)} bytes)"


def _placeholder(a: str, b: str) -> str:
    return f"{a[:240]} {b[:240]} [未要約]"


def _persist(conn, log_id, level, index, text, method):
    from .store import now
    conn.execute("INSERT OR IGNORE INTO chat_nodes VALUES (?,?,?,?,?,?)", (log_id, level, index, text, method, now()))


def _ensure_leaves(conn, log_id):
    from .ingest import get_body
    rows = conn.execute("SELECT seq,kind,body_id FROM messages WHERE log_id=? ORDER BY seq", (log_id,)).fetchall()
    for seq, kind, body_id in rows:
        old = conn.execute("SELECT 1 FROM chat_nodes WHERE log_id=? AND level=0 AND node_index=?", (log_id, seq)).fetchone()
        if not old:
            body = conn.execute("SELECT body FROM message_bodies WHERE body_id=?", (body_id,)).fetchone()
            if body is None:
                raise ValueError("missing message body")
            _persist(conn, log_id, 0, seq, _leaf(body[0]), "excerpt" if len(body[0].encode()) > MAX_NODE_BYTES else "original")


def build_view(conn: sqlite3.Connection, log_id: str, budget: int, *, lower: int | None = None,
               summarize: Callable[[list[str]], tuple[str, int]] | None = None,
               reserve_tokens: Callable[[list[str]], int] | None = None,
               daily_token_limit: int = 200_000) -> dict:
    """Build a budget-bounded complete cover; summarize only siblings actually folded.

    summarize receives two lines and returns (summary, billed_tokens). If absent or
    the separate daily allowance is exhausted, a deterministic provisional line is used.
    """
    if budget <= 0:
        raise ValueError("budget must be positive")
    ensure_schema(conn)
    _ensure_leaves(conn, log_id)
    total = conn.execute("SELECT COUNT(*) FROM messages WHERE log_id=?", (log_id,)).fetchone()[0]
    # Build a gap-free cover from immutable cached nodes, folding the due-eldest pair.
    cover = [(0, i) for i in range(total)]
    def text(level, idx):
        row = conn.execute("SELECT text FROM chat_nodes WHERE log_id=? AND level=? AND node_index=?", (log_id, level, idx)).fetchone()
        return row[0] if row else None
    def size(items):
        return sum(len(f"{i * (1 << l)}+{1 << l}|{text(l, i) or ''}\n".encode()) for l, i in items)
    target = lower if lower is not None else max(1, budget // 2)
    summary_warnings = set()
    while size(cover) > budget:
        candidates = []
        for p in range(len(cover)-1):
            l, i = cover[p]; rl, ri = cover[p+1]
            if l == rl and i % 2 == 0 and ri == i + 1:
                last = (i + 2) * (1 << l) - 1
                candidates.append(((total - last) / (1 << l), p, l, i))
        if not candidates:
            # Never fabricate a parent range: a lone odd edge (or a single-message
            # log) remains the same real node. Rendering below can abbreviate it.
            break
        _, pos, level, idx = max(candidates, key=lambda x:(x[0], -x[3]))
        left, right = text(level,idx), text(level,idx+1)
        cached = conn.execute("SELECT text,method FROM chat_nodes WHERE log_id=? AND level=? AND node_index=?", (log_id,level+1,idx//2)).fetchone()
        parent = cached[0] if cached else None
        method = cached[1] if cached else "concat"
        # A provisional row is a retry marker, not a completed immutable summary.
        if cached and cached[1] == "provisional":
            parent = None
        if parent is None:
            joined = f"{left} {right}"
            tokens = 0
            if len(joined.encode()) > MAX_NODE_BYTES and summarize:
                today = date.today().isoformat()
                used = conn.execute("SELECT tokens FROM chat_summary_usage WHERE usage_date=?", (today,)).fetchone()
                remaining = daily_token_limit - (used[0] if used else 0)
                children = [left or "", right or ""]
                try:
                    # Reserve conservative byte-count input plus the full 512-byte
                    # target output before invoking a provider. Unknown failures keep
                    # this reservation so repeated retries cannot spend without bound.
                    reserve = reserve_tokens(children) if reserve_tokens else sum(len(x.encode("utf-8")) for x in children) + MAX_NODE_BYTES
                except Exception:
                    reserve = daily_token_limit + 1
                if isinstance(reserve,int) and not isinstance(reserve,bool) and 0 <= reserve <= remaining:
                    reservation = remaining  # reserve all remaining tokens so a crash cannot repeat this day's calls
                    conn.execute("INSERT INTO chat_summary_usage VALUES (?,?) ON CONFLICT(usage_date) DO UPDATE SET tokens=tokens+excluded.tokens", (today, reservation))
                    conn.commit()  # durable before provider execution; crash leaves the full reservation spent
                    try:
                        result, tokens = summarize(children)
                    except Exception as exc:
                        if isinstance(exc, SummaryNotInvoked):
                            conn.execute("UPDATE chat_summary_usage SET tokens=tokens-? WHERE usage_date=?", (reservation,today))
                            summary_warnings.add("summary_provider_unavailable")
                        else:
                            summary_warnings.add("summary_provider_failed")
                            usage = getattr(exc, "usage", None)
                            valid_usage = isinstance(usage,tuple) and len(usage)==2 and all(isinstance(x,int) and not isinstance(x,bool) and x>=0 for x in usage)
                            actual = sum(usage) if valid_usage else reservation
                            if not valid_usage:
                                summary_warnings.add("failed_summary_usage_unknown_reserved")
                            if actual > remaining:
                                summary_warnings.add("actual_summary_usage_exceeded_budget")
                            conn.execute("UPDATE chat_summary_usage SET tokens=tokens+? WHERE usage_date=?", (max(reservation, actual)-reservation, today))
                        result, tokens = None, -1
                    else:
                        valid_usage = isinstance(tokens,int) and not isinstance(tokens,bool) and tokens>0
                        actual = tokens if valid_usage else reservation
                        if not valid_usage:
                            summary_warnings.add("summary_usage_unknown_reserved")
                        if actual > remaining:
                            summary_warnings.add("actual_summary_usage_exceeded_budget")
                        conn.execute("UPDATE chat_summary_usage SET tokens=tokens+? WHERE usage_date=?", (actual-reservation, today))
                        if result and valid_usage and tokens <= remaining:
                            raw = _clean(result).encode("utf-8")[:MAX_NODE_BYTES]
                            parent = raw.decode("utf-8", "ignore")
                            method = "summary"
                else:
                    summary_warnings.add("daily_summary_budget_insufficient_for_reservation")
            elif len(joined.encode()) > MAX_NODE_BYTES:
                summary_warnings.add("summary_provider_unavailable")
            if parent is None and len(joined.encode()) <= MAX_NODE_BYTES:
                parent, method = joined, "concat"
            if parent is None:
                parent, method = _placeholder(left or "", right or ""), "provisional"
            from .store import now
            conn.execute("INSERT INTO chat_nodes VALUES (?,?,?,?,?,?) ON CONFLICT(log_id,level,node_index) DO UPDATE SET text=excluded.text,method=excluded.method,created_at=excluded.created_at", (log_id,level+1,idx//2,parent,method,now()))
        cover[pos:pos+2] = [(level+1,idx//2)]
        if size(cover) <= target:
            break
    from .store import now
    import json
    display = [text(l,i) or '[未要約]' for l,i in cover]
    def render_lines():
        return "\n".join(f"{i*(1<<l)}+{1<<l}|{value}" for (l,i),value in zip(cover,display))
    rendered = render_lines()
    # A tiny budget may be smaller than an unabridged single leaf. Preserve its
    # true interval and reduce only the displayed text; never invent coverage.
    if len(rendered.encode()) > budget:
        display = ['未要約' if value != '未要約' else value for value in display]
        rendered = render_lines()
    byte_count = len(rendered.encode())
    header = f'<memory log="{log_id}" T={total} bytes={byte_count}>\n'
    output = header + rendered + "\n</memory>"
    conn.execute("INSERT INTO chat_views VALUES (?,?,?,?,?) ON CONFLICT(log_id,budget) DO UPDATE SET total=excluded.total,nodes=excluded.nodes,created_at=excluded.created_at", (log_id,budget,total,json.dumps(cover),now()))
    return {"log_id":log_id,"total":total,"bytes":byte_count,"nodes":cover,"text":output,"summary_warnings":sorted(summary_warnings)}
