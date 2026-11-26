"""決定論的な区切り評価（詳細設計 §8.4）。"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any, Iterable

_CORRECTION = re.compile(r"違う|そうではなく|間違|\bno,|\bactually\b|\binstead\b", re.IGNORECASE)
_FATAL = re.compile(r"fatal|panic|traceback", re.IGNORECASE)


def _meaningful_utterance(text: Any) -> bool:
    if not isinstance(text, str):
        return False
    compact = "".join(text.split())
    return len(compact) >= 12


def evaluate_segment(
    events: Iterable[dict[str, Any]], *, other_session_signatures: Counter[str] | None = None,
    novelty: bool = False,
) -> dict[str, Any]:
    """イベント辞書の区切りを評価し候補判定・理由を返す。

    各 event は `kind` と `payload` を持つ。recurrence の頻度は対象区切り外のみ数える。
    """
    rows = list(events)
    payloads = [e.get("payload", {}) if isinstance(e, dict) else {} for e in rows]
    kinds = [e.get("kind") for e in rows if isinstance(e, dict)]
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
    def command_for(result: dict[str, Any]) -> tuple[str, str] | None:
        call = calls.get(result.get("call_id"), {})
        name, args = call.get("name"), call.get("args_summary")
        return (name, args) if isinstance(name, str) and isinstance(args, str) else None

    unresolved_failures: set[tuple[str, str]] = set()
    resolved = False
    for kind, payload in zip(kinds, payloads):
        if kind != "tool_result":
            continue
        command = command_for(payload)
        if command is None:
            continue
        if payload.get("outcome") == "failed":
            unresolved_failures.add(command)
        elif payload.get("outcome") == "success" and command in unresolved_failures:
            resolved = True
            break
    if resolved:
        reasons.append("error_resolved")
        score += 3
        protected = True

    signatures = [p.get("error_signature") for p in results if isinstance(p.get("error_signature"), str)]
    distinct_signatures = set(signatures)
    if len(distinct_signatures) >= 2:
        reasons.append("distinct_error_signatures")
        # Provisional corpus-tuned signal: two different failures are enough
        # to retain the segment even when novelty search is unavailable.
        score += 3

    error_lines = []
    for result in results:
        lines = result.get("error_lines")
        if isinstance(lines, list):
            error_lines.extend(line for line in lines if isinstance(line, str))
        body = result.get("body")
        if isinstance(body, str):
            error_lines.extend(body.splitlines())
    fatal = any(_FATAL.search(line) for line in error_lines)
    if fatal:
        reasons.append("fatal_error")
        score += 2
        protected = True
    if failed and results and results[-1].get("outcome") == "success":
        reasons.append("final_success")
        score += 2

    counts = other_session_signatures or Counter()
    if any(counts[sig] >= 2 for sig in signatures):
        reasons.append("recurrence")
        score += 2

    if novelty:
        reasons.append("novelty")
        score += 1

    editor_tools = {"edit", "write", "multiedit", "apply_patch"}
    if sum(1 for p in payloads if isinstance(p.get("name"), str)
           and p["name"].casefold() in editor_tools) >= 5:
        reasons.append("impact")
        score += 1

    has_tool = any(k in ("tool_call", "tool_result") for k in kinds)
    # Protected single-event signals (notably a user correction) are candidates on their own.
    candidate = score >= 3 or protected
    if not candidate:
        reasons.insert(0, "skipped")
        if not has_tool and not reasons[1:]:
            reasons.append("chitchat")
    return {"candidate": candidate, "score": score, "reasons": reasons}
