"""Session-local OptChat-style binary views with on-demand folding."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from typing import Callable

MAX_NODE_BYTES = 512
MAX_SUMMARY_CALLS_PER_LEARN = 8


@dataclass(frozen=True)
class SummaryResult:
    """Summary plus explicit provider accounting metadata, when known."""
    text: str
    usage_tokens: int | None
    provider_known: bool
    budget_exempt: bool = False


class SummaryNotInvoked(RuntimeError):
    """Provider resolution failed before any external completion was attempted."""


def _summary_fields(value):
    if isinstance(value, SummaryResult):
        return value.text, value.usage_tokens, value.provider_known, value.budget_exempt
    text, usage = value
    return text, usage, False, False


def bound_summary_text(response: str) -> str:
    """Clean and cap a successful summary, adding an explicit UTF-8-safe marker."""
    cleaned = _clean(response)
    if not cleaned:
        return ""
    raw = cleaned.encode("utf-8")
    if len(raw) <= MAX_NODE_BYTES:
        return cleaned
    marker = "…[省略]"
    prefix = raw[:MAX_NODE_BYTES - len(marker.encode("utf-8"))].decode("utf-8", "ignore")
    return prefix + marker


def estimate_summary_usage_bound(reservation: int, response: str | None) -> int:
    """Estimate unknown token usage from UTF-8 input bytes and the output bound."""
    input_bound = max(0, reservation - MAX_NODE_BYTES)
    output_bytes = len(response.encode("utf-8")) if isinstance(response, str) else 0
    return input_bound + max(MAX_NODE_BYTES, output_bytes)


def _record_estimated_usage(conn: sqlite3.Connection, usage_date: str, tokens: int) -> None:
    conn.execute("INSERT INTO chat_summary_estimated_usage VALUES (?,?) ON CONFLICT(usage_date) DO UPDATE SET tokens=tokens+excluded.tokens",
                 (usage_date, tokens))

DDL = (
    "CREATE TABLE IF NOT EXISTS chat_nodes (log_id TEXT NOT NULL REFERENCES logs(log_id), level INTEGER NOT NULL, node_index INTEGER NOT NULL, text TEXT NOT NULL, method TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY(log_id,level,node_index))",
    "CREATE TABLE IF NOT EXISTS chat_views (log_id TEXT NOT NULL REFERENCES logs(log_id), budget INTEGER NOT NULL, total INTEGER NOT NULL, nodes TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY(log_id,budget))",
    "CREATE TABLE IF NOT EXISTS chat_summary_usage (usage_date TEXT PRIMARY KEY, tokens INTEGER NOT NULL DEFAULT 0)",
)


def ensure_schema(conn: sqlite3.Connection) -> None:
    for sql in DDL:
        conn.execute(sql)
    conn.execute("CREATE TABLE IF NOT EXISTS chat_summary_estimated_usage (usage_date TEXT PRIMARY KEY, tokens INTEGER NOT NULL DEFAULT 0)")
    conn.execute("""CREATE TABLE IF NOT EXISTS chat_summary_attempts (
        attempt_id INTEGER PRIMARY KEY, usage_date TEXT NOT NULL, scope TEXT NOT NULL,
        scope_id TEXT NOT NULL, interval_start INTEGER, interval_end INTEGER,
        outcome TEXT NOT NULL, failure_kind TEXT NOT NULL, usage_state TEXT NOT NULL,
        input_tokens INTEGER, output_tokens INTEGER, reserved_tokens INTEGER NOT NULL)""")


def _clear_callback_usage(callback: Callable) -> bool:
    try:
        callback.last_usage = None
        return True
    except (AttributeError, TypeError):
        return False


def _valid_usage_tuple(usage: object) -> bool:
    return isinstance(usage, tuple) and len(usage) == 2 and all(
        isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in usage)


def record_summary_attempt(conn: sqlite3.Connection, *, scope: str, scope_id: str,
                           interval: tuple[int, int] | None, outcome: str,
                           failure_kind: str = "none", usage: tuple[int, int] | None = None,
                           reserved: int = 0) -> None:
    """Persist allowlisted accounting metadata only; never exception/provider text."""
    valid = isinstance(usage, tuple) and len(usage) == 2 and all(
        isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in usage)
    conn.execute("""INSERT INTO chat_summary_attempts
        (usage_date,scope,scope_id,interval_start,interval_end,outcome,failure_kind,
         usage_state,input_tokens,output_tokens,reserved_tokens)
        VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (date.today().isoformat(), scope, scope_id,
         interval[0] if interval else None, interval[1] if interval else None,
         outcome, failure_kind if failure_kind in {"timeout", "rejected", "unavailable", "exit", "provider_error", "none"} else "provider_error",
         "known" if valid else "unknown", usage[0] if valid else None, usage[1] if valid else None,
         max(0, reserved)))


