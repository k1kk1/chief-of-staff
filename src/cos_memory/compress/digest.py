"""Deterministic safe digest construction and session segmentation (DD §8.4–8.5)."""
from __future__ import annotations

import json
from collections import Counter
from typing import Any, Callable, Iterable

from ..util import sha256_hex
from .triage import evaluate_segment

POLICY_VERSION = "triage-v2"
MAX_DIGEST_CHARS = 4000


def _payload(event: dict[str, Any]) -> dict[str, Any]:
    value = event.get("payload", {})
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


MAX_EVIDENCE_REFS = 20
MAX_UTTERANCES = 6
MAX_UTTERANCE_CHARS = 400
MAX_FINAL_REPORT_CHARS = 1200


def _pick_utterances(texts: list[str]) -> list[str]:
    if len(texts) > MAX_UTTERANCES:
        texts = texts[:3] + texts[-3:]
    return [t[:MAX_UTTERANCE_CHARS] for t in texts]


def build_digest(events: Iterable[dict[str, Any]], *, closed: bool = True) -> dict[str, Any]:
    rows = list(events)
    payloads = [_payload(e) for e in rows]
    users = [p.get("text") for e, p in zip(rows, payloads) if e.get("kind") == "user_message" and isinstance(p.get("text"), str)]
    corrections = [t for t in users if any(x in t.casefold() for x in ("違う", "そうではなく", "間違", "no,", "actually", "instead"))]
    # Keep the established string-list shape, but attach a result only when a
    # safe result in this same segment has the matching call_id. Never infer a
    # result from ordering or from another segment.
    calls_by_id: dict[str, int] = {}
    results_by_id: dict[str, list[dict[str, Any]]] = {}
    for event, payload in zip(rows, payloads):
        call_id = payload.get("call_id")
        if not isinstance(call_id, str):
            continue
        if event.get("kind") == "tool_call":
            calls_by_id[call_id] = calls_by_id.get(call_id, 0) + 1
        elif event.get("kind") == "tool_result":
            results_by_id.setdefault(call_id, []).append(payload)
    attempts = []
    for e, p in zip(rows, payloads):
        if e.get("kind") == "tool_call":
            name, args = p.get("name"), p.get("args_summary")
            attempt = " ".join(x for x in (name, args) if isinstance(x, str))
            call_id = p.get("call_id")
            result = None
            if (isinstance(call_id, str) and calls_by_id.get(call_id) == 1
                    and len(results_by_id.get(call_id, [])) == 1):
                result = results_by_id[call_id][0]
            status = result.get("outcome") if result else "unknown"
            if status not in ("success", "failed"):
                status = "unknown"
            attempt = f"{attempt} [result={status}]"
            attempts.append(attempt)
    results = [p for e, p in zip(rows, payloads) if e.get("kind") == "tool_result"]
    end = next((p for e, p in reversed(list(zip(rows, payloads))) if e.get("kind") == "turn_end"), {})
    raw_outcome = "unknown" if not results or end.get("reason") == "interrupted" else results[-1].get("outcome", "unknown")
    outcome = raw_outcome if raw_outcome in ("success", "failed", "unknown") else "unknown"
    failures = Counter(p["error_signature"] for p in results if p.get("outcome") == "failed" and isinstance(p.get("error_signature"), str))
    refs = [e.get("ref") for e in rows if isinstance(e.get("ref"), str)]
    if len(refs) > MAX_EVIDENCE_REFS:
        half = MAX_EVIDENCE_REFS // 2
        refs = refs[:half] + refs[-half:]
    utterances = _pick_utterances([t for t in users if t.strip()])
    final_report = next((p["text"][:MAX_FINAL_REPORT_CHARS] for e, p in reversed(list(zip(rows, payloads)))
                         if e.get("kind") == "assistant_message" and p.get("final") is True
                         and isinstance(p.get("text"), str) and p["text"].strip()), "")
    failed_count = sum(1 for p in results if p.get("outcome") == "failed")
    value: dict[str, Any] = {
        "goal": (users[0][:500] if users else ""), "attempts": attempts[:10], "outcome": outcome,
        "key_correction": (corrections[-1][:500] if corrections else ""),
        "failures": [{"error_signature": k, "count": v} for k, v in sorted(failures.items())],
        "reusable_learning": "", "evidence_refs": refs,
        "utterances": utterances, "final_report": final_report, "failed_count": failed_count,
        "missing_context": not closed or any(bool(e.get("redaction_hits", 0)) for e in rows),
    }
    def serialized_size() -> int:
        return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")))

    # Preserve goal/outcome/correction first; discard the least central detail
    # in the documented order, then cap evidence refs if the event count alone
    # still exceeds the hard serialized digest limit.
    if serialized_size() > MAX_DIGEST_CHARS:
        value["missing_context"] = True
        # Order of cutting: refs down to 2, attempts, failures, goal/key_correction,
        # final_report, utterances; refs below 2 only as the last resort.
        all_refs = value["evidence_refs"]
        floor = min(2, len(all_refs))
        while len(value["evidence_refs"]) > floor and serialized_size() > MAX_DIGEST_CHARS:
            value["evidence_refs"].pop(len(value["evidence_refs"]) // 2)
        while value["attempts"] and serialized_size() > MAX_DIGEST_CHARS:
            value["attempts"].pop()
        while value["failures"] and serialized_size() > MAX_DIGEST_CHARS:
            value["failures"].pop()
        # Refs that cannot fit even beside empty text fields are dropped (never at the text's expense).
        saved = {k: value[k] for k in ("goal", "key_correction", "final_report", "utterances")}
        value.update(goal="", key_correction="", final_report="", utterances=[])
        refs_fit = serialized_size() <= MAX_DIGEST_CHARS
        value.update(saved)
        if not refs_fit:
            value["evidence_refs"] = []
        # JSON escaping can expand control characters by up to six output
        # characters each. Apply the limit to serialized size, not Python len.
        for field in ("goal", "key_correction", "final_report"):
            original = value[field]
            lo, hi = 0, len(original)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                value[field] = original[:mid]
                if serialized_size() <= MAX_DIGEST_CHARS:
                    lo = mid
                else:
                    hi = mid - 1
            value[field] = original[:lo]
        while value["utterances"] and serialized_size() > MAX_DIGEST_CHARS:
            value["utterances"].pop(len(value["utterances"]) // 2)
        while value["evidence_refs"] and serialized_size() > MAX_DIGEST_CHARS:
            value["evidence_refs"].pop()
        if serialized_size() > MAX_DIGEST_CHARS:
            # Defensive fallback if a future fixed field grows unexpectedly.
            value.update(goal="", attempts=[], outcome="unknown", key_correction="",
                         failures=[], reusable_learning="", evidence_refs=[], missing_context=True,
                         utterances=[], final_report="", failed_count=0)
            value["evidence_refs"] = all_refs[:1]
            if serialized_size() > MAX_DIGEST_CHARS:
                value["evidence_refs"] = []
    return value


def _segments(events: list[dict[str, Any]], agent_kind: str):
    current: list[dict[str, Any]] = []
    if agent_kind == "codex":
        for event in events:
            if event["kind"] == "turn_start":
                current = [event]
            elif current:
                current.append(event)
                if event["kind"] == "turn_end":
                    yield current, True
                    current = []
    else:
        for event in events:
            if event["kind"] == "user_message":
                if current:
                    yield current, True
                current = [event]
            elif current:
                current.append(event)


def process_session_events(events: Iterable[dict[str, Any]], *, agent_kind: str,
                           session_project_id: str, resolve_project: Callable[[object], str | None],
                           novelty: bool = False, close_unfinished: bool = False) -> list[dict[str, Any]]:
    """Return closed segments with deterministic triage and project safety decisions."""
    rows = list(events)
    decisions = []
    segments = list(_segments(rows, agent_kind))
    if close_unfinished:
        # The spec permits timeout/herdr signals to close a trailing partial range.
        # Keep it unknown unless a terminal tool result says otherwise.
        trailing = []
        if agent_kind == "codex":
            if rows and rows[-1].get("kind") != "turn_end":
                trailing = next((seg for seg in reversed(_partial_codex(rows)) if seg), [])
        elif rows:
            trailing = next((seg for seg in reversed(_partial_claude(rows)) if seg), [])
        if trailing:
            segments.append((trailing, True))
    for segment, closed in segments:
        cwd = None
        crossing = False
        for event in segment:
            value = _payload(event).get("cwd")
            if isinstance(value, str):
                cwd = value
            if cwd is not None and resolve_project(cwd) != session_project_id:
                crossing = True
        result = evaluate_segment([{"kind": e["kind"], "payload": _payload(e)} for e in segment], novelty=novelty)
        reasons = list(result["reasons"])
        if crossing:
            reasons = ["skipped", "cross_project"]
        decisions.append({"events": segment, "closed": closed, "candidate": bool(result["candidate"] and not crossing),
                          "score": result["score"], "reasons": reasons,
                          "digest": build_digest(segment, closed=closed) if result["candidate"] and not crossing else None})
    return decisions


def _partial_codex(rows):
    current = []
    for row in rows:
        if row["kind"] == "turn_start":
            current = [row]
        elif current:
            current.append(row)
            if row["kind"] == "turn_end":
                current = []
    return [current]


def _partial_claude(rows):
    current = []
    for row in rows:
        if row["kind"] == "user_message":
            current = [row]
        elif current:
            current.append(row)
    return [current]


def digest_id(events: list[dict[str, Any]], policy_version: str = POLICY_VERSION) -> str:
    ranges = "|".join(str(e.get("event_id")) for e in events)
    return "digest:" + sha256_hex(f"{ranges}|{policy_version}")[:16]
