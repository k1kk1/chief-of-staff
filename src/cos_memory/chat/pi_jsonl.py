"""Minimal reader for Pi's documented JSONL session format."""
from __future__ import annotations

import json
from pathlib import Path


class PiSessionFormatError(ValueError):
    """Invalid session header or tree, or ambiguous active leaf."""


def _message_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(block["text"] for block in content
                         if isinstance(block, dict) and block.get("type") == "text"
                         and isinstance(block.get("text"), str))
    return ""


def read(path: Path) -> list[tuple[str, str, str, str, str, int]]:
    """(session, entry-id, role, timestamp, text, byte-position) rows of the session's only branch."""
    data = Path(path).read_bytes()
    complete_end = data.rfind(b"\n") + 1
    if complete_end == 0:
        return []
    first_end = data.find(b"\n")
    try:
        header = json.loads(data[:first_end]) if first_end >= 0 else None
    except (UnicodeDecodeError, json.JSONDecodeError):
        header = None
    if not isinstance(header, dict) or header.get("type") != "session" or not isinstance(header.get("id"), str) or not header["id"]:
        raise PiSessionFormatError("invalid or missing Pi session header")

    entries = {}
    positions = {}
    pos = first_end + 1
    for raw in data[pos:complete_end].splitlines(keepends=True):
        absolute = pos
        pos += len(raw)
        try:
            rec = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        if not isinstance(rec, dict) or rec.get("type") == "session":
            continue
        uid, parent = rec.get("id"), rec.get("parentId")
        if not isinstance(uid, str) or not uid or (parent is not None and not isinstance(parent, str)):
            continue
        if uid in entries:
            continue
        entries[uid] = (rec, parent)
        positions[uid] = absolute

    children = {uid: [] for uid in entries}
    for uid, (_, parent) in entries.items():
        if parent is not None:
            if parent not in entries:
                raise PiSessionFormatError(f"entry {uid} has missing parent {parent}")
            children[parent].append(uid)
    leaves = [uid for uid, descendants in children.items() if not descendants]
    if not leaves:
        if entries:
            raise PiSessionFormatError("session tree has no leaf")
        return []
    if len(leaves) != 1:
        raise PiSessionFormatError("Pi session has multiple branch leaves")

    reverse_path = []
    seen = set()
    cursor = leaves[0]
    while cursor is not None:
        if cursor in seen:
            raise PiSessionFormatError("cycle in session entry parentId graph")
        seen.add(cursor)
        reverse_path.append(cursor)
        cursor = entries[cursor][1]
    rows = []
    for uid in reversed(reverse_path):
        rec, _ = entries[uid]
        if rec.get("type") != "message":
            continue
        msg = rec.get("message")
        if not isinstance(msg, dict) or msg.get("role") not in ("user", "assistant"):
            continue
        rows.append((header["id"], uid, msg["role"], rec.get("timestamp") or "1970-01-01T00:00:00.000Z",
                     _message_text(msg.get("content")), positions[uid]))
    return rows
