"""SessionStart-to-Orca mapping for opt-in COS manager conversation ingestion."""
from __future__ import annotations

import fcntl
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

PREFIX = "COS Orchestrator |"
TIMEOUT = 1.5


def conversation_id(title: str | None) -> str:
    """Map only the newly agreed tab titles; legacy/unknown titles remain on main."""
    if title == f"{PREFIX} 全体":
        return "cos-orchestrator:global"
    match = re.fullmatch(re.escape(PREFIX) + r" ([a-z0-9][a-z0-9-]{0,62})", title or "")
    if match:
        return "cos-orchestrator:project:" + match.group(1)
    return "main"


def _title(orca_id: str) -> str | None:
    try:
        result = subprocess.run(["orca", "agent", "show", orca_id, "--json"], capture_output=True,
                              text=True, timeout=TIMEOUT, check=False)
        if result.returncode != 0:
            return None
        obj = json.loads(result.stdout)
        # CLI versions have returned the record directly or wrapped in result.
        if isinstance(obj, dict) and isinstance(obj.get("result"), dict):
            obj = obj["result"]
        if isinstance(obj, dict) and isinstance(obj.get("title"), str):
            return obj["title"]
        places = obj.get("places") if isinstance(obj, dict) else None
        if isinstance(places, list):
            titles = [p.get("title") for p in places
                      if isinstance(p, dict) and p.get("orcaSessionId", "").endswith(orca_id.removeprefix("orca_session_id:"))
                      and isinstance(p.get("title"), str)]
            return titles[0] if titles else None
        return None
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None


def _load(path: Path) -> dict:
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) and isinstance(obj.get("sessions"), dict) else {"sessions": {}}
    except (OSError, ValueError):
        return {"sessions": {}}


def register(home: Path, data: object, orca_id: str | None = None) -> None:
    """Record hook correspondence; determine title later, so transient CLI failures are retryable."""
    if not isinstance(data, dict):
        return
    sid, transcript = data.get("session_id"), data.get("transcript_path")
    if not all(isinstance(x, str) and x for x in (sid, transcript, orca_id)):
        return
    path = home / "conversation" / "claude-sessions.json"
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock_path = path.with_suffix(".lock")
    with lock_path.open("a") as lock:
        os.chmod(lock_path, 0o600)
        fcntl.flock(lock, fcntl.LOCK_EX)
        obj = _load(path)
        prior = obj["sessions"].get(sid, {})
        obj["sessions"][sid] = {"transcript_path": transcript, "orca_id": orca_id,
                                  "certified": bool(prior.get("certified")), "pending": True}
        _atomic(path, obj)


def _atomic(path: Path, obj: dict) -> None:
    fd, tmp = tempfile.mkstemp(prefix=".claude-sessions-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False)
            f.write("\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass


def certified_files(home: Path) -> list[str]:
    """Re-evaluate pending records on every ingest; preserve certified offline."""
    path = home / "conversation" / "claude-sessions.json"
    if not path.exists():
        return []
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        obj = _load(path)
        changed = False
        result = []
        for record in obj["sessions"].values():
            if not isinstance(record, dict):
                continue
            if record.get("pending"):
                title = _title(str(record.get("orca_id", "")))
                if title is not None:
                    record["certified"] = title.startswith(PREFIX)
                    record["title"] = title
                    record["pending"] = False
                    changed = True
            if record.get("certified") and isinstance(record.get("transcript_path"), str):
                result.append(record["transcript_path"])
        if changed:
            _atomic(path, obj)
        return result


def certified_conversations(home: Path) -> list[tuple[str, str]]:
    """Certified transcript paths paired with a strict tab-derived conversation ID."""
    certified_files(home)  # Re-evaluate pending records and persist their title classification.
    obj = _load(home / "conversation" / "claude-sessions.json")
    result = []
    for record in obj["sessions"].values():
        if not isinstance(record, dict) or not record.get("certified"):
            continue
        transcript = record.get("transcript_path")
        if isinstance(transcript, str):
            result.append((transcript, conversation_id(record.get("title"))))
    return result
