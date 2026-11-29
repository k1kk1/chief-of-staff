"""Source-isolated temporary views for exact triage candidates."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import date
from typing import Callable

MAX_VIEW_CHARS = 4000
MAX_NODE_BYTES = 512


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS chat_candidate_nodes (
        candidate_id TEXT NOT NULL, message_hash TEXT NOT NULL, level INTEGER NOT NULL,
        node_index INTEGER NOT NULL, text TEXT NOT NULL, method TEXT NOT NULL,
        PRIMARY KEY(candidate_id,message_hash,level,node_index))""")
    conn.execute("CREATE TABLE IF NOT EXISTS chat_summary_usage (usage_date TEXT PRIMARY KEY, tokens INTEGER NOT NULL DEFAULT 0)")
    conn.execute("CREATE TABLE IF NOT EXISTS chat_summary_estimated_usage (usage_date TEXT PRIMARY KEY, tokens INTEGER NOT NULL DEFAULT 0)")
    conn.execute("""CREATE TABLE IF NOT EXISTS chat_candidate_views (
        candidate_id TEXT PRIMARY KEY, message_ids_hash TEXT NOT NULL,
        rendered_view_hash TEXT NOT NULL, source_content_hash TEXT NOT NULL DEFAULT '')""")
    columns = {row[1] for row in conn.execute("PRAGMA table_info(chat_candidate_views)")}
    if "source_content_hash" not in columns:
        conn.execute("ALTER TABLE chat_candidate_views ADD COLUMN source_content_hash TEXT NOT NULL DEFAULT ''")
    from .view import ensure_schema as ensure_summary_schema
    ensure_summary_schema(conn)


def _clean(text: str) -> str:
    return " ".join(text.split())


def _leaf(text: str) -> str:
    # Candidate views have their own 4,000-character total budget. Keep each
    # source body intact here; the fold hierarchy, not an arbitrary byte prefix,
    # decides what can be shown when the complete view does not fit.
    return _clean(text)


def _placeholder(a: str, b: str) -> str:
    return f"{a[:240]} {b[:240]} [未要約]"


def _summary_fields(value):
    from .view import SummaryResult
    if isinstance(value, SummaryResult):
        return value.text, value.usage_tokens, value.provider_known, value.budget_exempt
    summary, usage = value
    return summary, usage, False, False


def _bounded_summary_text(response: str) -> str:
    from .view import bound_summary_text
    return bound_summary_text(response)


def _estimated_usage_bound(reservation: int, response: str | None) -> int:
    from .view import estimate_summary_usage_bound
    return estimate_summary_usage_bound(reservation, response)


def _record_estimated_usage(conn: sqlite3.Connection, usage_date: str, tokens: int) -> None:
    conn.execute("INSERT INTO chat_summary_estimated_usage VALUES (?,?) ON CONFLICT(usage_date) DO UPDATE SET tokens=tokens+excluded.tokens",
                 (usage_date, tokens))


def _utf8_chunks(text: str, limit: int = MAX_NODE_BYTES) -> list[str]:
    """Split text on code-point boundaries without dropping any characters."""
    chunks: list[str] = []
    current: list[str] = []
    size = 0
    for char in text:
        char_size = len(char.encode("utf-8"))
        if current and size + char_size > limit:
            chunks.append("".join(current))
            current, size = [], 0
        current.append(char)
        size += char_size
    if current:
        chunks.append("".join(current))
    return chunks


