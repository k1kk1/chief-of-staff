"""Helpers for assigning stable names to Pi Manager tabs in Orca."""
from __future__ import annotations

import json
import re
import argparse
import subprocess
import sys
from pathlib import Path
from typing import Any


_PREFIX = "Pi Manager "


def manager_numbers(data: Any) -> set[int]:
    """Return numbers already used by Pi Manager chat or terminal titles."""
    if isinstance(data, str):
        data = json.loads(data)
    if isinstance(data, dict):
        data = data.get("result", data)
        agents = data.get("agents", []) if isinstance(data, dict) else []
    else:
        agents = []
    numbers: set[int] = set()
    for agent in agents:
        title = agent.get("title", "") if isinstance(agent, dict) else ""
        match = re.match(r"^Pi Manager (\d+)\s*\|", title)
        if match:
            numbers.add(int(match.group(1)))
    return numbers


def make_title(prompt: str) -> str:
    """Make a concise human-readable label from the manager instruction."""
    value = re.sub(r"\s+", " ", prompt.strip())
    value = re.sub(r"^/skill:aidd-dev-pi\s*", "", value, flags=re.I)
    value = value or "再開"
    if len(value) > 54:
        value = value[:53].rstrip() + "…"
    return value


def next_number(data: Any) -> int:
    used = manager_numbers(data)
    number = 1
    while number in used:
        number += 1
    return number


def launch_result(data: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return launch result and outcome for both documented response envelopes."""
    if isinstance(data, str):
        data = json.loads(data)
    result = data.get("result", data) if isinstance(data, dict) else {}
    if not isinstance(result, dict):
        return {}, {}
    launch = result.get("launch")
    if isinstance(launch, dict):
        outcome = launch.get("outcome", {})
        return launch, outcome if isinstance(outcome, dict) else {}
    outcome = result.get("outcome", {})
    return result, outcome if isinstance(outcome, dict) else {}


def launch_session_id(data: Any) -> str | None:
    """Extract the created structured chat session identifier from Orca's reply."""
    _, outcome = launch_result(data)
    session = outcome.get("sessionId") or outcome.get("orcaSessionId")
    if isinstance(session, str):
        return session.removeprefix("orca_session_id:")
    return None


def rename_new_tab(payload: str, title: str) -> None:
    """Rename exactly the newly launched tab; never start a replacement launch."""
    _, outcome = launch_result(payload)
    kind = outcome.get("kind")
    if kind in ("chat", "structured"):
        session = launch_session_id(payload)
        if not session:
            raise RuntimeError("Orca launch succeeded but returned no chat session ID; tab was not renamed")
        subprocess.run(["orca", "chat", "rename", "--session", session, "--name", title, "--json"], check=True)
        return
    if kind in ("terminal", "terminal-agent"):
        terminal = outcome.get("handle") or outcome.get("terminalHandle")
        if not terminal:
            raise RuntimeError("Orca launched a terminal but returned no terminal handle; tab was not renamed")
        subprocess.run(["orca", "terminal", "rename", "--terminal", terminal, "--title", title, "--json"], check=True)
        return
    raise RuntimeError(f"Orca launch succeeded with unrecognized surface {kind!r}; tab was not renamed")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("prepare", "rename"))
    parser.add_argument("prompt")
    parser.add_argument("--title")
    parser.add_argument("--model-label", default="")
    args = parser.parse_args()
    if args.action == "prepare":
        listing = subprocess.run(["orca", "agent", "list", "--json"], check=True, text=True, capture_output=True)
        number = next_number(listing.stdout)
        suffix = f" ({args.model_label})" if args.model_label else ""
        print(f"{number}\t{_PREFIX}{number} | {make_title(args.prompt)}{suffix}")
        return 0
    try:
        if not args.title:
            raise ValueError("missing tab title")
        rename_new_tab(Path(args.prompt).read_text(), args.title)
    except Exception as exc:
        print(f"pi-manager: launch succeeded, but tab naming failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
