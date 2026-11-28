"""Reader for Pi's documented JSONL session format (no session discovery)."""
from __future__ import annotations

import json
import os
from pathlib import Path


def fingerprint(path: str) -> str:
    st = os.stat(path)
    return f"{st.st_dev}:{st.st_ino}"


def _message_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(block["text"] for block in content
                         if isinstance(block, dict) and block.get("type") == "text"
                         and isinstance(block.get("text"), str))
    return ""


def read(path: str, offset: int, previous_fingerprint: str | None, *, full: bool = False):
    """Return (session, entry-id, role, timestamp, text, byte-position) rows.

    Only newline-terminated records are consumed. A partial last line is retried
    later. Rows retain file order and entry IDs so downstream ingest deduplicates.
    """
    fp = fingerprint(path)
    start = 0 if full or fp != previous_fingerprint else offset
    data = Path(path).read_bytes()
    if start > len(data):
        start = 0
    first_end = data.find(b"\n")
    try:
        header = json.loads(data[:first_end]) if first_end >= 0 else None
    except (UnicodeDecodeError, json.JSONDecodeError):
        header = None
    if not isinstance(header, dict) or header.get("type") != "session" or not isinstance(header.get("id"), str) or not header["id"]:
        return [], start, fp
    segment = data[start:]
    complete = segment.rfind(b"\n") + 1
    if complete == 0:
        return [], start, fp
    rows = []
    seen_ids = set()
    pos = 0
    for raw in segment[:complete].splitlines(keepends=True):
        absolute = start + pos
        pos += len(raw)
        try:
            rec = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        if not isinstance(rec, dict) or rec.get("type") != "message":
            continue
        uid = rec.get("id")
        msg = rec.get("message")
        if not isinstance(uid, str) or not uid or uid in seen_ids or not isinstance(msg, dict) or msg.get("role") not in ("user", "assistant"):
            continue
        seen_ids.add(uid)
        text = _message_text(msg.get("content"))
        if text.strip():
            rows.append((header["id"], uid, msg["role"], rec.get("timestamp") or "1970-01-01T00:00:00.000Z", text, absolute))
    return rows, start + complete, fp
