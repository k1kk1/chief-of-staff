#!/usr/bin/env python3
"""固定合成コーパスで mask/template/triage と digest の事実保持を評価する。"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))

from cos_memory.adapters.claude_code import ClaudeCodeAdapter
from cos_memory.adapters.codex import CodexAdapter
from cos_memory.compress.mask import mask_tool_result
from cos_memory.compress.triage import evaluate_segment
from cos_memory.compress.digest import process_session_events
from cos_memory.compress.template import aggregate_tool_results
from cos_memory.normalize.events import Line


def _events(fixture: Path) -> list[dict]:
    adapter = ClaudeCodeAdapter() if fixture.name.startswith("claude_") else CodexAdapter()
    adapter.begin_batch()
    result: list[dict] = []
    offset = 0
    for raw in fixture.read_bytes().splitlines(keepends=True):
        end = offset + len(raw)
        try:
            record = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError):
            offset = end
            continue
        converted = adapter.convert(Line(offset, end, record, f"{fixture.name}#1:{offset}-{end}"))
        result.extend({"kind": event.kind, "payload": event.payload} for event in converted.events)
        offset = end
    adapter.end_batch()
    return result


def _mask(events: list[dict]) -> list[dict]:
    return [
        {**event, "payload": mask_tool_result(event["payload"])}
        if event["kind"] == "tool_result" else event
        for event in events
    ]


def _assert_fact(events: list[dict], assertion: dict) -> bool:
    kind = assertion["type"]
    calls = {e["payload"].get("call_id"): e["payload"] for e in events if e["kind"] == "tool_call"}
    results = [e["payload"] for e in events if e["kind"] == "tool_result"]
    if kind == "user_text_contains":
        return any(e["kind"] == "user_message" and assertion["needle"] in e["payload"].get("text", "")
                   for e in events)
    if kind == "tool_call_exists":
        return any(c.get("args_summary") == assertion["command"] for c in calls.values())
    if kind == "tool_result_exists":
        return any(r.get("outcome") == assertion["outcome"] for r in results)
    if kind == "tool_result_min_line_count":
        return any((r.get("line_count") if isinstance(r.get("line_count"), int)
                    else len(r.get("body", "").splitlines())) >= assertion["count"]
                   for r in results)
    if kind == "error_line_contains":
        needles = assertion["needles"]
        return any(all(n in line for n in needles)
                   for r in results for line in r.get("error_lines", r.get("body", "").splitlines()))
    if kind == "ordered_outcomes":
        outcomes = assertion["outcomes"]
        cursor = 0
        for result in results:
            if cursor < len(outcomes) and result.get("outcome") == outcomes[cursor]:
                cursor += 1
        return cursor == len(outcomes)
    if kind == "ordered_call_results":
        steps = assertion["steps"]
        cursor = 0
        for result in results:
            call = calls.get(result.get("call_id"), {})
            step = steps[cursor] if cursor < len(steps) else None
            if step and call.get("args_summary") == step["command"] and result.get("outcome") == step["outcome"]:
                cursor += 1
        return cursor == len(steps)
    if kind == "last_tool_result":
        return bool(results) and results[-1].get("outcome") == assertion["outcome"]
    raise ValueError(f"unsupported fact assertion: {kind}")


def _fact_result(assertions: dict[str, dict], events: list[dict]) -> dict:
    recovered = [name for name, assertion in assertions.items() if _assert_fact(events, assertion)]
    missing = [name for name in assertions if name not in recovered]
    return {"recovered": len(recovered), "total": len(assertions), "missing": missing}


def _assert_digest_fact(digests: list[dict], assertion: dict) -> bool | None:
    """Return None when the §8.5 digest contract cannot prove the source assertion."""
    kind = assertion["type"]
    attempts = [item for digest in digests for item in digest.get("attempts", [])
                if isinstance(item, str)]
    outcomes = [digest.get("outcome") for digest in digests]
    corrections = [digest.get("key_correction", "") for digest in digests]
    goals = [digest.get("goal", "") for digest in digests]
    failures = [failure.get("error_signature", "") for digest in digests
                for failure in digest.get("failures", []) if isinstance(failure, dict)]
    if kind == "user_text_contains":
        needle = assertion["needle"]
        return any(needle in text for text in corrections + goals if isinstance(text, str))
    if kind == "tool_call_exists":
        return any(assertion["command"] in attempt for attempt in attempts)
    if kind == "ordered_call_results":
        expected = [(step["command"], step["outcome"]) for step in assertion["steps"]]
        for digest in digests:
            actual = []
            for attempt in digest.get("attempts", []):
                if not isinstance(attempt, str):
                    continue
                match = re.fullmatch(r"(.*?) \[result=(success|failed|unknown)\]", attempt)
                if match:
                    actual.append((match.group(1), match.group(2)))
            if not actual:
                continue
            cursor = 0
            for command, outcome in actual:
                if cursor < len(expected) and command.endswith(expected[cursor][0]) and outcome == expected[cursor][1]:
                    cursor += 1
            if cursor == len(expected):
                return True
        return False if any(re.search(r" \[result=(?:success|failed|unknown)\]$", item)
                            for item in attempts) else None
    if kind == "tool_result_exists":
        return assertion["outcome"] in outcomes
    if kind == "last_tool_result":
        return bool(outcomes) and outcomes[-1] == assertion["outcome"]
    if kind == "error_line_contains":
        needles = assertion["needles"]
        return any(all(needle in line for needle in needles) for line in failures)
    # Digest has no repetition count or ordered standalone result sequence.
    if kind in ("tool_result_min_line_count", "ordered_outcomes"):
        return None
    raise ValueError(f"unsupported digest fact assertion: {kind}")


def _digest_fact_result(assertions: dict[str, dict], digests: list[dict]) -> dict:
    checks = {name: _assert_digest_fact(digests, assertion)
              for name, assertion in assertions.items()}
    recovered = [name for name, value in checks.items() if value is True]
    missing = [name for name, value in checks.items() if value is False]
    unobservable = [name for name, value in checks.items() if value is None]
    return {"recovered": len(recovered), "total": len(assertions), "missing": missing,
            "unobservable_under_digest_contract": unobservable}


def _has_open_claude_segment(events: list[dict]) -> bool:
    """Claude closes at the next user message; turn_end alone is not a closure."""
    last_user = max((i for i, event in enumerate(events) if event["kind"] == "user_message"), default=-1)
    return last_user >= 0 and not any(event["kind"] == "user_message" for event in events[last_user + 1:])


def _open_claude_candidate(events: list[dict]) -> bool:
    if not _has_open_claude_segment(events):
        return False
    start = max(i for i, event in enumerate(events) if event["kind"] == "user_message")
    return bool(evaluate_segment(events[start:])["candidate"])


def _template_result(events: list[dict], masked: list[dict], expected_signatures: list[str]) -> dict:
    # §8.3 templates raw tool-result lines; masking output is evaluated independently.
    # Carry only the mask-derived error signature onto the original payload.
    payloads = [
        {**source["payload"], **({"error_signature": view["payload"]["error_signature"]}
                                if "error_signature" in view["payload"] else {})}
        for source, view in zip(events, masked)
        if source["kind"] == "tool_result"
    ]
    templates = aggregate_tool_results(payloads)
    without_signature = aggregate_tool_results([
        {key: value for key, value in payload.items() if key != "error_signature"}
        for payload in payloads
    ])
    signature_templates: dict[str, list[str]] = {signature: [] for signature in expected_signatures}
    merged: list[dict] = []
    unprotected_merged: list[dict] = []
    for row in templates:
        variants = row["protected_variants"]
        matched = [signature for signature in expected_signatures
                   if any(v.startswith("error_signature:") and signature in v for v in variants)]
        for signature in matched:
            signature_templates[signature].append(row["template_id"])
        if len(matched) > 1:
            merged.append({"template_id": row["template_id"], "error_signatures": matched})
    source_signature_counts = {
        signature: sum(1 for payload in payloads
                       if re.search(rf"\b{re.escape(signature)}\b", payload.get("body", "")))
        for signature in expected_signatures
    }
    if (expected_signatures and all(source_signature_counts.values()) and len(without_signature) == 1
            and without_signature[0]["occurrences"] >= sum(source_signature_counts.values())):
        unprotected_merged.append({
            "template_id": without_signature[0]["template_id"],
            "error_signatures": expected_signatures,
            "occurrences": without_signature[0]["occurrences"],
        })
    missing = [signature for signature, ids in signature_templates.items() if not ids]
    return {
        "status": "executed",
        "aggregation_input": "original tool_result body per detailed design §8.3; mask-derived error_signature",
        "template_count": len(templates),
        "occurrences": sum(row["occurrences"] for row in templates),
        "expected_error_signatures": signature_templates,
        "unobserved_error_signatures": missing,
        "merged_expected_error_signatures": merged,
        "without_error_signature_control": {
            "status": "diagnostic_control",
            "merged_expected_error_signatures": unprotected_merged,
        },
    }


def evaluate() -> dict:
    corpus = json.loads((ROOT / "tests/memory/fixture_tools/eval_corpus.json").read_text(encoding="utf-8"))
    rows = []
    false_skip: list[str] = []
    false_candidate: list[str] = []
    false_aggregation: list[dict] = []
    c_recovered = 0
    c_total = 0
    c_unobservable: list[dict] = []
    c_unmeasured: list[dict] = []
    candidate_case_count = sum(case["expected"].get("triage_candidate") is True
                               for case in corpus["cases"])
    non_candidate_case_denominator = 0
    candidate_case_denominator = 0
    skipped_without_digest: list[str] = []
    for case in corpus["cases"]:
        events = _events(ROOT / case["fixture"])
        masked = _mask(events)
        expected = case["expected"].get("triage_candidate")
        agent_kind = "claude" if case["fixture"].startswith("tests/memory/fixtures/claude_") else "codex"
        decisions = process_session_events(
            masked, agent_kind=agent_kind, session_project_id="fixture",
            resolve_project=lambda cwd: "fixture" if cwd == "/home/user/dir1" else None,
            novelty=False,
        )
        closed_candidate = any(decision["candidate"] for decision in decisions)
        digests = [decision["digest"] for decision in decisions
                   if decision["candidate"] and isinstance(decision.get("digest"), dict)]
        open_claude = agent_kind == "claude" and _has_open_claude_segment(masked)
        open_candidate = agent_kind == "claude" and _open_claude_candidate(masked)
        actual_candidate = closed_candidate or open_candidate
        if expected is True and not open_candidate:
            candidate_case_denominator += 1
            if not actual_candidate:
                false_skip.append(case["id"])
        if expected is False and actual_candidate:
            false_candidate.append(case["id"])
        if expected is False:
            non_candidate_case_denominator += 1
        assertions = case.get("fact_assertions", {})
        expected_signatures = case.get("expected", {}).get("error_signatures", [])
        templates = _template_result(events, masked, expected_signatures)
        if templates["merged_expected_error_signatures"]:
            false_aggregation.append({"case_id": case["id"],
                                      "merged": templates["merged_expected_error_signatures"]})
        closure_assumed = False
        if expected is True and open_candidate:   # AIDD-047: closed segments may be candidates too; still measure the assumed-closed tail
            # §8.4: a 30-minute idle or a herdr done/idle signal closes an unfinished range.
            closed_decisions = process_session_events(
                masked, agent_kind=agent_kind, session_project_id="fixture",
                resolve_project=lambda cwd: "fixture" if cwd == "/home/user/dir1" else None,
                novelty=False, close_unfinished=True,
            )
            closed_digests = [decision["digest"] for decision in closed_decisions
                              if decision["candidate"] and isinstance(decision.get("digest"), dict)]
            closure_assumed = len(closed_digests) > len(digests)
            digests = closed_digests or digests
        if expected is True and not digests:
            if open_candidate:
                c_unmeasured.append({"case_id": case["id"], "reason": "candidate segment lacks a closure boundary"})
                digest_view = {"status": "unmeasured", "recovered": 0,
                               "total": len(assertions), "missing": list(assertions)}
            else:
                digest_view = {"status": "candidate_missing_digest", "recovered": 0,
                               "total": len(assertions), "missing": list(assertions)}
        elif expected is False:
            skipped_without_digest.append(case["id"])
            digest_view = {"status": "not_candidate", "recovered": 0,
                           "total": 0, "missing": [],
                           "note": "candidate digest is not expected for this labeled skip"}
        else:
            digest_view = {"status": "measured", **_digest_fact_result(assertions, digests)}
            if closure_assumed:
                digest_view["closure_assumption"] = "idle/30分無更新の合図で閉じた想定 (close_unfinished=True)"
                digest_view["missing_context"] = any(d.get("missing_context") for d in digests)
                digest_view["note"] = (
                    f"missing_context is {str(digest_view['missing_context']).lower()} "
                    "under close_unfinished; the closing signal is assumed, not observed"
                )
            c_recovered += digest_view["recovered"]
            c_total += digest_view["total"]
            if digest_view["unobservable_under_digest_contract"]:
                c_unobservable.append({"case_id": case["id"],
                                       "facts": digest_view["unobservable_under_digest_contract"]})
        generated_view = {
            "status": "generated_views_measured",
            "persistence": {"status": "unmeasured",
                            "reason": "evaluation generates views in memory; it does not write and reload them from the database"},
            "mask_event_facts": _fact_result(assertions, masked),
            "template_view": {"status": templates["status"],
                              "template_count": templates["template_count"],
                              "occurrences": templates["occurrences"],
                              "expected_error_signatures": templates["expected_error_signatures"]},
        }
        c_facts = {"candidate_digest": digest_view, "generated_mask_template_views": generated_view}
        rows.append({
            "id": case["id"],
            "important_fact_reproduction": {
                "A_uncompressed": _fact_result(assertions, events),
                "B_mask_only": _fact_result(assertions, masked),
                "C_mask_template_triage": c_facts,
            },
            "template_integration": templates,
            "triage": {"expected_candidate": expected,
                       "actual_candidate": actual_candidate,
                       "closed_candidate": closed_candidate,
                       "open_trailing_candidate": open_candidate,
                       "closed_segments": len(decisions), "open_trailing_segment": open_claude,
                       "reasons": [reason for decision in decisions for reason in decision["reasons"]]},
        })
    return {
        "corpus_kind": corpus["provenance"]["kind"],
        "real_logs_used": corpus["provenance"]["real_logs_used"],
        "case_count": len(rows),
        "important_fact_reproduction": {"A_uncompressed": "measured", "B_mask_only": "measured",
                                        "C_mask_template_triage": {
                                            "status": "partially_measured", "recovered": c_recovered,
                                            "total": c_total, "candidate_cases_expected": candidate_case_count,
                                            "candidate_case_denominator": candidate_case_denominator,
                                            "candidate_cases_unmeasured": c_unmeasured,
                                            "facts_unobservable_under_digest_contract": c_unobservable,
                                            "cases_skipped_without_digest": skipped_without_digest,
                                        }},
        "false_skip": {"count": len(false_skip), "case_ids": false_skip,
                       "candidate_case_denominator": candidate_case_denominator,
                       "candidate_cases_expected": candidate_case_count,
                       "unmeasured_candidate_cases": [item["case_id"] for item in c_unmeasured],
                       "novelty_input": False,
                       "novelty_note": "no novelty index is available; no case is assumed novel"},
        "false_candidate": {"count": len(false_candidate), "case_ids": false_candidate,
                            "non_candidate_case_denominator": non_candidate_case_denominator},
        "false_aggregation": {"status": "measured", "count": len(false_aggregation),
                              "case_ids": [entry["case_id"] for entry in false_aggregation],
                              "details": false_aggregation,
                              "oracle_scope": "cases with expected.error_signatures only"},
        "template_integration": {"status": "executed", "api": "aggregate_tool_results",
                                 "case_count": len(rows)},
        "novelty": {"status": "unavailable", "assumed_novel": False},
        "reacquisition": {"status": "not_applicable", "reason": "no source fetch is performed by these fixtures"},
        "token_volume": {"status": "unmeasured", "reason": "no LLM/provider calls in deterministic evaluation"},
        "acceptance_thresholds": corpus.get("acceptance_thresholds"),
        "cases": rows,
    }


if __name__ == "__main__":
    print(json.dumps(evaluate(), ensure_ascii=False, indent=2))