def _fold_body(conn: sqlite3.Connection, candidate_id: str, cache_hash: str, message_index: int,
               body: str, *, summarize: Callable[[list[str]], tuple[str, int]] | None,
               reserve_tokens: Callable[[list[str]], int] | None, daily_token_limit: int,
               warnings: set[str]) -> str:
    """Fold one oversized source body in a separate, message-scoped binary tree."""
    namespace = f"{cache_hash}:message:{message_index}"
    leaves = _utf8_chunks(body)
    for index, text in enumerate(leaves):
        conn.execute("INSERT OR IGNORE INTO chat_candidate_nodes VALUES (?,?,?,?,?,?)",
                     (candidate_id, namespace, 0, index, text, "chunk"))
    level = 0
    count = len(leaves)
    while count > 1:
        next_count = (count + 1) // 2
        for index in range(next_count):
            cached = conn.execute("SELECT text,method FROM chat_candidate_nodes WHERE candidate_id=? AND message_hash=? AND level=? AND node_index=?",
                                  (candidate_id, namespace, level + 1, index)).fetchone()
            if cached and cached[1] != "provisional":
                continue
            left = conn.execute("SELECT text,method FROM chat_candidate_nodes WHERE candidate_id=? AND message_hash=? AND level=? AND node_index=?",
                                (candidate_id, namespace, level, index * 2)).fetchone()
            right = (conn.execute("SELECT text,method FROM chat_candidate_nodes WHERE candidate_id=? AND message_hash=? AND level=? AND node_index=?",
                                  (candidate_id, namespace, level, index * 2 + 1)).fetchone()
                     if index * 2 + 1 < count else None)
            if right is None:
                conn.execute("INSERT OR REPLACE INTO chat_candidate_nodes VALUES (?,?,?,?,?,?)",
                             (candidate_id, namespace, level + 1, index, left[0], "carry"))
                continue
            if left[1] == "provisional" or right[1] == "provisional":
                warnings.add("fold_pending")
                return "未要約"
            joined = left[0] + " " + right[0]
            release_reservation = False
            provider_not_invoked = False
            result, method = (joined, "concat") if len(joined.encode("utf-8")) <= MAX_NODE_BYTES else (None, "provisional")
            if result is None and summarize:
                today = date.today().isoformat()
                used_row = conn.execute("SELECT tokens FROM chat_summary_usage WHERE usage_date=?", (today,)).fetchone()
                used = used_row[0] if used_row else 0
                remaining = daily_token_limit - used
                children = [left[0], right[0]]
                try:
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
                    conn.execute("INSERT INTO chat_summary_usage VALUES (?,?) ON CONFLICT(usage_date) DO UPDATE SET tokens=tokens+excluded.tokens",
                                 (today, remaining))
                    conn.commit()
                    release_reservation = False
                    provider_known = budget_exempt = False
                    from .view import _clear_callback_usage
                    callback_usage_cleared = _clear_callback_usage(summarize)
                    try:
                        summary, tokens, provider_known, budget_exempt = _summary_fields(summarize(children))
                        from .view import record_summary_attempt
                        raw_usage = getattr(summarize, "last_usage", None) if callback_usage_cleared else None
                        record_summary_attempt(conn, scope="candidate", scope_id=candidate_id,
                                               interval=(message_index, message_index), outcome="success",
                                               failure_kind=getattr(summarize, "last_fm_failure_kind", "none"),
                                               usage=raw_usage if isinstance(raw_usage, tuple) else ((tokens, 0) if isinstance(tokens, int) and tokens >= 0 else None),
                                               reserved=remaining)
                    except Exception as exc:
                        from .view import SummaryNotInvoked, _valid_usage_tuple, record_summary_attempt
                        exc_usage = getattr(exc, "usage", None)
                        if not _valid_usage_tuple(exc_usage) and callback_usage_cleared:
                            exc_usage = getattr(summarize, "last_usage", None)
                        name = type(exc).__name__.lower()
                        failure_kind = getattr(summarize, "last_fm_failure_kind", None) or (
                            "timeout" if "timeout" in name else "unavailable" if "unavailable" in name else
                            "exit" if "exit" in name else "rejected" if "rejected" in name else
                            "provider_error" if not isinstance(exc, SummaryNotInvoked) else "unavailable")
                        record_summary_attempt(conn, scope="candidate", scope_id=candidate_id,
                                               interval=(message_index, message_index),
                                               outcome="not_invoked" if isinstance(exc, SummaryNotInvoked) else "failure",
                                               failure_kind=failure_kind, usage=exc_usage, reserved=remaining)
                        summary, tokens = None, -1
                        if isinstance(exc, SummaryNotInvoked):
                            release_reservation = True
                            provider_not_invoked = True
                            conn.execute("UPDATE chat_summary_usage SET tokens=tokens-? WHERE usage_date=?", (remaining, today))
                            warnings.add("summary_provider_unavailable")
                        else:
                            warnings.add("summary_provider_failed")
                            usage = exc_usage
                            from .view import _valid_usage_tuple
                            valid_usage = _valid_usage_tuple(usage)
                            if valid_usage:
                                actual_failed = sum(usage)
                                conn.execute("UPDATE chat_summary_usage SET tokens=tokens+? WHERE usage_date=?",
                                             (actual_failed - remaining, today))
                                if actual_failed > remaining:
                                    warnings.add("actual_summary_usage_exceeded_budget")
                            else:
                                warnings.add("failed_summary_usage_unknown_reserved")
                    clean_summary = _bounded_summary_text(summary) if summary else ""
                    output_bounded = bool(clean_summary)
                    usage_known = isinstance(tokens, int) and not isinstance(tokens, bool) and tokens >= 0
                    estimated = bool(budget_exempt and provider_known and not usage_known)
                    estimated_tokens = _estimated_usage_bound(reserve, summary) if estimated else 0
                    actual = tokens if usage_known else (estimated_tokens if estimated else remaining)
                    if estimated:
                        warnings.add("summary_usage_estimated_from_utf8_upper_bound")
                        _record_estimated_usage(conn, today, estimated_tokens)
                    if budget_exempt and provider_known:
                        conn.execute("UPDATE chat_summary_usage SET tokens=tokens-? WHERE usage_date=?", (remaining, today))
                        release_reservation = True
                        warnings.add("summary_usage_local_fm_exempt")
                    elif not usage_known and not estimated:
                        warnings.add("summary_usage_unknown_reserved")
                    if actual > remaining and not (budget_exempt and provider_known):
                        warnings.add("actual_summary_usage_exceeded_budget")
                    if not release_reservation:
                        conn.execute("UPDATE chat_summary_usage SET tokens=tokens+? WHERE usage_date=?", (actual - remaining, today))
                    if output_bounded and ((budget_exempt and provider_known) or actual <= remaining):
                        method = ("summary_fm_estimated" if estimated else "summary_fm") if (budget_exempt and provider_known) else ("summary_usage_unknown_reserved" if not usage_known else "summary")
                        result = clean_summary
                    conn.commit()
                else:
                    warnings.add("daily_summary_budget_insufficient_for_reservation" if reserve_valid else "summary_usage_bound_unavailable")
            if result is None:
                conn.execute("INSERT OR REPLACE INTO chat_candidate_nodes VALUES (?,?,?,?,?,?)",
                             (candidate_id, namespace, level + 1, index, "未要約", "provisional"))
                warnings.add("fold_pending")
                return "未要約"
            conn.execute("INSERT OR REPLACE INTO chat_candidate_nodes VALUES (?,?,?,?,?,?)",
                         (candidate_id, namespace, level + 1, index, result, method))
            if provider_not_invoked:
                warnings.add("fold_pending")
                return "未要約"
        count, level = next_count, level + 1
    return conn.execute("SELECT text FROM chat_candidate_nodes WHERE candidate_id=? AND message_hash=? AND level=? AND node_index=0",
                         (candidate_id, namespace, level)).fetchone()[0]


