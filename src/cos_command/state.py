"""Launch history under COS_HOME/state: one JSON record per launch, replaced atomically.

A record is written as "starting" before the host is called, so a crash between the launch and the final
write leaves a visible unknown outcome instead of no trace. Retention and cross-process locking are not
decided (design §12): every record has its own file, so concurrent runs never share a file and none is rotated.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
import uuid

STARTING, STARTED, FAILED, UNKNOWN = "starting", "started", "failed", "unknown"
# starting means the final write never happened, so it is reported like unknown.
UNCERTAIN = frozenset({STARTING, UNKNOWN})


def launches_dir(home: Path) -> Path:
    return Path(home) / "state" / "launches"


def _write(path: Path, record: dict) -> None:
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, prefix=".tmp-", delete=False) as out:
        staged = Path(out.name)
        try:
            json.dump(record, out, ensure_ascii=False, indent=2)
            out.write("\n")
            out.flush()
            os.fsync(out.fileno())
        except BaseException:
            staged.unlink(missing_ok=True)
            raise
    os.chmod(staged, 0o600)
    os.replace(staged, path)


def begin(home: Path, *, agent: str, host: str, command: list[str], now: datetime | None = None,
          scope: str | None = None, project: str | None = None) -> Path:
    """Create the record before launching; raises OSError when it cannot be saved."""
    now = now or datetime.now(timezone.utc)
    directory = launches_dir(home)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = directory / f"{now.strftime('%Y%m%dT%H%M%S%fZ')}-{uuid.uuid4().hex[:8]}.json"
    record: dict = {
        "schema_version": 1,
        "started_at": now.isoformat(),
        "agent": agent,
        "host": host,
        "command": command,
        "result": STARTING,
    }
    if scope is not None:
        record["scope"] = scope
    if project is not None:
        record["project"] = project
    _write(path, record)
    return path


def finish(path: Path, **fields) -> dict:
    """Merge the outcome (result, session, handle, output, sync, note) into the record."""
    record = json.loads(Path(path).read_text(encoding="utf-8"))
    record.update({key: value for key, value in fields.items() if value is not None})
    _write(Path(path), record)
    return record


def last(home: Path, *, scope: str | None = None, project: str | None = None) -> dict | None:
    """Newest readable record matching scope/project (or newest overall when both omitted)."""
    directory = launches_dir(home)
    if not directory.is_dir():
        return None
    for path in sorted(directory.glob("*.json"), reverse=True):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not (isinstance(record, dict) and isinstance(record.get("started_at"), str)):
            continue
        if scope is not None and (record.get("scope") != scope or record.get("project") != project):
            continue
        if scope is None and project is not None and record.get("project") != project:
            continue
        return record
    return None


def describe(record: dict, now: datetime | None = None) -> str:
    """One line for the previous launch; an uncertain result tells the reader to check the host."""
    now = now or datetime.now(timezone.utc)
    try:
        started = datetime.fromisoformat(record["started_at"])
        when = f"{started.astimezone().strftime('%Y-%m-%d %H:%M')}（{(now - started).total_seconds() / 3600:.1f} 時間前）"
    except (KeyError, ValueError, TypeError):
        when = "時刻不明"
    result = record.get("result")
    parts = [f"{record.get('host', '?')}/{record.get('agent', '?')}", f"結果 {result or '不明'}"]
    for key, label in (("session", "session"), ("handle", "handle"), ("output", "出力")):
        if record.get(key):
            parts.append(f"{label} {record[key]}")
    line = f"前回起動: {when} " + " ".join(parts)
    if result in UNCERTAIN or result is None:
        line += "（結果不明: host でセッションを照合する。自動では再起動しない）"
    return line
