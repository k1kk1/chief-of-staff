"""tool_result の観測マスキング（詳細設計 §8.2）。"""

from __future__ import annotations

import re
from typing import Any

_ERROR = re.compile(r"error|exception|traceback|fatal|panic|failed|エラー", re.IGNORECASE)
_NUMBER = re.compile(r"\b\d+\b")
_HEX = re.compile(r"\b(?:0x)?[0-9a-f]{8,}\b", re.IGNORECASE)
_PATH = re.compile(r"(?:[A-Za-z]:)?(?:/[\w.\-]+){2,}")
_PERSISTED_PREVIEW = re.compile(r"<persisted-output>\s*(.*?)\s*</persisted-output>", re.DOTALL | re.IGNORECASE)


def persisted_preview(body: str) -> str:
    """persisted-output 形式なら本文中の preview だけを返す。側ファイルは参照しない。"""
    match = _PERSISTED_PREVIEW.search(body)
    if not match:
        return body
    return match.group(1)


def _error_signature(line: str) -> str:
    line = _PATH.sub("<*>", line)
    line = _HEX.sub("<*>", line)
    return _NUMBER.sub("<*>", line)


def mask_tool_result(
    payload: dict[str, Any], *, max_lines: int = 40, max_bytes: int = 4096,
) -> dict[str, Any]:
    """tool_result payload をコピーし、必要な場合だけ body を要約ビューへ置き換える。

    `unknown` は原文（persisted-output の場合 preview）を保持する。返却値に元辞書は変更しない。
    """
    result = dict(payload)
    original = payload.get("body")
    if not isinstance(original, str):
        return result
    body = persisted_preview(original)
    lines = body.split("\n") if body else []
    if lines and lines[-1] == "":  # 末尾 LF は直前行の終端で、追加の空行ではない
        lines.pop()
    byte_count = len(body.encode("utf-8"))
    result["line_count"] = len(lines)
    result["byte_count"] = byte_count
    errors = [line for line in lines if _ERROR.search(line)][:20]
    if errors:
        # Triage uses this even when the body is below the masking limits.
        result["error_lines"] = errors
        result["error_signature"] = _error_signature(errors[0])
    if "<persisted-output>" in original.lower():
        # Do not preserve the wrapper/path as if it were part of the preview.
        result["body"] = body
    if payload.get("outcome") == "unknown":
        return result
    if len(lines) <= max_lines and byte_count <= max_bytes:
        return result

    outcome = payload.get("outcome")
    if outcome == "failed" and not errors:
        result["body"] = "\n".join(lines[:max_lines])
        return result

    result.update({
        "error_lines": errors,
        "head": lines[:3],
        "tail": lines[-3:],
        "error_signature": result.get("error_signature"),
        "masked_output": f"[tool output masked: {len(lines)} lines]",
        "body": f"[tool output masked: {len(lines)} lines]",
    })
    return result
