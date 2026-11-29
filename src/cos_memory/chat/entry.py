"""Process-local hook entrypoint for session chat memory.

Hooks use the public sync/view commands and the read-only stdio MCP interface; no
agent history or personal settings are modified.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
from typing import Callable, Sequence

CLAUDE_LIMIT = 9_000


class ChatLogUnavailable(RuntimeError):
    """The current session has not produced a first imported message yet."""


MEMORY_VIEW_REMINDER = "全体は memory_view で読み直してください。"


def hook_mode(event: dict) -> str:
    """Select full context at startup, incremental updates per prompt, refresh after resume/compact."""
    name = event.get("hook_event_name")
    if name == "UserPromptSubmit":
        return "delta"
    if name == "PreCompact":
        return "refresh"
    if name == "SessionStart" and event.get("source") in {"resume", "compact", "clear", "fork"}:
        return "refresh"
    return "full"


def _validate(event: dict) -> tuple[str, str, str]:
    if not isinstance(event, dict):
        raise ValueError("event must be an object")
    session = event.get("session_id", event.get("session"))
    agent = event.get("agent")
    mode = event.get("mode") or hook_mode(event)
    if not isinstance(session, str) or not session or not isinstance(agent, str) or not agent:
        raise ValueError("event requires nonempty session_id and agent")
    if mode not in ("full", "delta", "refresh"):
        raise ValueError("mode must be full, delta, or refresh")
    return session, agent, mode


def log_id(agent: str, session: str) -> str:
    return f"session:{agent}:{session}"


def cursor_path(session: str, *, home: Path | None = None) -> Path:
    if home is None:
        from ..config import resolve_paths
        home = resolve_paths().home
    token = hashlib.sha256(session.encode("utf-8")).hexdigest()[:24]
    return Path(home) / "entry-cursors" / f"{token}.json"


def _read_cursor(path: Path) -> dict[str, int]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return {}
    if not isinstance(value, dict):
        return {}
    return {key: count for key, count in value.items()
            if isinstance(key, str) and isinstance(count, int) and not isinstance(count, bool) and count >= 0}


def _write_cursor(path: Path, cursor: dict[str, int]) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temp = path.with_suffix(f".{os.getpid()}.tmp")
    temp.write_text(json.dumps(cursor, sort_keys=True), encoding="utf-8")
    os.chmod(temp, 0o600)
    os.replace(temp, path)


def _mcp_call(own_log: str, name: str, args: dict, *, run=subprocess.run) -> object:
    """Call one existing read-only MCP tool through its documented newline JSON-RPC transport."""
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
         "params": {"name": name, "arguments": args}},
    ]
    try:
        result = run([sys.executable, "-m", "cos_memory", "chat", "mcp", "--log", own_log],
                     input="\n".join(json.dumps(item) for item in requests) + "\n", text=True,
                     capture_output=True, check=True)
    except subprocess.CalledProcessError as exc:
        if "failed: ValueError" in (exc.stderr or ""):
            raise ChatLogUnavailable("current chat log is not initialized") from None
        raise
    responses = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
    response = next((item for item in responses if item.get("id") == 2), None)
    if response is None or "error" in response:
        raise RuntimeError("memory MCP request failed")
    content = response.get("result", {}).get("content", [])
    if not content or not isinstance(content[0].get("text"), str):
        raise RuntimeError("memory MCP returned no text")
    return json.loads(content[0]["text"])


def _delta(logs: list[dict], cursor: dict[str, int], own_log: str, *,
           fetch: Callable[[str, int], str], budget: int) -> tuple[str, dict[str, int]]:
    parts: list[str] = []
    updated = dict(cursor)
    used = 0
    overflow_count = 0
    for row in logs:
        log = row.get("log_id")
        total = row.get("total")
        if not isinstance(log, str) or log == own_log or isinstance(total, bool) or not isinstance(total, int) or total < 0:
            continue
        previous = cursor.get(log, 0)
        if total < previous:
            # A migrated/resequenced log cannot be diffed safely by sequence alone.
            overflow_count += previous - total
            updated[log] = total
            continue
        count = total - previous
        if count <= 0:
            updated[log] = total
            continue
        if used + count * 32 > budget:
            overflow_count += count
            updated[log] = total
            continue
        messages = [fetch(log, seq) for seq in range(previous, total)]
        block = "\n".join(messages)
        if used + len(block) + 1 > budget:
            overflow_count += count
            updated[log] = total
            continue
        parts.append(block)
        used += len(block) + 1
        updated[log] = total
    output = "\n".join(parts)
    if overflow_count:
        notice = f"差分上限を超えた発言 {overflow_count} 件があります。{MEMORY_VIEW_REMINDER}"
        output = (output + "\n" + notice) if output and len(output) + len(notice) + 1 <= budget else notice
    return output[:budget], updated


def _logs(own_log: str, *, mcp_call=_mcp_call) -> list[dict]:
    result = mcp_call(own_log, "memory_logs", {"limit": 200})
    if isinstance(result, dict):
        result = result.get("logs", result.get("items", result))
    if not isinstance(result, list):
        raise RuntimeError("memory_logs returned an unsupported result")
    return [item for item in result if isinstance(item, dict)]


def _snapshot(logs: list[dict], own_log: str) -> dict[str, int]:
    return {row["log_id"]: row["total"] for row in logs
            if isinstance(row.get("log_id"), str) and row["log_id"] != own_log
            and isinstance(row.get("total"), int) and not isinstance(row.get("total"), bool)
            and row["total"] >= 0}


def get_context(event: dict, *, run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
                budget: int = CLAUDE_LIMIT, mcp_call=_mcp_call,
                state_home: Path | None = None) -> str:
    """Sync all sessions, then provide a full view or only unseen other-session messages."""
    session, agent, mode = _validate(event)
    if isinstance(budget, bool) or not isinstance(budget, int) or budget <= 0:
        raise ValueError("budget must be a positive integer")
    run([sys.executable, "-m", "cos_memory", "chat", "sync"], check=True,
        text=True, capture_output=True)
    log = log_id(agent, session)
    if mode == "full":
        result = run([sys.executable, "-m", "cos_memory", "chat", "view", log,
                      "--budget", str(budget)], check=False, text=True, capture_output=True)
        if result.returncode:
            if "failed: ValueError" in (result.stderr or ""):
                return ""
            raise RuntimeError("chat view failed")
        output = result.stdout[:budget]
        # Save the baseline of other visible sessions represented at startup.
        try:
            _write_cursor(cursor_path(session, home=state_home),
                          _snapshot(_logs(log, mcp_call=mcp_call), log))
        except (OSError, RuntimeError, subprocess.SubprocessError):
            pass  # The next event establishes a baseline instead of replaying the whole archive.
    else:
        path = cursor_path(session, home=state_home)
        cursor = _read_cursor(path)
        try:
            logs = _logs(log, mcp_call=mcp_call)
        except ChatLogUnavailable:
            return MEMORY_VIEW_REMINDER if mode == "refresh" else ""
        if not cursor:
            cursor = _snapshot(logs, log)
            _write_cursor(path, cursor)
            return MEMORY_VIEW_REMINDER if mode == "refresh" else ""
        def fetch(target: str, seq: int) -> str:
            result = mcp_call(log, "memory_zoom", {"log": target, "id": seq, "n": 1})
            if isinstance(result, dict) and "content" in result:
                content = result["content"]
                if isinstance(content, dict):
                    content = content.get("text", content)
                text = content.get("text", "") if isinstance(content, dict) else str(content)
            else:
                text = str(result)
            return f'{target} {seq}|{text}'
        output, cursor = _delta(logs, cursor, log, fetch=fetch, budget=budget)
        if mode == "refresh":
            if len(output) + len(MEMORY_VIEW_REMINDER) + 1 > budget:
                output = MEMORY_VIEW_REMINDER[:budget]
            else:
                output = (output + "\n" if output else "") + MEMORY_VIEW_REMINDER
        _write_cursor(path, cursor)
    return output


def hook_output(event: dict, *, run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
                limit: int = CLAUDE_LIMIT, mcp_call=_mcp_call, state_home: Path | None = None) -> dict | str:
    view = get_context(event, run=run, budget=limit, mcp_call=mcp_call, state_home=state_home)
    if event.get("hook_event_name") == "PreCompact":
        return ("圧縮要約には直近の memory_view の log と T を残してください。"
                "圧縮後は memory_view を呼び、最新の全体 view を読み直してください。")
    return {"hookSpecificOutput": {"hookEventName": event.get("hook_event_name", "UserPromptSubmit"),
                                   "additionalContext": view[:limit]}}


def claude_settings(command: list[str]) -> dict:
    """Build a composable Claude hook fragment; callers must merge, not replace user settings."""
    session_hooks = [{"matcher": matcher, "hooks": [{"type": "command", "command": shlex.join(command),
                                                       "timeout": 30}]}
                     for matcher in ("startup", "resume", "compact", "clear", "fork")]
    prompt_hook = {"hooks": [{"type": "command", "command": shlex.join(command), "timeout": 30}]}
    return {"hooks": {"SessionStart": session_hooks, "UserPromptSubmit": [prompt_hook],
                     "PreCompact": [prompt_hook]}}


def mcp_config(log: str, command: str = "python3") -> dict:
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
    print(result if isinstance(result, str) else json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())