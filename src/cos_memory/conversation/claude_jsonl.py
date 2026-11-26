"""Explicit Claude Code JSONL source reader for conversation-tree ingestion."""
from __future__ import annotations

import json
import os
from pathlib import Path

from ..adapters.claude_code import ClaudeCodeAdapter
from ..normalize.events import Line


def fingerprint(path: str) -> str:
    st = os.stat(path)
    return f"{st.st_dev}:{st.st_ino}"


def read(path: str, offset: int, previous_fingerprint: str | None, *, full: bool = False):
    """Return complete records only; offsets never advance past a partial last line."""
    fp = fingerprint(path)
    start = 0 if full or fp != previous_fingerprint else offset
    data = Path(path).read_bytes()
    if start > len(data):
        start = 0
    segment = data[start:]
    complete = segment.rfind(b"\n") + 1
    if complete == 0:
        return [], start, fp
    adapter = ClaudeCodeAdapter()
    rows = []
    pos = 0
    for raw in segment[:complete].splitlines(keepends=True):
        end = pos + len(raw)
        try:
            rec = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError):
            pos = end
            continue
        session = rec.get("sessionId") if isinstance(rec, dict) else None
        uid = rec.get("uuid") if isinstance(rec, dict) else None
        if isinstance(rec, dict) and rec.get("isSidechain") is True:
            pos = end
            continue
        if not isinstance(session, str) or not session or not isinstance(uid, str) or not uid:
            pos = end
            continue
        out = adapter.convert(Line(start + pos, start + end, rec, f"claude:{start + pos}-{start + end}"))
        messages: dict[str, list[str]] = {"user": [], "assistant": []}
        occurred_at = None
        for event in out.events:
            if event.kind not in ("user_message", "assistant_message"):
                continue
            text = event.payload.get("text")
            if isinstance(text, str) and text.strip():
                role = "user" if event.kind == "user_message" else "assistant"
                messages[role].append(text)
                occurred_at = occurred_at or event.occurred_at
        for role, texts in messages.items():
            if texts:
                rows.append((session, uid, role, occurred_at or "1970-01-01T00:00:00.000Z",
                             "\n".join(texts), start + pos))
        pos = end
    return rows, start + complete, fp
