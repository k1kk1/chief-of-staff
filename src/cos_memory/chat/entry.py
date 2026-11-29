"""Process-local hook entrypoint for session chat memory.

The entry accepts synthetic event JSON and invokes only the existing public
``cos memory chat`` commands. It does not access databases or agent settings.
"""
from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
from typing import Callable, Sequence

CLAUDE_LIMIT = 9_000


def _validate(event: dict) -> tuple[str, str, str]:
    if not isinstance(event, dict):
        raise ValueError("event must be an object")
    session = event.get("session_id", event.get("session"))
    agent = event.get("agent")
    mode = event.get("mode", "full")
    if not isinstance(session, str) or not session or not isinstance(agent, str) or not agent:
        raise ValueError("event requires nonempty session_id and agent")
    if mode not in ("full", "delta"):
        raise ValueError("mode must be full or delta")
    return session, agent, mode


def log_id(agent: str, session: str) -> str:
    """Use the M2 session log identifier without assuming a host CLI flag API."""
    return f"session:{agent}:{session}"


def get_context(event: dict, *, run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
                budget: int = CLAUDE_LIMIT) -> str:
    """Start all-session sync and return this log's saved view, preserving empty sessions."""
    session, agent, _mode = _validate(event)
    if isinstance(budget, bool) or not isinstance(budget, int) or budget <= 0:
        raise ValueError("budget must be a positive integer")
    run([sys.executable, "-m", "cos_memory", "chat", "sync"], check=True,
        text=True, capture_output=True)
    log = log_id(agent, session)
    result = run([sys.executable, "-m", "cos_memory", "chat", "view", log,
                  "--budget", str(budget)], check=False, text=True, capture_output=True)
    if result.returncode:
        # A session without messages has no log yet; that is a valid empty context.
        if "failed: ValueError" in (result.stderr or ""):
            return ""
        raise RuntimeError("chat view failed")
    return result.stdout[:budget]


def hook_output(event: dict, *, run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
                limit: int = CLAUDE_LIMIT) -> dict:
    view = get_context(event, run=run, budget=limit)
    return {"hookSpecificOutput": {"hookEventName": event.get("hook_event_name", "UserPromptSubmit"),
                                   "additionalContext": view[:limit]}}


def claude_settings(command: list[str]) -> dict:
    """Build a composable Claude hook fragment; callers must merge, not replace user settings."""
    session_hooks = [{"matcher": matcher, "hooks": [{"type": "command", "command": shlex.join(command),
                                                       "timeout": 30}]}
                     for matcher in ("startup", "resume", "compact", "clear", "fork")]
    prompt_hook = {"hooks": [{"type": "command", "command": shlex.join(command), "timeout": 30}]}
    return {"hooks": {"SessionStart": session_hooks, "UserPromptSubmit": [prompt_hook]}}


def mcp_config(log: str, command: str = "python3") -> dict:
    """Return the exact stdio MCP command supported by ``cos chat mcp``."""
    return {"mcpServers": {"cos-memory": {"command": command,
                                            "args": ["-m", "cos_memory", "chat", "mcp", "--log", log]}}}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read a synthetic memory hook event from stdin")
    parser.add_argument("--hook", action="store_true", help="emit Claude Code hook JSON")
    parser.add_argument("--event", help="synthetic event JSON (otherwise read stdin)")
    parser.add_argument("--agent", help="agent identifier supplied by configured hook")
    args = parser.parse_args(argv)
    try:
        event = json.loads(args.event) if args.event is not None else json.load(sys.stdin)
        if args.agent:
            event.setdefault("agent", args.agent)
        result = hook_output(event) if args.hook else {"context": get_context(event)}
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"cos memory entry: {type(exc).__name__}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
