"""Start the orchestrator with the conversation-tree entry in its first prompt.

The entry is passed as launch text, so it does not depend on an agent's hooks or rule loading.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Mapping

from . import config
from .delegate import launch_outcome, session_id

TITLE = "COS Orchestrator | {agent}"
UNKNOWN = "確認不能"
MAX_INDEX_CHARS = 16000
_STATE_KEYS = ("会話", "件数", "最新 view", "未要約")


def index_path(env: Mapping[str, str] | None = None) -> Path:
    environ = os.environ if env is None else env
    home = environ.get("COS_MEMORY_HOME") or str(Path(environ.get("HOME", str(Path.home()))) / ".cos-memory")
    return Path(home) / "conversation" / "index.md"


def entry_prompt(path: Path, *, now: datetime | None = None) -> str:
    """Describe the index, its update time and tree state; missing values read 確認不能."""
    now = now or datetime.now(timezone.utc)
    try:
        text = path.read_text(encoding="utf-8")
        modified = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
    except (OSError, UnicodeDecodeError) as exc:
        text, reason = None, f"{UNKNOWN}（{type(exc).__name__}: {path}）"
    if text is None:
        updated = state = reason
        body = f"{UNKNOWN}（index.md を読めない）"
    else:
        hours = (now - modified).total_seconds() / 3600
        updated = f"{modified.astimezone().isoformat(timespec='seconds')}（{hours:.1f} 時間前）"
        found = dict(re.findall(r"^- (" + "|".join(map(re.escape, _STATE_KEYS)) + r"): (.+)$", text, re.M))
        state = "・".join(f"{key} {found[key]}" for key in _STATE_KEYS if key in found) or UNKNOWN
        body = text if len(text) <= MAX_INDEX_CHARS else (
            text[:MAX_INDEX_CHARS] + f"\n…（{len(text) - MAX_INDEX_CHARS} 文字を省略。全文は {path}）")
    return (
        "COS Orchestrator として起動した。この入口は起動コマンドが渡しており、hook やルールの読込に依存しない。\n"
        "利用時のルールは作業ディレクトリの AGENTS.md。\n"
        f"- 会話木の入口: {path}\n"
        f"- 入口の更新時刻: {updated}\n"
        f"- 会話木の状態: {state}\n"
        "（更新時刻は index.md のもので、最終取込の時刻ではない。古い・確認不能なら会話木の内容で現在を断定しない）\n"
        "--- index.md ここから ---\n"
        f"{body.rstrip()}\n"
        "--- index.md ここまで ---\n"
        "オーナーの依頼を待つ。"
    )


def rename_tab(reply, title: str, orca: str = "orca") -> None:
    """Rename exactly the launched tab; never start a replacement launch."""
    outcome = launch_outcome(reply)
    kind = outcome.get("kind")
    if kind in ("chat", "structured"):
        command = [orca, "chat", "rename", "--session", session_id(reply), "--name", title, "--json"]
    elif kind in ("terminal", "terminal-agent"):
        terminal = outcome.get("handle") or outcome.get("terminalHandle")
        if not terminal:
            raise ValueError("Orca launched a terminal but returned no handle")
        command = [orca, "terminal", "rename", "--terminal", terminal, "--title", title, "--json"]
    else:
        raise ValueError(f"unrecognized launch surface {kind!r}")
    subprocess.run(command, check=True, text=True, capture_output=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cos_orchestrator start",
                                     description="Start the orchestrator in ~/.cos with the conversation-tree entry")
    parser.add_argument("--agent", help="agent ID (default: config [default])")
    parser.add_argument("--model", help="override the configured model")
    parser.add_argument("--effort", help="override the configured effort")
    parser.add_argument("--worktree", help="Orca workspace selector (default: path:$COS_HOME)")
    parser.add_argument("--print", action="store_true", help="print the launch command; do not start")
    args = parser.parse_args(argv)

    try:
        choice = config.resolve(config.load(), agent=args.agent, model=args.model, effort=args.effort)
    except ValueError as exc:
        parser.error(str(exc))
    home = config.cos_home()
    title = TITLE.format(agent=choice["agent"])
    command = ["orca", "agent", "launch", *config.launch_options(choice),
               "--worktree", args.worktree or f"path:{home}",
               "--prompt", entry_prompt(index_path()), "--focus", "--json"]
    if args.print:
        print(json.dumps({"title": title, "argv": command}, ensure_ascii=False, indent=2))
        return 0
    try:
        result = subprocess.run(command, cwd=home if home.is_dir() else None, text=True, capture_output=True)
    except OSError as exc:
        parser.error(f"could not start orca: {exc}")
    sys.stdout.write(result.stdout)
    sys.stderr.write(result.stderr)
    if result.returncode:
        return result.returncode
    try:
        rename_tab(json.loads(result.stdout), title)
    except (ValueError, KeyError, subprocess.CalledProcessError) as exc:
        print(f"start: launch succeeded, but the tab was not named {title!r}; "
              f"rename it before talking, or the conversation tree will not record it: {exc}", file=sys.stderr)
        return 1
    print(f"started {title}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
