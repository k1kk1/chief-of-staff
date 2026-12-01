"""`cos start` / `cos restart`: show the previous launch, add unreconciled delegations, start once.

restart synchronizes the conversation tree first and does not launch when that fails. Plain start does not
synchronize (SYNC_ON_START): the available production measurements cover only three ct builds (11 seconds)
and a dry-run with 202 unsummarized items, not a full sync; full-tree duration and token use remain unverified.
The launch record keeps each restart sync's duration and exit code. An unknown launch outcome is reported and
never retried.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import time
from typing import Callable, Mapping

from cos_orchestrator import config as agent_config
from cos_orchestrator import projects
from cos_orchestrator import start as legacy
from cos_orchestrator.start import (MemoryEntryStatus, codex_trust_guidance,
                                    managed_memory_config, memory_project_id)
from cos_orchestrator import task_workspace
from cos_orchestrator.function_launch import launch_choice

from . import config as host_config
from . import state
from .hosts import KNOWN, HostError, LaunchFailed, LaunchRequest, get_adapter

SYNC_ON_START = False
MAX_PENDING = 20


def pending_delegations(env: Mapping[str, str] | None = None) -> list[str]:
    """Delegations with no verification record, read from the Task Workspace each time (no copied state)."""
    try:
        root = task_workspace.default_root(env)
    except ValueError as exc:
        return [f"確認不能（Task Workspace の場所: {exc}）"]
    if not root.is_dir():
        return []
    found = []
    for workspace in sorted(root.iterdir()):
        task = workspace / "task"
        if workspace.is_symlink() or not task.is_dir() or task.is_symlink():
            continue
        if (task / "launch-pending.json").exists():
            found.append(f"{workspace.name}: 委任の起動結果が不明（Orca でセッションを確認。再委任しない）")
        for launch in sorted((task / "launches").glob("*.json")):
            session = launch.stem
            if (task / "returns" / f"{session}-verification.json").exists():
                continue
            returned = (task / "returns" / f"{session}.json").is_file()
            found.append(f"{workspace.name}: session {session} " + ("返却済み・検証待ち（verify）" if returned
                                                               else "返却待ち（collect）"))
    return found


def compose_prompt(base: str, last_line: str | None, pending: list[str]) -> str:
    lines = []
    if last_line:
        lines += [last_line, ""]
    if pending:
        lines += [f"未照合の委任（{len(pending)} 件。verify 記録がないもの）:"]
        lines += [f"- {item}" for item in pending[:MAX_PENDING]]
        if len(pending) > MAX_PENDING:
            lines.append(f"- …ほか {len(pending) - MAX_PENDING} 件")
        lines.append("collect と verify が済むまで完了扱いにしない。")
    else:
        lines.append("未照合の委任: なし")
    return base + "\n\n" + "\n".join(lines)


def run_sync() -> int:
    from cos_memory import cli as memory
    return memory.main(["ct", "sync"])


def argument_parser(*, restart: bool = False) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cos restart" if restart else "cos start", allow_abbrev=False,
                                     description="Start the orchestrator with the previous launch and open delegations")
    parser.add_argument("--host", help="orca, herdr or here")
    parser.add_argument("--project", help="registered project slug (~/.cos/projects/<slug>.md); "
                                           "omitted: chosen from the current directory")
    parser.add_argument("--global", dest="global_", action="store_true", help="start the 全体 orchestrator")
    parser.add_argument("--register", action="store_true",
                        help="register the current folder even where cos would not (home, temporary folders); "
                             "slug: --project or the folder name")
    parser.add_argument("--agent", help="agent ID (default: config [default])")
    parser.add_argument("--model")
    parser.add_argument("--effort")
    parser.add_argument("--worktree", help="Orca workspace selector (default: path:$COS_HOME)")
    parser.add_argument("--new", action="store_true", help="start even if the same Orca tab title is open")
    parser.add_argument("--print", action="store_true", help="print the launch; do not synchronize, record or start")
    parser.add_argument("--rules-choice", choices=("replace", "append"), help="explicit choice for existing scope AGENTS.md")
    return parser


def parse_arguments(argv: list[str] | None, *, restart: bool = False):
    parser = argument_parser(restart=restart)
    args = parser.parse_args(argv)
    if args.global_ and (args.project or args.register):
        parser.error("--global cannot be combined with --project or --register")
    if args.register and args.print:
        parser.error("--register writes a registration; run it without --print")
    return parser, args


def main(argv: list[str] | None = None, *, restart: bool = False,
         sync: Callable[[], int] | None = None, env: Mapping[str, str] | None = None,
         clock: Callable[[], datetime] | None = None, monotonic: Callable[[], float] = time.monotonic,
         adapter_for: Callable[[str], object] = get_adapter,
         sessions: Callable[[], dict | None] = legacy.sessions,
         orca_folder: Callable[[Path], None] = legacy.ensure_orca_folder,
         cwd: Path | None = None,
         trust_probe: Callable[[Path, str], bool] | None = None) -> int:
    environ = os.environ if env is None else env
    clock = clock or (lambda: datetime.now(timezone.utc))
    parser, args = parse_arguments(argv, restart=restart)
    home = agent_config.cos_home(environ)
    if args.register or not (args.project or args.global_):  # the directory decides (COS-008, COS-019)
        picked = legacy.route(home, Path.cwd() if cwd is None else cwd, register=args.register,
                              slug=args.project, dry_run=args.print, prog=parser.prog, env=environ)
        if isinstance(picked, int):
            return picked
        args.project = picked
    try:  # configuration errors stop before any side effect
        host = host_config.resolve(host_config.load(home / "config.toml"), use="start", host=args.host)
        project = projects.load(home, args.project) if args.project else None
        orchestrator_config = agent_config.load(home / "config.toml")
        choice = launch_choice(orchestrator_config, "orchestrator", agent=args.agent,
                               model=args.model, effort=args.effort, project_ids=[args.project] if args.project else [])
    except ValueError as exc:
        parser.error(str(exc))

    previous = state.last(home)
    last_line = state.describe(previous, clock()) if previous else None
    if last_line:
        print(last_line)
    open_sessions = sessions() if host == "orca" else None  # only Orca can list open tabs
    title = legacy.project_title(project.slug) if project else legacy.GLOBAL_TITLE
    if host == "orca" and not args.print and not args.new:
        code = legacy.already_open(title, open_sessions, parser.prog)
        if code is not None:
            return code

    if project:
        try:
            legacy.verify_project_memory(projects.workspace_dir(home, project.slug), choice["agent"],
                                         memory_project_id(project, environ), environ)
        except ValueError as exc:
            print(f"{parser.prog}: {exc}; nothing was started", file=sys.stderr)
            return 1

    sync_result = None
    if restart and not args.print:
        began = monotonic()
        try:
            code = (sync or run_sync)()
        except Exception as exc:  # a failed sync must never fall through to a launch on a stale index
            print(f"restart: sync raised {type(exc).__name__}: {exc}; nothing was started", file=sys.stderr)
            return 1
        sync_result = {"seconds": round(monotonic() - began, 3), "code": code}
        if code:
            print(f"restart: conversation tree sync failed (exit {code}); nothing was started. "
                  "Fix it and run restart again", file=sys.stderr)
            return code if isinstance(code, int) else 1

    slug = project.slug if project else None
    workdir = projects.workspace_dir(home, slug) if slug else home
    if not args.print:
        try:
            if project:
                projects.prepare_workspace(home, project, environ, choice=args.rules_choice, interactive=sys.stdin.isatty())
                if host == "orca" and not args.worktree:
                    orca_folder(workdir)
            else:
                projects.place_rules(home, choice=args.rules_choice, interactive=sys.stdin.isatty())
        except (OSError, ValueError) as exc:
            print(f"start: {exc}; nothing was started", file=sys.stderr)
            return 1
    try:
        memory_status = managed_memory_config(
            workdir, choice["agent"], project=slug, memory_project=memory_project_id(project, environ),
            install=not args.print, env=environ, probe_trust=not args.print and host == "orca",
            trust_probe=trust_probe)
    except legacy.MemoryScopeError as exc:
        print(f"{parser.prog}: {exc}; nothing was started", file=sys.stderr)
        return 1
    except (OSError, ValueError) as exc:
        if project:
            print(f"{parser.prog}: Memory 設定を確認できない ({exc}); nothing was started", file=sys.stderr)
            return 1
        memory_status = MemoryEntryStatus()
        if not args.print:
            print(f"start: project memory settings were not installed ({type(exc).__name__}); "
                  "entry is unconfirmed", file=sys.stderr)
    if memory_status.trust_pending:
        note = codex_trust_guidance(print_mode=args.print)
        print(f"{parser.prog}: {note}", file=sys.stderr)
    _, workdir, base = legacy.target(home, project, open_sessions, environ,
                                     managed_entry=memory_status.enabled,
                                     trust_pending=memory_status.trust_pending,
                                     print_mode=args.print, agent=choice["agent"])
    prompt = compose_prompt(base, last_line, pending_delegations(environ))
    request = LaunchRequest(agent=choice["agent"], prompt=prompt, options=tuple(agent_config.launch_options(choice)[2:]),
                            worktree=args.worktree or f"path:{workdir.resolve()}", cwd=workdir if workdir.is_dir() else None,
                            model=choice["model"], effort=choice["effort"])
    try:
        adapter = adapter_for(host)
    except HostError as exc:
        print(f"start: {exc}", file=sys.stderr)
        return 2
    if args.print:
        argv_out = adapter.launch_argv(request) if hasattr(adapter, "launch_argv") else None
        print(json.dumps({"host": host, "title": title, "argv": argv_out, "prompt": prompt},
                         ensure_ascii=False, indent=2))
        return 0

    command = [host, choice["agent"], *request.options]
    try:
        record = state.begin(home, agent=choice["agent"], host=host, command=command, now=clock())
    except OSError as exc:
        print(f"start: could not save the launch record ({exc}); nothing was started", file=sys.stderr)
        return 1

    def save(**fields) -> bool:
        try:
            state.finish(record, **fields)
            return True
        except (OSError, ValueError) as exc:
            print(f"start: launch record {record} was not updated ({exc}); {fields}", file=sys.stderr)
            return False

    try:
        receipt = adapter.start(request)
    except LaunchFailed as exc:
        sys.stdout.write(exc.stdout)
        sys.stderr.write(exc.stderr)
        if not exc.stdout and not exc.stderr:
            print(f"start: {exc}", file=sys.stderr)
        save(result=state.FAILED, sync=sync_result, note=str(exc))
        return exc.returncode or 1
    except Exception as exc:  # the host may have started: report, never relaunch
        save(result=state.UNKNOWN, sync=sync_result, note=f"{type(exc).__name__}: {exc}")
        print(f"start: launch outcome unknown ({exc}); check the host for a new session. "
              "Do not start again until you have", file=sys.stderr)
        return 1
    sys.stdout.write(receipt.stdout)
    sys.stderr.write(receipt.stderr)
    result = state.STARTED if receipt.status == KNOWN else state.UNKNOWN
    saved = save(result=result, sync=sync_result, session=receipt.session, handle=receipt.handle)
    if receipt.status != KNOWN:
        print("start: launch outcome unknown; check the host for the session. Do not start again until you have",
              file=sys.stderr)
        return 1
    if host == "orca":  # --new beside an open tab of the same title: [orca] stale_tab renames the old one
        warning = legacy.retire_stale(title, open_sessions, agent_config.stale_tab(orchestrator_config), adapter,
                                      now=clock(), prog=parser.prog)
        if warning:
            save(note=f"old tab not renamed: {warning}")
    try:
        adapter.rename(receipt, title)
    except HostError as exc:
        if host != "here":  # here runs in this terminal and has no tab to name
            save(note=f"tab not named: {exc}")
            print(f"start: launch succeeded, but the tab was not named {title!r}; rename it before talking, "
                  f"or the conversation tree will not record it: {exc}", file=sys.stderr)
            return 1
    print(f"started {title}", file=sys.stderr)
    return 0 if saved else 1
