"""`cos start` / `cos`: start global (~/COS) or project (~/COS/projects/<slug>) orchestrator on Orca or here."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
from typing import Callable, Mapping

from cos_orchestrator import config as agent_config
from cos_orchestrator import projects
from cos_orchestrator import start as orch_start
from cos_orchestrator.function_launch import launch_choice
from cos_orchestrator.start import (MemoryEntryStatus, codex_trust_guidance,
                                    managed_memory_config, memory_project_id)

from . import config as host_config
from . import state
from .hosts import KNOWN, HostError, LaunchFailed, LaunchRequest, get_adapter

SETUP_DOC = "docs/orchestrator/cos-orchestrator-setup.md"


def argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cos start", allow_abbrev=False,
                                     description="Start the global (~/COS) or project (~/COS/projects/<slug>) orchestrator")
    parser.add_argument("--host", help="orca or here")
    parser.add_argument("--project", help="registered project slug (~/COS/projects/<slug>/project.md); "
                                           "omitted: chosen from the current directory")
    parser.add_argument("--global", dest="global_", action="store_true", help="start the 全体 orchestrator")
    parser.add_argument("--agent", help="agent ID (default: config [default])")
    parser.add_argument("--model")
    parser.add_argument("--effort")
    parser.add_argument("--worktree", help="Orca workspace selector (default: path:<working directory>)")
    parser.add_argument("--new", action="store_true", help="start even if the same Orca tab title is open")
    parser.add_argument("--print", action="store_true", help="print the launch command; do not start")
    return parser


def parse_arguments(argv: list[str] | None):
    parser = argument_parser()
    args = parser.parse_args(argv)
    if args.global_ and args.project:
        parser.error("--global cannot be combined with --project")
    return parser, args


def main(argv: list[str] | None = None, *, env: Mapping[str, str] | None = None,
         clock: Callable[[], datetime] | None = None,
         adapter_for: Callable[[str], object] = get_adapter,
         sessions: Callable[[], dict | None] = orch_start.sessions,
         orca_folder: Callable[[Path], None] = orch_start.ensure_orca_folder,
         cwd: Path | None = None,
         trust_probe: Callable[[Path, str], bool] | None = None) -> int:
    environ = os.environ if env is None else env
    clock = clock or (lambda: datetime.now(timezone.utc))
    parser, args = parse_arguments(argv)
    home = agent_config.cos_home(environ)
    workspace = agent_config.cos_workspace(environ)

    cfg_path = home / "config.toml"
    if not cfg_path.is_file():
        print(f"{parser.prog}: config file {cfg_path} is missing; create it following {SETUP_DOC}",
              file=sys.stderr)
        return 2

    if not (args.project or args.global_):
        args.project = orch_start.route(home, workspace, Path.cwd() if cwd is None else cwd, prog=parser.prog)

    try:
        host = host_config.resolve(host_config.load(cfg_path), use="start", host=args.host)
        project = projects.load(workspace, args.project) if args.project else None
        orchestrator_config = agent_config.load(cfg_path)
        choice = launch_choice(orchestrator_config, "orchestrator", agent=args.agent,
                               model=args.model, effort=args.effort,
                               project_ids=[args.project] if args.project else [])
    except ValueError as exc:
        print(f"{parser.prog}: {cfg_path}: {exc} (see {SETUP_DOC})", file=sys.stderr)
        return 2

    slug = project.slug if project else None
    launch_scope = "project" if project else "global"
    previous = state.last(home, scope=launch_scope, project=slug)
    last_line = state.describe(previous, clock()) if previous else None
    if last_line:
        print(last_line)
    open_sessions = sessions() if host == "orca" else None
    title = orch_start.project_title(project.slug) if project else orch_start.GLOBAL_TITLE
    if host == "orca" and not args.print and not args.new:
        code = orch_start.already_open(title, open_sessions, parser.prog)
        if code is not None:
            return code

    workdir = projects.workspace_dir(workspace, slug) if slug else workspace
    if project:
        try:
            orch_start.verify_project_memory(workdir, choice["agent"], memory_project_id(project, environ), environ)
        except ValueError as exc:
            print(f"{parser.prog}: {exc}; nothing was started", file=sys.stderr)
            return 1

    if not args.print:
        try:
            if project:
                projects.prepare_workspace(workspace, project)
                if host == "orca" and not args.worktree:
                    orca_folder(workdir)
            else:
                projects.place_rules(workspace)
        except (OSError, ValueError) as exc:
            print(f"start: {exc}; nothing was started", file=sys.stderr)
            return 1
    try:
        memory_status = managed_memory_config(
            workdir, choice["agent"], project=slug, memory_project=memory_project_id(project, environ),
            install=not args.print, env=environ, probe_trust=not args.print and host == "orca",
            trust_probe=trust_probe)
    except orch_start.MemoryScopeError as exc:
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
        print(f"{parser.prog}: {codex_trust_guidance(print_mode=args.print)}", file=sys.stderr)

    _, workdir, prompt = orch_start.target(
        home, workspace, project, open_sessions, environ,
        managed_entry=memory_status.enabled,
        trust_pending=memory_status.trust_pending,
        print_mode=args.print, agent=choice["agent"],
    )
    if choice["agent"] in ("codex", "hermes", "antigravity") and not memory_status.enabled and (not project or memory_project_id(project, environ)):
        prompt += "\n\n" + orch_start.memory_startup_fallback(
            "project" if project else "full", memory_project_id(project, environ),
            env=environ, print_mode=args.print)
    if last_line:
        prompt += "\n\n" + last_line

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
        print(json.dumps({"host": host, "title": title, "workdir": str(workdir), "argv": argv_out, "prompt": prompt},
                         ensure_ascii=False, indent=2))
        return 0

    command = [host, choice["agent"], *request.options]
    try:
        record = state.begin(home, agent=choice["agent"], host=host, command=command, now=clock(),
                             scope=launch_scope, project=slug)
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
        save(result=state.FAILED, note=str(exc))
        return exc.returncode or 1
    except Exception as exc:
        save(result=state.UNKNOWN, note=f"{type(exc).__name__}: {exc}")
        print(f"start: launch outcome unknown ({exc}); check the host for a new session. "
              "Do not start again until you have", file=sys.stderr)
        return 1
    sys.stdout.write(receipt.stdout)
    sys.stderr.write(receipt.stderr)
    result = state.STARTED if receipt.status == KNOWN else state.UNKNOWN
    saved = save(result=result, session=receipt.session, handle=receipt.handle)
    if receipt.status != KNOWN:
        print("start: launch outcome unknown; check the host for the session. Do not start again until you have",
              file=sys.stderr)
        return 1
    if host == "orca":
        warning = orch_start.retire_stale(title, open_sessions, agent_config.stale_tab(orchestrator_config), adapter,
                                          now=clock(), prog=parser.prog)
        if warning:
            save(note=f"old tab not renamed: {warning}")
    try:
        adapter.rename(receipt, title)
    except HostError as exc:
        if host != "here":
            save(note=f"tab not named: {exc}")
            print(f"start: launch succeeded, but the tab was not named {title!r}; rename it before talking, "
                  f"or the conversation tree will not record it: {exc}", file=sys.stderr)
            return 1
    print(f"started {title}", file=sys.stderr)
    return 0 if saved else 1
