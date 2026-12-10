"""Conversation IDs of the agent CLIs, shared by `cos start` (orchestrators) and `cos task` (task sessions).

claude and pi take an ID chosen before the launch, codex is matched from its own session log after it ended, and
Antigravity is not supported yet. A record (a launch record or a session of task.json) keeps conversation_id and
conversation_source ("assigned" or "matched").
"""
from __future__ import annotations

from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
import uuid

from . import agents


def can_continue(previous: dict | None, agent: str) -> bool:
    """Whether the previous record names a conversation this agent can continue (its store is not looked at)."""
    return bool(previous and previous.get("conversation_id") and previous.get("agent") == agent
                and agent in agents.RESUMABLE)


def identify(agent: str, continued: dict | None) -> tuple[str | None, str | None]:
    """(conversation_id, conversation_source) to record for a launch; continued is the record it goes on from."""
    if continued:
        return continued["conversation_id"], continued.get("conversation_source")
    return (str(uuid.uuid4()), "assigned") if agent in agents.ASSIGNED_IDS else (None, None)


def same_path(a, b) -> bool:
    """Same file system entry (robust to case-insensitive volumes and /var vs /private/var)."""
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def match_codex(environ, workdir: Path, since: datetime, until: datetime, taken: set) -> str | None:
    """The first Codex session log whose cwd is workdir and which began between since and until (its id)."""
    root = Path(environ.get("CODEX_HOME") or Path(environ.get("HOME") or Path.home()) / ".codex") / "sessions"
    days = sorted({(moment.astimezone() + timedelta(days=shift)).date()
                   for moment in (since, until) for shift in (-1, 0, 1)})
    found = []
    for day in days:
        for path in sorted((root / f"{day:%Y}" / f"{day:%m}" / f"{day:%d}").glob("rollout-*.jsonl")):
            try:
                with open(path, encoding="utf-8") as stream:
                    head = json.loads(stream.readline(4_000_000))
                payload = head.get("payload") if head.get("type") == "session_meta" else None
                began = datetime.fromisoformat(payload["timestamp"])
                session_id, cwd = payload["id"], payload["cwd"]
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                continue
            if (isinstance(session_id, str) and isinstance(cwd, str) and session_id not in taken
                    and began.tzinfo is not None and since <= began <= until and same_path(cwd, workdir)):
                found.append((began, session_id))
    return min(found)[1] if found else None


def exists(agent: str, conversation: str, environ, workdir: Path) -> bool | None:
    """Whether the agent's own session store holds this conversation; None when that cannot be told beforehand.

    claude: <CLAUDE_CONFIG_DIR or ~/.claude>/projects/*/<id>.jsonl. codex: rollout-*-<id>.jsonl under
    <CODEX_HOME or ~/.codex>/sessions or archived_sessions. pi: <PI_CODING_AGENT_DIR or ~/.pi/agent>/sessions/*/*_<id>.jsonl,
    but None when PI_CODING_AGENT_SESSION_DIR or a sessionDir setting (user or project) may put it elsewhere.
    """
    home = Path(environ.get("HOME") or Path.home())
    if agent == "claude":
        base = Path(environ.get("CLAUDE_CONFIG_DIR") or home / ".claude") / "projects"
        return any(base.glob(f"*/{_glob_escape(conversation)}.jsonl"))
    if agent == "codex":
        base = Path(environ.get("CODEX_HOME") or home / ".codex")
        return any(path for folder in ("sessions", "archived_sessions")
                   for path in (base / folder).rglob(f"rollout-*{_glob_escape(conversation)}.jsonl"))
    if agent == "pi":
        agent_dir = Path(environ.get("PI_CODING_AGENT_DIR") or home / ".pi" / "agent")
        if environ.get("PI_CODING_AGENT_SESSION_DIR"):
            return None
        for settings in (agent_dir / "settings.json", Path(workdir) / ".pi" / "settings.json"):
            try:
                data = json.loads(settings.read_text(encoding="utf-8")) if settings.is_file() else {}
            except (OSError, ValueError):
                return None
            if not isinstance(data, dict) or "sessionDir" in data:
                return None
        return any((agent_dir / "sessions").glob(f"*/*_{_glob_escape(conversation)}.jsonl"))
    return None


def _glob_escape(text: str) -> str:
    return re.sub(r"([*?\[])", r"[\1]", text)