def _bind_view(conn: sqlite3.Connection, candidate_id: str, message_ids_hash: str,
               source_content_hash: str, text: str, warnings: list[str]) -> dict:
    view_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
    conn.execute("""INSERT INTO chat_candidate_views
        (candidate_id,message_ids_hash,rendered_view_hash,source_content_hash) VALUES (?,?,?,?)
        ON CONFLICT(candidate_id) DO UPDATE SET message_ids_hash=excluded.message_ids_hash,
        rendered_view_hash=excluded.rendered_view_hash,source_content_hash=excluded.source_content_hash""",
        (candidate_id, message_ids_hash, view_hash, source_content_hash))
    conn.commit()
    return {"candidate_id": candidate_id, "message_ids_hash": message_ids_hash,
            "rendered_view_hash": view_hash, "source_content_hash": source_content_hash,
            "text": text, "chars": len(text), "warnings": warnings}


def verify_candidate_view_binding(conn: sqlite3.Connection, *, candidate_id: str,
                                  message_ids_hash: str, view_hash: str) -> bool:
    """Check that these exact view bytes are the latest generated candidate view."""
    row = conn.execute("""SELECT message_ids_hash,rendered_view_hash FROM chat_candidate_views
        WHERE candidate_id=?""", (candidate_id,)).fetchone()
    return bool(row and row[0] == message_ids_hash and row[1] == view_hash)


