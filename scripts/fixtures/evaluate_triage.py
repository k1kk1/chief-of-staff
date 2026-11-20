#!/usr/bin/env python3
"""AIDD-012 固定コーパスの deterministic mask/Triage 候補ラベル評価。"""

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


def evaluate() -> dict:
    corpus = json.loads((ROOT / "scripts/fixtures/eval_corpus.json").read_text(encoding="utf-8"))
    cases = []
    false_skip: list[str] = []
    false_candidate: list[str] = []
    for case in corpus["cases"]:
        fixture = ROOT / case["fixture"]
        events = _events(fixture)
        masked = [
            {**event, "payload": mask_tool_result(event["payload"])} if event["kind"] == "tool_result" else event
            for event in events
        ]
        # コーパス評価は空の知識ストアから始めるため novelty を true とする。
        actual = evaluate_segment(masked, novelty=True)["candidate"]
        expected = case["expected"].get("triage_candidate")
        if expected is True and not actual:
            false_skip.append(case["id"])
        if expected is False and actual:
            false_candidate.append(case["id"])
        cases.append({"id": case["id"], "expected_candidate": expected, "actual_candidate": actual})
    return {
        "case_count": len(cases), "false_skip": false_skip, "false_candidate": false_candidate,
        "novelty_assumption": "true (evaluation starts with no stored knowledge)",
        "acceptance_thresholds": corpus.get("acceptance_thresholds"), "cases": cases,
    }


if __name__ == "__main__":
    print(json.dumps(evaluate(), ensure_ascii=False, indent=2))
