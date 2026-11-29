"""Reader for Pi's documented JSONL session format; branch selection is explicit when ambiguous."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path


class PiSessionFormatError(ValueError):
    """Invalid session tree, changed imported branch, or ambiguous active leaf."""


def _message_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(block["text"] for block in content
                         if isinstance(block, dict) and block.get("type") == "text"
                         and isinstance(block.get("text"), str))
    return ""


def _fingerprint(data: bytes, st, complete_end: int, leaf: str | None) -> str:
    base = f"{st.st_dev}:{st.st_ino}"
    digest = hashlib.sha256(data[:complete_end]).hexdigest()
    return base + "|" + digest + "|" + json.dumps(leaf, separators=(",", ":"))


def _previous_state(value: str | None):
    if not value:
        return None, None, None
    try:
        base, digest, leaf_json = value.split("|", 2)
        leaf = json.loads(leaf_json)
        if not isinstance(leaf, (str, type(None))):
            return None, None, None
        return base, digest, leaf
    except (ValueError, json.JSONDecodeError):
        return None, None, None


def registered_branch_leaf(path: str, ancestor_id: str) -> str | None:
    """Return the unique current leaf following a registered branch point."""
    parent_by_id = {}
    for raw in Path(path).read_bytes().splitlines()[1:]:
        try:
            record = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        if isinstance(record, dict) and isinstance(record.get("id"), str):
            parent_by_id.setdefault(record["id"], record.get("parentId"))
    parents = {parent for parent in parent_by_id.values() if parent is not None}
    leaves = [uid for uid in parent_by_id if uid not in parents]
    matching = []
    for leaf_id in leaves:
        cursor = leaf_id
        seen = set()
        while cursor is not None and cursor not in seen:
            if cursor == ancestor_id:
                matching.append(leaf_id)
                break
            seen.add(cursor)
            cursor = parent_by_id.get(cursor)
    return matching[0] if len(matching) == 1 else None


def read(path: str, offset: int, previous_fingerprint: str | None, *, full: bool = False, leaf_id: str | None = None, strict_header: bool = False, include_empty: bool = False):
    """Return (session, entry-id, role, timestamp, text, byte-position) rows.

    Validates the committed byte prefix with a SHA-256 digest, so same-inode
    rewrites rewind to byte zero without parsing all entries on ordinary appends.
    Pi's file format has no persisted active-leaf marker: a unique leaf is safe to
    infer; a fork requires the caller to specify a leaf entry ID.
    """
    data = Path(path).read_bytes()
    st = os.stat(path)
    start = 0 if full else max(0, offset)
    if start > len(data):
        start = 0
    prior_base, prior_digest, prior_leaf = _previous_state(previous_fingerprint)
    base = f"{st.st_dev}:{st.st_ino}"
    if full or prior_base != base or hashlib.sha256(data[:start]).hexdigest() != prior_digest:
        start = 0

    complete_end = data.rfind(b"\n") + 1
    if complete_end == 0:
        return [], start, _fingerprint(data, st, 0, None)
    first_end = data.find(b"\n")
    try:
        header = json.loads(data[:first_end]) if first_end >= 0 else None
    except (UnicodeDecodeError, json.JSONDecodeError):
        header = None
    if not isinstance(header, dict) or header.get("type") != "session" or not isinstance(header.get("id"), str) or not header["id"]:
        if strict_header:
            raise PiSessionFormatError("invalid or missing Pi session header")
        return [], start, _fingerprint(data, st, complete_end, None)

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
        return [], complete_end, _fingerprint(data, st, complete_end, None)
    if leaf_id is None:
        if len(leaves) != 1:
            raise PiSessionFormatError("Pi session has multiple branch leaves; specify --pi-leaf ENTRY_ID")
        selected_leaf = leaves[0]
    else:
        if leaf_id not in leaves:
            raise PiSessionFormatError("--pi-leaf must identify a current leaf entry")
        selected_leaf = leaf_id

    reverse_path = []
    seen = set()
    cursor = selected_leaf
    while cursor is not None:
        if cursor in seen:
            raise PiSessionFormatError("cycle in session entry parentId graph")
        seen.add(cursor)
        reverse_path.append(cursor)
        cursor = entries[cursor][1]
    selected_path = list(reversed(reverse_path))
    if prior_leaf is not None and prior_leaf not in selected_path:
        raise PiSessionFormatError("selected Pi branch differs from already imported history; import a new source/session")
    chosen_leaf = selected_leaf
    fp = _fingerprint(data, st, complete_end, chosen_leaf)
    rows = []
    # Prefix rewrites restart at byte zero; unchanged appends only inspect new path entries.
    for uid in selected_path:
        if positions[uid] < start:
            continue
        rec, _ = entries[uid]
        if rec.get("type") != "message":
            continue
        msg = rec.get("message")
        if not isinstance(msg, dict) or msg.get("role") not in ("user", "assistant"):
            continue
        text = _message_text(msg.get("content"))
        if text.strip() or include_empty:
            rows.append((header["id"], uid, msg["role"], rec.get("timestamp") or "1970-01-01T00:00:00.000Z", text, positions[uid]))
    return rows, complete_end, fp