def build_candidate_view(conn: sqlite3.Connection, candidate: dict, *, budget: int = MAX_VIEW_CHARS,
                         summarize: Callable[[list[str]], tuple[str, int]] | None = None,
                         reserve_tokens: Callable[[list[str]], int] | None = None,
                         daily_token_limit: int = 200_000) -> dict:
    """Build/reuse an exact-source candidate view. None text outside its IDs is read."""
    if not isinstance(budget, int) or isinstance(budget, bool) or budget <= 0 or budget > MAX_VIEW_CHARS:
        raise ValueError("budget must be between 1 and 4000 characters")
    try:
        candidate_id = str(candidate["candidate_id"])
        log_id = str(candidate["log_id"])
        message_ids = list(candidate["message_ids"])
        source_id = str(candidate["source_id"])
    except (KeyError, TypeError) as exc:
        raise ValueError("invalid candidate") from exc
    if not message_ids or any(not isinstance(uid, str) for uid in message_ids):
        raise ValueError("candidate has no exact message identity set")
    # Resolve the candidate from durable candidate state, never a caller-supplied broad range.
    ensure_schema(conn)
    # A binding applies only to the most recently generated view; revoke it before
    # any work so an interrupted or failed render cannot leave stale view authority.
    conn.execute("DELETE FROM chat_candidate_views WHERE candidate_id=?", (candidate_id,))
    conn.commit()
    saved = conn.execute("SELECT log_id,source_id,message_ids_json,message_ids_hash FROM chat_triage_candidates WHERE candidate_id=?", (candidate_id,)).fetchone()
    encoded = json.dumps(message_ids, ensure_ascii=False, separators=(",", ":"))
    digest = hashlib.sha256(encoded.encode()).hexdigest()
    if saved is not None and (saved[0] != log_id or saved[1] != source_id or saved[2] != encoded or saved[3] != digest):
        raise ValueError("candidate identity does not match persisted candidate")
    placeholders = ",".join("?" for _ in message_ids)
    rows = conn.execute(f"""SELECT m.seq,m.source_id,m.source_uid,b.body FROM messages m
        JOIN message_bodies b ON b.body_id=m.body_id WHERE m.log_id=? AND m.source_id=?
        AND m.source_uid IN ({placeholders})""", (log_id, source_id, *message_ids)).fetchall()
    by_uid = {str(row["source_uid"]): row for row in rows}
    if len(by_uid) != len(message_ids) or any(uid not in by_uid for uid in message_ids):
        raise ValueError("candidate messages changed or are incomplete")
    if [str(by_uid[uid]["source_uid"]) for uid in message_ids] != message_ids:
        raise ValueError("candidate message order changed")
    raw_bodies = [str(by_uid[uid]["body"]) for uid in message_ids]
    source_content_hash = hashlib.sha256(json.dumps(raw_bodies, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
    bodies = [_leaf(body) for body in raw_bodies]
    # Fold cache keys include the body snapshot while public bindings use the IDs hash.
    cache_hash = hashlib.sha256((digest + json.dumps(raw_bodies, ensure_ascii=False, separators=(",", ":"))).encode()).hexdigest()
    total = len(bodies)
    wrapper = lambda lines: f'<candidate id="{candidate_id}">\n' + "\n".join(lines) + "\n</candidate>"
    leaves = [f"{i}+1|{text}" for i, text in enumerate(bodies)]
    if len(wrapper(leaves)) <= budget:
        return _bind_view(conn, candidate_id, digest, source_content_hash, wrapper(leaves), [])
    # Oversized individual messages get a private chunk tree, then occupy one
    # ordinary candidate leaf so all published ranges and provenance stay message-based.
    warnings: set[str] = set()
    folded_bodies = [
        _fold_body(conn, candidate_id, cache_hash, i, text, summarize=summarize,
                   reserve_tokens=reserve_tokens, daily_token_limit=daily_token_limit,
                   warnings=warnings) if total == 1 or len(text) > MAX_VIEW_CHARS else text
        for i, text in enumerate(bodies)
    ]
    folded_leaves = [f"{i}+1|{text}" for i, text in enumerate(folded_bodies)]
    folded_view = wrapper(folded_leaves)
    if len(folded_view) <= budget:
        return _bind_view(conn, candidate_id, digest, source_content_hash, folded_view, sorted(warnings))
    for i, text in enumerate(folded_bodies):
        method = "provisional" if text == "未要約" else "leaf"
        conn.execute("INSERT OR REPLACE INTO chat_candidate_nodes VALUES (?,?,?,?,?,?)",
                     (candidate_id, cache_hash, 0, i, text, method))
    level = 0
    while len(wrapper([f"{i}+1|{v}" for i,v in enumerate(bodies)])) > budget and (1 << level) < total:
        width = 1 << level
        for idx in range(0, total // (width * 2)):
            cached = conn.execute("SELECT text,method FROM chat_candidate_nodes WHERE candidate_id=? AND message_hash=? AND level=? AND node_index=?", (candidate_id,cache_hash,level+1,idx)).fetchone()
            if cached and cached[1] != "provisional":
                continue
            left_row = conn.execute("SELECT text,method FROM chat_candidate_nodes WHERE candidate_id=? AND message_hash=? AND level=? AND node_index=?",(candidate_id,cache_hash,level,idx*2)).fetchone()
            right_row = conn.execute("SELECT text,method FROM chat_candidate_nodes WHERE candidate_id=? AND message_hash=? AND level=? AND node_index=?",(candidate_id,cache_hash,level,idx*2+1)).fetchone()
            left, right = left_row[0], right_row[0]
            joined = left + " " + right
            result, method = None, "provisional"
            if left_row[1] == "provisional" or right_row[1] == "provisional":
                result, method = "未要約", "provisional"
            if result is None and len(joined.encode()) <= MAX_NODE_BYTES:
                result, method = joined, "concat"
            elif result is None and summarize:
                today = date.today().isoformat()
                used_row = conn.execute("SELECT tokens FROM chat_summary_usage WHERE usage_date=?",(today,)).fetchone()
                used = used_row[0] if used_row else 0
                remaining = daily_token_limit - used
                children = [left,right]
                try:
                    reserve = reserve_tokens(children) if reserve_tokens else sum(len(x.encode()) for x in children)+MAX_NODE_BYTES
                    reserve_valid = isinstance(reserve,int) and not isinstance(reserve,bool) and reserve >= 0
                except Exception:
                    reserve, reserve_valid = daily_token_limit + 1, False
                expected_exempt = getattr(summarize, "budget_exempt", False) is True
                if reserve_valid and (reserve <= remaining or expected_exempt):
                    try:
                        summarize.fallback_allowed = reserve <= remaining
                    except (AttributeError, TypeError):
                        pass
                    conn.execute("INSERT INTO chat_summary_usage VALUES (?,?) ON CONFLICT(usage_date) DO UPDATE SET tokens=tokens+excluded.tokens",(today,remaining)); conn.commit()
                    release_reservation = False
                    provider_known = budget_exempt = False
                    from .view import _clear_callback_usage
                    callback_usage_cleared = _clear_callback_usage(summarize)
                    try:
                        summary, tokens, provider_known, budget_exempt = _summary_fields(summarize(children))
                        from .view import record_summary_attempt
                        raw_usage = getattr(summarize, "last_usage", None) if callback_usage_cleared else None
                        record_summary_attempt(conn, scope="candidate", scope_id=candidate_id,
                                               interval=(0, total - 1), outcome="success",
                                               failure_kind=getattr(summarize, "last_fm_failure_kind", "none"),
                                               usage=raw_usage if isinstance(raw_usage, tuple) else ((tokens, 0) if isinstance(tokens, int) and tokens >= 0 else None),
                                               reserved=remaining)
                    except Exception as exc:
                        from .view import SummaryNotInvoked, _valid_usage_tuple, record_summary_attempt
                        exc_usage = getattr(exc, "usage", None)
                        if not _valid_usage_tuple(exc_usage) and callback_usage_cleared:
                            exc_usage = getattr(summarize, "last_usage", None)
                        name = type(exc).__name__.lower()
                        failure_kind = getattr(summarize, "last_fm_failure_kind", None) or (
                            "timeout" if "timeout" in name else "unavailable" if "unavailable" in name else
                            "exit" if "exit" in name else "rejected" if "rejected" in name else
                            "provider_error" if not isinstance(exc, SummaryNotInvoked) else "unavailable")
                        record_summary_attempt(conn, scope="candidate", scope_id=candidate_id,
                                               interval=(0, total - 1),
                                               outcome="not_invoked" if isinstance(exc, SummaryNotInvoked) else "failure",
                                               failure_kind=failure_kind, usage=exc_usage, reserved=remaining)
                        if isinstance(exc, SummaryNotInvoked):
                            release_reservation = True
                            conn.execute("UPDATE chat_summary_usage SET tokens=tokens-? WHERE usage_date=?", (remaining, today))
                            warnings.add("summary_provider_unavailable")
                        else:
                            warnings.add("summary_provider_failed")
                            usage = exc_usage
                            from .view import _valid_usage_tuple
                            valid_usage = _valid_usage_tuple(usage)
                            if valid_usage:
                                actual_failed = sum(usage)
                                conn.execute("UPDATE chat_summary_usage SET tokens=tokens+? WHERE usage_date=?",
                                             (actual_failed - remaining, today))
                                if actual_failed > remaining:
                                    warnings.add("actual_summary_usage_exceeded_budget")
                            else:
                                warnings.add("failed_summary_usage_unknown_reserved")
                        summary, tokens = None, -1
                    clean_summary = _bounded_summary_text(summary) if summary else ""
                    output_bounded = bool(clean_summary)
                    usage_known = isinstance(tokens,int) and not isinstance(tokens,bool) and tokens >= 0
                    estimated = bool(budget_exempt and provider_known and not usage_known)
                    estimated_tokens = _estimated_usage_bound(reserve, summary) if estimated else 0
                    actual = tokens if usage_known else (estimated_tokens if estimated else remaining)
                    if estimated:
                        warnings.add("summary_usage_estimated_from_utf8_upper_bound")
                        _record_estimated_usage(conn, today, estimated_tokens)
                    if budget_exempt and provider_known:
                        conn.execute("UPDATE chat_summary_usage SET tokens=tokens-? WHERE usage_date=?",(remaining,today))
                        release_reservation = True
                        warnings.add("summary_usage_local_fm_exempt")
                    elif not usage_known and not estimated:
                        warnings.add("summary_usage_unknown_reserved")
                    if actual > remaining and not (budget_exempt and provider_known):
                        warnings.add("actual_summary_usage_exceeded_budget")
                    if not release_reservation:
                        conn.execute("UPDATE chat_summary_usage SET tokens=tokens+? WHERE usage_date=?",(actual-remaining,today))
                    if output_bounded and ((budget_exempt and provider_known) or actual <= remaining):
                        result = clean_summary
                        method = ("summary_fm_estimated" if estimated else "summary_fm") if (budget_exempt and provider_known) else ("summary_usage_unknown_reserved" if not usage_known else "summary")
                    conn.commit()
                else:
                    warnings.add("daily_summary_budget_insufficient_for_reservation" if reserve_valid else "summary_usage_bound_unavailable")
            if result is None:
                result, method = _placeholder(left,right), "provisional"
                warnings.add("fold_pending")
            conn.execute("INSERT OR REPLACE INTO chat_candidate_nodes VALUES (?,?,?,?,?,?)",(candidate_id,cache_hash,level+1,idx,result,method))
        # Render the widest complete binary cover, retaining odd fringe leaves.
        cover=[]; pos=0
        while pos < total:
            chosen=None
            for lev in range(level+1,-1,-1):
                w=1<<lev
                if pos % w == 0 and pos+w <= total:
                    ix=pos//w
                    row=conn.execute("SELECT text,method FROM chat_candidate_nodes WHERE candidate_id=? AND message_hash=? AND level=? AND node_index=?",(candidate_id,cache_hash,lev,ix)).fetchone()
                    if row and row[1] != "provisional": chosen=(lev,ix,w,row[0]); break
            if chosen is None: chosen=(0,pos,1,bodies[pos])
            lev,ix,w,text=chosen; cover.append(f"{pos}+{w}|{text}"); pos+=w
        rendered=wrapper(cover)
        if len(rendered)<=budget:
            return _bind_view(conn, candidate_id, digest, source_content_hash, rendered, sorted(warnings))
        level += 1
    # All message identities remain represented; use succinct pending markers if no fold fits.
    markers=[]
    pos=0
    while pos<total:
        width=min(1 << max(level-1,0), total-pos)
        markers.append(f"{pos}+{width}|未要約")
        pos+=width
    rendered=wrapper(markers)
    if len(rendered)>budget:
        raise ValueError("budget too small for complete candidate view")
    return _bind_view(conn, candidate_id, digest, source_content_hash, rendered, sorted(warnings | {"fold_pending"}))
