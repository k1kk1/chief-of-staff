"""`cos start` / `cos`: start the global (~/COS) or project (~/COS/projects/<slug>) orchestrator in this terminal.

`--attach --pid` / `--release` register or unregister an already running (resumed) session instead (attach.py).
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Callable, Mapping

from cos_orchestrator import config as agent_config
from cos_orchestrator import projects
from cos_orchestrator import start as orch_start
from cos_orchestrator.function_launch import launch_choice
from cos_orchestrator.start import (MemoryEntryStatus, codex_trust_guidance,
                                    managed_memory_config, memory_project_id)

from . import agents, attach, state

SETUP_DOC = "docs/orchestrator/cos-orchestrator-setup.md"
EXIT_LOCKED = 3  # same code as cos_memory's EXIT_LOCKED: the scope is already running


def argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cos start", allow_abbrev=False,
                                     description="Start the global (~/COS) or project (~/COS/projects/<slug>) "
                                                 "orchestrator in the current terminal")
    parser.add_argument("--project", help="registered project slug (~/COS/projects/<slug>/project.md); "
                                           "omitted: chosen from the current directory")
    parser.add_argument("--global", dest="global_", action="store_true", help="start the 全体 orchestrator")
    parser.add_argument("--agent", help="agent ID (default: config [default])")
    parser.add_argument("--model")
    parser.add_argument("--effort")
    parser.add_argument("--print", action="store_true", help="print the launch command; do not start "
                                                               "(with --attach: show the candidate process, read only)")
    parser.add_argument("--attach", action="store_true",
                        help="register an already running (resumed) orchestrator session named by --pid for the "
                             "--global or --project scope, instead of starting one (macOS only)")
    parser.add_argument("--pid", type=int, help="with --attach: process ID of the agent CLI (claude, codex, pi) "
                                                "running in the scope's COS workspace")
    parser.add_argument("--release", action="store_true",
                        help="end the --attach registration of the --global or --project scope "
                             "(the agent keeps running)")
    return parser


def parse_arguments(argv: list[str] | None):
    parser = argument_parser()
    args = parser.parse_args(argv)
    if args.global_ and args.project:
        parser.error("--global cannot be combined with --project")
    if args.attach and args.release:
        parser.error("--attach cannot be combined with --release")
    if args.pid is not None and not args.attach:
        parser.error("--pid needs --attach")
    if (args.attach or args.release) and (args.model or args.effort):
        parser.error("--model/--effort cannot be combined with --attach/--release")
    if args.release and (args.agent or args.print):
        parser.error("--release takes only --global or --project")
    if (args.attach and not args.print) or args.release:
        if not (args.global_ or args.project):
            parser.error("--attach/--release need an explicit --global or --project <slug>")
        if args.attach and args.pid is None:
            parser.error("--attach needs --pid <agent pid> (find it with: cos start --attach --print)")
    return parser, args


def main(argv: list[str] | None = None, *, env: Mapping[str, str] | None = None,
         clock: Callable[[], datetime] | None = None,
         run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
         cwd: Path | None = None,
         trust_probe: Callable[[Path, str], bool] | None = None,
         alive: Callable[..., bool | None] | None = None,
         sessions: Callable[[], list] | None = None) -> int:
    alive = alive or attach.procinfo.alive
    environ = os.environ if env is None else env
    clock = clock or (lambda: datetime.now(timezone.utc))
    parser, args = parse_arguments(argv)
    home = agent_config.cos_home(environ)
    workspace = agent_config.cos_workspace(environ)
    if args.attach and args.print:
        return attach.print_candidate(workspace=workspace, pid=args.pid, project=args.project, global_=args.global_)
    if args.attach:
        return attach.attach(home=home, workspace=workspace, pid=args.pid, project=args.project, agent=args.agent,
                             clock=clock, sessions=sessions)
    if args.release:
        return attach.release(home=home, workspace=workspace, project=args.project, clock=clock)

    cfg_path = home / "config.toml"
    if not cfg_path.is_file():
        print(f"{parser.prog}: config file {cfg_path} is missing; create it following {SETUP_DOC}",
              file=sys.stderr)
        return 2

    try:
        orchestrator_config = agent_config.load(cfg_path)
    except ValueError as exc:
        print(f"{parser.prog}: {exc} (see {SETUP_DOC})", file=sys.stderr)
        return 2

    if not (args.project or args.global_):
        args.project = orch_start.route(home, workspace, Path.cwd() if cwd is None else cwd, prog=parser.prog)

    try:
        project = projects.load(workspace, args.project) if args.project else None
        choice = launch_choice(orchestrator_config, "orchestrator", agent=args.agent,
                               model=args.model, effort=args.effort,
                               project_ids=[args.project] if args.project else [])
    except ValueError as exc:
        print(f"{parser.prog}: {cfg_path}: {exc} (see {SETUP_DOC})", file=sys.stderr)
        return 2
    try:
        agents.spec(choice["agent"])
    except agents.UnsupportedAgent as exc:
        print(f"{parser.prog}: {exc}; nothing was started", file=sys.stderr)
        return 2

    slug = project.slug if project else None
    launch_scope = "project" if project else "global"
    launch = lambda: _launch(parser, args, environ, clock, run, trust_probe, home, workspace, project, choice)
    if args.print:  # --print changes nothing, so it never takes the lock
        return launch()
    # Held from before rule placement until the record is finished: a second start of this scope changes nothing.
    lock = state.ScopeLock(home, scope=launch_scope, project=slug, agent=choice["agent"], now=clock())
    try:
        lock.__enter__()
    except state.ScopeLocked as exc:
        print(f"{parser.prog}: {exc}; 二重起動のため nothing was started", file=sys.stderr)
        return EXIT_LOCKED
    except OSError as exc:
        print(f"{parser.prog}: could not take the scope lock ({exc}); nothing was started", file=sys.stderr)
        return 1
    try:
        # A registered session whose guard died no longer holds the flock: refuse while its agent may be alive.
        try:
            live = attach.live_attachment(home, scope=launch_scope, project=slug, alive=alive,
                                          mark_stale=True, now=clock())
        except (OSError, ValueError) as exc:
            print(f"{parser.prog}: launch records could not be checked ({exc}); nothing was started", file=sys.stderr)
            return 1
        label = f"project {slug}" if slug else "全体"
        if live is not None:
            print(f"{parser.prog}: {label}: {attach.describe_live(*live, slug)}; 二重起動のため nothing was started",
                  file=sys.stderr)
            return EXIT_LOCKED
        # A resumed session that was never registered (or whose process was re-created) holds no lock either.
        try:
            others = attach.unregistered((sessions or attach.default_sessions())(), workspace, slug)
        except attach.procinfo.Unverifiable as exc:
            print(f"{parser.prog}: 稼働中のセッションを確認できない（{exc}）; nothing was started", file=sys.stderr)
            return 1
        if others:
            print(f"{parser.prog}: {label}: {attach.describe_unregistered(others, slug)}; 二重起動のため nothing was started",
                  file=sys.stderr)
            return EXIT_LOCKED
        return launch()
    finally:
        lock.__exit__(None, None, None)


def _launch(parser, args, environ, clock, run, trust_probe, home: Path, workspace: Path,
            project, choice: dict) -> int:
    slug = project.slug if project else None
    launch_scope = "project" if project else "global"
    previous = state.last(home, scope=launch_scope, project=slug)
    last_line = state.describe(previous, clock()) if previous else None
    if last_line and not args.print:  # --print keeps stdout pure JSON; the line is in its prompt
        print(last_line)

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
            else:
                projects.place_rules(workspace)
        except (OSError, ValueError) as exc:
            print(f"start: {exc}; nothing was started", file=sys.stderr)
            return 1
    try:
        memory_status = managed_memory_config(
            workdir, choice["agent"], project=slug, memory_project=memory_project_id(project, environ),
            install=not args.print, env=environ, probe_trust=not args.print, trust_probe=trust_probe)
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

    title, workdir, prompt = orch_start.target(
        home, workspace, project, environ,
        managed_entry=memory_status.enabled,
        trust_pending=memory_status.trust_pending,
        print_mode=args.print, agent=choice["agent"],
    )
    if choice["agent"] == "codex" and not memory_status.enabled and (not project or memory_project_id(project, environ)):
        prompt += "\n\n" + orch_start.memory_startup_fallback(
            "project" if project else "full", memory_project_id(project, environ),
            env=environ, print_mode=args.print)
    if last_line:
        prompt += "\n\n" + last_line

    try:
        command = agents.interactive_argv(choice["agent"], choice["model"], choice["effort"], prompt)
    except agents.UnsupportedAgent as exc:
        print(f"{parser.prog}: {exc}; nothing was started", file=sys.stderr)
        return 2
    if args.print:
        print(json.dumps({"title": title, "workdir": str(workdir), "argv": command, "prompt": prompt},
                         ensure_ascii=False, indent=2))
        return 0

    try:
        record = state.begin(home, agent=choice["agent"], command=[part for part in command if part != prompt], now=clock(),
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
        result = run(command, cwd=workdir if workdir.is_dir() else None)
    except OSError as exc:
        save(result=state.FAILED, note=str(exc))
        print(f"start: could not start {command[0]}: {exc}", file=sys.stderr)
        return 2
    if result.returncode:
        # The interactive process ran: a non-zero exit may follow real work, so it is not a safe retry.
        save(result=state.UNKNOWN, note=f"{command[0]} exited {result.returncode}")
        print(f"start: {command[0]} exited {result.returncode}; the session may have done work. "
              "Check it before starting again", file=sys.stderr)
        return 1
    saved = save(result=state.STARTED)
    print(f"started {title}", file=sys.stderr)
    return 0 if saved else 1
