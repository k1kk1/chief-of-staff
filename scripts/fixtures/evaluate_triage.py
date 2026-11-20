#!/usr/bin/env python3
"""合成コーパスで実装済みの mask/Triage の事実保持を評価する。

テンプレート化と digest 生成は未実装のため、C 条件全体の値を捏造せず未測定とする。
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from ai_companion.adapters.claude_code import ClaudeCodeAdapter
from ai_companion.adapters.codex import CodexAdapter
from ai_companion.compress.mask import mask_tool_result
from ai_companion.compress.template import aggregate_tool_results
from ai_companion.compress.triage import evaluate_segment
from ai_companion.normalize.events import Line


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
    corpus = json.loads((ROOT / "scripts/fixtures/eval_corpus.json").read_text(encoding="utf-8"))
    rows = []
    false_skip: list[str] = []
    false_candidate: list[str] = []
    false_aggregation: list[dict] = []
    for case in corpus["cases"]:
        events = _events(ROOT / case["fixture"])
        masked = _mask(events)
        expected = case["expected"].get("triage_candidate")
        triage = evaluate_segment(masked, novelty=True)
        if expected is True and not triage["candidate"]:
            false_skip.append(case["id"])
        if expected is False and triage["candidate"]:
            false_candidate.append(case["id"])
        assertions = case.get("fact_assertions", {})
        expected_signatures = case.get("expected", {}).get("error_signatures", [])
        templates = _template_result(events, masked, expected_signatures)
        if templates["merged_expected_error_signatures"]:
            false_aggregation.append({"case_id": case["id"],
                                      "merged": templates["merged_expected_error_signatures"]})
        rows.append({
            "id": case["id"],
            "important_fact_reproduction": {
                "A_uncompressed": _fact_result(assertions, events),
                "B_mask_only": _fact_result(assertions, masked),
                "C_mask_template_triage": {"status": "unmeasured", "reason": "digest assembly is not implemented"},
            },
            "template_integration": templates,
            "triage": {"expected_candidate": expected, "actual_candidate": triage["candidate"],
                       "reasons": triage["reasons"]},
        })
    return {
        "corpus_kind": corpus["provenance"]["kind"],
        "real_logs_used": corpus["provenance"]["real_logs_used"],
        "case_count": len(rows),
        "important_fact_reproduction": {"A_uncompressed": "measured", "B_mask_only": "measured",
                                        "C_mask_template_triage": "unmeasured"},
        "false_skip": {"count": len(false_skip), "case_ids": false_skip},
        "false_candidate": {"count": len(false_candidate), "case_ids": false_candidate},
        "false_aggregation": {"status": "measured", "count": len(false_aggregation),
                              "case_ids": [entry["case_id"] for entry in false_aggregation],
                              "details": false_aggregation,
                              "oracle_scope": "cases with expected.error_signatures only"},
        "template_integration": {"status": "executed", "api": "aggregate_tool_results",
                                 "case_count": len(rows)},
        "reacquisition": {"status": "not_applicable", "reason": "no source fetch is performed by these fixtures"},
        "token_volume": {"status": "unmeasured", "reason": "no LLM/provider calls in deterministic evaluation"},
        "acceptance_thresholds": corpus.get("acceptance_thresholds"),
        "cases": rows,
    }


if __name__ == "__main__":
    print(json.dumps(evaluate(), ensure_ascii=False, indent=2))
