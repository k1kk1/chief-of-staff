"""Read-only Hermes SQLite DB reader (reads schema columns only; never depends on Hermes runtime)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
from urllib.parse import quote

from ..util import to_utc_iso

COMPACTION_PREFIXES = ("[CONTEXT COMPACTION", "[PRIOR CONTEXT", "[STILL IN PROGRESS", "[Your active tas")
REQUIRED_COLUMNS = ("id", "session_id", "role", "content", "timestamp", "message_uid")
CHUNK = 400


class SourceUnavailable(Exception):
    """Input DB could not be opened or is locked."""


class SourceFormatError(Exception):
    """Input DB lacks required columns."""


@dataclass(frozen=True)
class Message:
    session_id: str
    uid: str
    rows: tuple[sqlite3.Row, ...]


def open_readonly(path: Path | str) -> sqlite3.Connection:
    try:
        conn = sqlite3.connect(f"file:{quote(str(path))}?mode=ro", uri=True, timeout=1.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
        conn.execute("SELECT 1 FROM sqlite_master LIMIT 1")
    except sqlite3.Error as exc:
        raise SourceUnavailable(type(exc).__name__) from None
    return conn


def iso_from_timestamp(value: object) -> str:
    if isinstance(value, str):
        iso = to_utc_iso(value)
        if iso:
            return iso
        try:
            value = float(value)
        except ValueError:
            value = 0.0
    try:
        dt = datetime.fromtimestamp(float(value), timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        dt = datetime.fromtimestamp(0, timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def _columns(conn: sqlite3.Connection) -> set[str]:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(messages)")}
    missing = [c for c in REQUIRED_COLUMNS if c not in cols]
    if missing:
        raise SourceFormatError(f"messages に列が無い: {','.join(missing)}")
    return cols


def _select(cols: set[str]) -> str:
    extra = ", ".join(f"m.{c}" if c in cols else f"NULL AS {c}" for c in ("tool_calls", "_compressed_summary"))
    return (f"SELECT m.id, m.session_id, m.role, m.content, m.timestamp, {extra}, "
            "COALESCE(m.message_uid, 'rowid:' || m.id) AS uid "
            "FROM messages m JOIN sessions s ON s.id = m.session_id")


def read_messages(conn: sqlite3.Connection, sources: tuple[str, ...], since_id: int) -> list[Message]:
    cols = _columns(conn)
    marks = ",".join("?" * len(sources))
    base = _select(cols) + f" WHERE s.source IN ({marks}) AND m.role IN ('user','assistant')"
    touched = conn.execute(base + " AND m.id > ?", (*sources, since_id)).fetchall()
    keys = {(r["session_id"], r["uid"]) for r in touched}
    if not keys:
        return []
    sessions = sorted({k[0] for k in keys})
    rows: list[sqlite3.Row] = []
    for i in range(0, len(sessions), CHUNK):
        part = sessions[i:i + CHUNK]
        rows += conn.execute(base + f" AND m.session_id IN ({','.join('?' * len(part))}) ORDER BY m.id",
                             (*sources, *part)).fetchall()
    grouped: dict[tuple[str, str], list[sqlite3.Row]] = {}
    for r in rows:
        key = (r["session_id"], r["uid"])
        if key in keys:
            grouped.setdefault(key, []).append(r)
    return [Message(k[0], k[1], tuple(v)) for k, v in grouped.items()]


def is_compaction(row: sqlite3.Row) -> bool:
    if row["_compressed_summary"]:
        return True
    return (row["content"] or "").lstrip().startswith(COMPACTION_PREFIXES)


def adopt(rows) -> tuple[sqlite3.Row | None, int]:
    kept = [r for r in rows if not is_compaction(r)]
    if not kept:
        return None, 0
    first = kept[0]
    ignored = sum(1 for r in kept[1:] if (r["content"] or "") != (first["content"] or ""))
    return first, ignored
