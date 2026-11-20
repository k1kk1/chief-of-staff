#!/usr/bin/env python3
"""合成コーパスで実装済みの mask/Triage の事実保持を評価する。

テンプレート化と digest 生成は未実装のため、C 条件全体の値を捏造せず未測定とする。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from ai_companion.adapters.claude_code import ClaudeCodeAdapter
from ai_companion.adapters.codex import CodexAdapter
from ai_companion.compress.mask import mask_tool_result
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


def _view(events: list[dict]) -> str:
    """決定論的イベント出力を事実照合用テキストへ投影する。"""
    parts: list[str] = []
    for event in events:
        payload = event["payload"]
        for key in ("text", "name", "args_summary", "body", "outcome", "masked_output"):
            value = payload.get(key)
            if isinstance(value, str):
                parts.append(value)
        for key in ("error_lines", "head", "tail"):
            value = payload.get(key)
            if isinstance(value, list):
                parts.extend(item for item in value if isinstance(item, str))
        if isinstance(payload.get("line_count"), int):
            parts.append(str(payload["line_count"]))
    return "\n".join(parts)


def _mask(events: list[dict]) -> list[dict]:
    return [
        {**event, "payload": mask_tool_result(event["payload"])}
        if event["kind"] == "tool_result" else event
        for event in events
    ]


def _fact_result(probes: dict[str, list[str]], view: str) -> dict:
    recovered = [name for name, needles in probes.items() if all(n in view for n in needles)]
    missing = [name for name in probes if name not in recovered]
    return {"recovered": len(recovered), "total": len(probes), "missing": missing}


def evaluate() -> dict:
    corpus = json.loads((ROOT / "scripts/fixtures/eval_corpus.json").read_text(encoding="utf-8"))
    rows = []
    false_skip: list[str] = []
    false_candidate: list[str] = []
    for case in corpus["cases"]:
        events = _events(ROOT / case["fixture"])
        masked = _mask(events)
        expected = case["expected"].get("triage_candidate")
        triage = evaluate_segment(masked, novelty=True)
        if expected is True and not triage["candidate"]:
            false_skip.append(case["id"])
        if expected is False and triage["candidate"]:
            false_candidate.append(case["id"])
        probes = case.get("fact_probes", {})
        a_view, b_view = _view(events), _view(masked)
        rows.append({
            "id": case["id"],
            "important_fact_reproduction": {
                "A_uncompressed": _fact_result(probes, a_view),
                "B_mask_only": _fact_result(probes, b_view),
                "C_mask_template_triage": {"status": "unmeasured", "reason": "template/digest output not implemented"},
            },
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
        "false_aggregation": {"status": "unmeasured", "reason": "template aggregation is not implemented"},
        "template_integration": {"status": "unmeasured", "reason": "no template/digest production module"},
        "reacquisition": {"status": "not_applicable", "reason": "no source fetch is performed by these fixtures"},
        "token_volume": {"status": "unmeasured", "reason": "no LLM/provider calls in deterministic evaluation"},
        "acceptance_thresholds": corpus.get("acceptance_thresholds"),
        "cases": rows,
    }


if __name__ == "__main__":
    print(json.dumps(evaluate(), ensure_ascii=False, indent=2))