def _clean(text: str) -> str:
    return " ".join(text.split())


def _render_output(log_id: str, total: int, lines: str) -> tuple[str,int]:
    """Render and count the complete wrapper, including its self-reported byte count."""
    byte_count=0
    for _ in range(16):
        header=f'<memory log="{log_id}" T={total} bytes={byte_count}>\n'
        output=header+lines+"\n</memory>"
        actual=len(output.encode("utf-8"))
        if actual==byte_count:
            return output,actual
        byte_count=actual
    raise RuntimeError("view byte-count header did not converge")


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
               daily_token_limit: int = 200_000, saved_nodes_only: bool = False,
               interval: tuple[int, int] | None = None) -> dict:
    """Build a budget-bounded complete cover; summarize only siblings actually folded.

    summarize receives two lines and returns (summary, billed_tokens). If absent or
    the separate daily allowance is exhausted, a deterministic provisional line is used.
    """
    if budget <= 0:
        raise ValueError("budget must be positive")
    ensure_schema(conn)
    if not saved_nodes_only:
        _ensure_leaves(conn, log_id)
    total = conn.execute("SELECT COUNT(*) FROM messages WHERE log_id=?", (log_id,)).fetchone()[0]
    start, end = interval if interval is not None else (0, total - 1)
    empty_full_view = interval is None and total == 0
    if start < 0 or (end < start and not empty_full_view) or end >= total:
        raise ValueError("invalid or incomplete view interval")
    if [row[0] for row in conn.execute("SELECT seq FROM messages WHERE log_id=? AND seq BETWEEN ? AND ? ORDER BY seq",
                                       (log_id, start, end))] != list(range(start, end + 1)):
        raise ValueError("view interval is not fully present")
    # Reject an impossible budget before any summary provider can be called.
    minimum_cover=[]
    cursor=start
    remaining=end-start+1
    while remaining:
        level=remaining.bit_length()-1
        while cursor % (1<<level):
            level-=1
        count=1<<level
        minimum_cover.append((level,cursor//count))
        cursor+=count; remaining-=count
    minimum_lines=[f"{index*(1<<level)}+{1<<level}|未要約" for level,index in minimum_cover]
    _,minimum_bytes=_render_output(log_id,total,"\n".join(minimum_lines))
    if budget < minimum_bytes:
        raise ValueError(f"view budget is too small; minimum is {minimum_bytes} UTF-8 bytes")
    # Build a gap-free cover from immutable cached nodes, folding the due-eldest pair.
    cover = [(0, i) for i in range(start, end + 1)]
    def text(level, idx):
        row = conn.execute("SELECT text FROM chat_nodes WHERE log_id=? AND level=? AND node_index=?", (log_id, level, idx)).fetchone()
        return row[0] if row else None
    def render(items, values=None):
        values=values if values is not None else [text(l,i) or "" for l,i in items]
        lines="\n".join(f"{i*(1<<l)}+{1<<l}|{value}" for (l,i),value in zip(items,values))
        return _render_output(log_id,total,lines)
    def size(items):
        return render(items)[1]
    target = min(lower if lower is not None else max(1,budget//2),budget)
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
        child_methods = conn.execute("SELECT method FROM chat_nodes WHERE log_id=? AND level=? AND node_index IN (?,?)",
                                     (log_id, level, idx, idx + 1)).fetchall()
        children_pending = len(child_methods) != 2 or any(row[0] == "provisional" for row in child_methods)
        if children_pending:
            parent = None
        # A provisional row is a retry marker, not a completed immutable summary.
        if cached and cached[1] == "provisional":
            parent = None
        if parent is None:
            if children_pending:
                from .store import now
                parent, method = _placeholder(left or "", right or ""), "provisional"
                conn.execute("INSERT INTO chat_nodes VALUES (?,?,?,?,?,?) ON CONFLICT(log_id,level,node_index) DO UPDATE SET text=excluded.text,method=excluded.method,created_at=excluded.created_at",
                             (log_id,level+1,idx//2,parent,method,now()))
                cover[pos:pos+2] = [(level+1,idx//2)]
                summary_warnings.add("fold_pending")
                continue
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
                    reserve_valid = isinstance(reserve, int) and not isinstance(reserve, bool) and reserve >= 0
                except Exception:
                    reserve, reserve_valid = daily_token_limit + 1, False
                expected_exempt = getattr(summarize, "budget_exempt", False) is True
                if reserve_valid and (reserve <= remaining or expected_exempt):
                    try:
                        summarize.fallback_allowed = reserve <= remaining
                    except (AttributeError, TypeError):
                        pass
                    reservation = remaining
                    conn.execute("INSERT INTO chat_summary_usage VALUES (?,?) ON CONFLICT(usage_date) DO UPDATE SET tokens=tokens+excluded.tokens", (today, reservation))
                    conn.commit()
                    provider_known = budget_exempt = False
                    callback_usage_cleared = _clear_callback_usage(summarize)
                    try:
                        result, tokens, provider_known, budget_exempt = _summary_fields(summarize(children))
                        raw_usage = getattr(summarize, "last_usage", None) if callback_usage_cleared else None
                        record_summary_attempt(conn, scope="session", scope_id=log_id, interval=(start, end),
                                               outcome="success", failure_kind=getattr(summarize, "last_fm_failure_kind", "none"),
                                               usage=raw_usage if isinstance(raw_usage, tuple) else ((tokens, 0) if isinstance(tokens, int) and tokens >= 0 else None),
                                               reserved=reservation)
                    except Exception as exc:
                        exc_usage = getattr(exc, "usage", None)
                        if not _valid_usage_tuple(exc_usage) and callback_usage_cleared:
                            exc_usage = getattr(summarize, "last_usage", None)
                        name = type(exc).__name__.lower()
                        failure_kind = getattr(summarize, "last_fm_failure_kind", None) or (
                            "timeout" if "timeout" in name else "unavailable" if "unavailable" in name else
                            "exit" if "exit" in name else "rejected" if "rejected" in name else
                            "provider_error" if not isinstance(exc, SummaryNotInvoked) else "unavailable")
                        record_summary_attempt(conn, scope="session", scope_id=log_id, interval=(start, end),
                                               outcome="not_invoked" if isinstance(exc, SummaryNotInvoked) else "failure",
                                               failure_kind=failure_kind, usage=exc_usage, reserved=reservation)
                        if isinstance(exc, SummaryNotInvoked):
                            conn.execute("UPDATE chat_summary_usage SET tokens=tokens-? WHERE usage_date=?", (reservation,today))
                            summary_warnings.add("summary_provider_unavailable")
                        else:
                            summary_warnings.add("summary_provider_failed")
                            usage = exc_usage
                            valid_usage = _valid_usage_tuple(usage)
                            if valid_usage:
                                actual_failed = sum(usage)
                                conn.execute("UPDATE chat_summary_usage SET tokens=tokens+? WHERE usage_date=?",
                                             (actual_failed - reservation, today))
                                if actual_failed > remaining:
                                    summary_warnings.add("actual_summary_usage_exceeded_budget")
                            else:
                                summary_warnings.add("failed_summary_usage_unknown_reserved")
                        result, tokens = None, -1
                    if result is not None:
                        clean_result = bound_summary_text(result)
                        output_bounded = bool(clean_result)
                        usage_known = isinstance(tokens,int) and not isinstance(tokens,bool) and tokens>=0
                        estimated = bool(budget_exempt and provider_known and not usage_known)
                        estimated_tokens = estimate_summary_usage_bound(reserve, result) if estimated else 0
                        actual = tokens if usage_known else (estimated_tokens if estimated else reservation)
                        if estimated:
                            summary_warnings.add("summary_usage_estimated_from_utf8_upper_bound")
                            _record_estimated_usage(conn, today, estimated_tokens)
                        if budget_exempt and provider_known:
                            conn.execute("UPDATE chat_summary_usage SET tokens=tokens-? WHERE usage_date=?", (reservation,today))
                            summary_warnings.add("summary_usage_local_fm_exempt")
                            method = "summary_fm_estimated" if estimated else "summary_fm"
                        elif not usage_known and not estimated:
                            summary_warnings.add("summary_usage_unknown_reserved")
                        if actual > remaining and not (budget_exempt and provider_known):
                            summary_warnings.add("actual_summary_usage_exceeded_budget")
                        if not (budget_exempt and provider_known):
                            conn.execute("UPDATE chat_summary_usage SET tokens=tokens+? WHERE usage_date=?", (actual-reservation, today))
                        if output_bounded and ((budget_exempt and provider_known) or actual <= remaining):
                            parent = clean_result
                            method = method if (budget_exempt and provider_known) else ("summary_usage_unknown_reserved" if not usage_known else "summary")
                    conn.commit()
                else:
                    summary_warnings.add("daily_summary_budget_insufficient_for_reservation" if reserve_valid else "summary_usage_bound_unavailable")
            elif len(joined.encode()) > MAX_NODE_BYTES:
                summary_warnings.add("summary_provider_unavailable")
            if parent is None and len(joined.encode()) <= MAX_NODE_BYTES:
                parent, method = joined, "concat"
            if parent is None:
                parent, method = _placeholder(left or "", right or ""), "provisional"
                summary_warnings.add("fold_pending")
            from .store import now
            conn.execute("INSERT INTO chat_nodes VALUES (?,?,?,?,?,?) ON CONFLICT(log_id,level,node_index) DO UPDATE SET text=excluded.text,method=excluded.method,created_at=excluded.created_at", (log_id,level+1,idx//2,parent,method,now()))
        cover[pos:pos+2] = [(level+1,idx//2)]
        if size(cover) <= target:
            break
    from .store import now
    import json
    display=[text(l,i) or '[未要約]' for l,i in cover]
    output,byte_count=render(cover,display)
    # Abbreviate text only; never alter or invent covered message ranges.
    if byte_count>budget:
        display=['未要約' for _ in cover]
        output,byte_count=render(cover,display)
    if byte_count>budget:
        raise ValueError(f"view budget is too small for a complete cover; minimum is {minimum_bytes} UTF-8 bytes")
    if interval is None:
        conn.execute("INSERT INTO chat_views VALUES (?,?,?,?,?) ON CONFLICT(log_id,budget) DO UPDATE SET total=excluded.total,nodes=excluded.nodes,created_at=excluded.created_at", (log_id,budget,total,json.dumps(cover),now()))
    return {"log_id":log_id,"total":total,"bytes":byte_count,"nodes":cover,"text":output,"summary_warnings":sorted(summary_warnings)}
