"""`cos start` / `cos`: start the global (~/COS) or project (~/COS/projects/<slug>) orchestrator in this terminal.

`--resume` continues the scope's previous conversation, whose ID is kept in the launch record (conversations.py).
`--attach` / `--release` explicitly register or unregister a conversation (attach.py).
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

from . import agents, attach, conversations, output, state

SETUP_DOC = "docs/orchestrator/cos-orchestrator-setup.md"
EXIT_LOCKED = 3  # same code as cos_memory's EXIT_LOCKED: the scope is already running


def argument_parser(parser_class: type = argparse.ArgumentParser) -> argparse.ArgumentParser:
    parser = parser_class(prog="cos start", allow_abbrev=False, description="全体またはプロジェクトのオーケストレーターを現在のターミナルで起動する。会話 ID は利用者の明示的宣言であり本人認証ではない。同一 OS ユーザーの偽装や登録記録の完全削除は防げない。")
    parser.add_argument("--project", help="対象プロジェクトの slug")
    parser.add_argument("--global", dest="global_", action="store_true", help="全体用を対象にする")
    parser.add_argument("--agent", help="起動するエージェント ID")
    parser.add_argument("--resume", action="store_true",
                        help="同じ範囲の直前の会話を続ける（エージェントは直前と同じ。会話が無ければ警告して新しい会話で起動）")
    parser.add_argument("--model")
    parser.add_argument("--effort")
    parser.add_argument("--prompt-file", metavar="FILE", action="append", help="最初の指示の末尾に足す内容（複数可）")
    parser.add_argument("--print", action="store_true", help="起動せずコマンドと指示を表示する")
    parser.add_argument("--json", action="store_true", help="--print の結果を起動計画（cos.launch-plan/1）の JSON で出す")
    parser.add_argument("--attach", action="store_true", help="会話を明示登録し解除まで保持する（macOS）")
    parser.add_argument("--release", action="store_true", help="登録と一致する会話 ID を明示解除する")
    parser.add_argument("--source", help="会話 ID の名前空間")
    parser.add_argument("--session-id", help="利用者が指定する会話 ID")
    return parser


def parse_arguments(argv: list[str] | None, parser_class: type = argparse.ArgumentParser):
    parser = argument_parser(parser_class)
    args = parser.parse_args(argv)
    if args.json and not args.print:
        parser.error("--json needs --print")
    if args.global_ and args.project is not None:
        parser.error("--global cannot be combined with --project")
    if args.project is not None and not args.project:
        parser.error("--project cannot be empty")
    if args.attach and args.release:
        parser.error("--attach cannot be combined with --release")
    if (args.source is not None or args.session_id is not None) and not (args.attach or args.release):
        parser.error("--source/--session-id need --attach or --release")
    if args.attach or args.release:
        if not (args.global_ or args.project) or not args.source or not args.session_id:
            parser.error("--attach/--release need scope, --source and --session-id")
        if args.model is not None or args.effort is not None or args.agent is not None or args.print \
                or args.prompt_file or args.resume:
            parser.error("--attach/--release cannot use --agent, --model, --effort, --prompt-file, --resume or --print")
    return parser, args


def main(argv: list[str] | None = None, **kw) -> int:
    if output.wants_json(argv):
        return _main_json(list(argv), **kw)
    return _main(argv, **kw)


def _main_json(argv: list[str], **kw) -> int:
    """`cos start --print --json`: one JSON object on stdout, a cos.error/1 one on failure.

    Every failure on the --print path goes through `fail`, which raises a CommandError carrying its code here.
    """
    try:
        return _main(argv, parser_class=output.Parser, **kw)
    except output.CommandError as exc:
        return output.fail(exc, as_json=True, prog="cos start")


def _failer(json_mode: bool) -> Callable[[str, str, int], int]:
    """fail(code, message, exit): a CommandError in JSON mode, else the message on stderr and the exit code."""
    def fail(code: str, message: str, exit_code: int) -> int:
        if json_mode:
            raise output.CommandError(code, message)
        print(message, file=sys.stderr)
        return exit_code
    return fail


def _main(argv: list[str] | None = None, *, env: Mapping[str, str] | None = None,
          clock: Callable[[], datetime] | None = None,
          run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
          cwd: Path | None = None,
          trust_probe: Callable[[Path, str], bool] | None = None,
          sessions: Callable[[], list] | None = None,
          parser_class: type = argparse.ArgumentParser) -> int:
    environ = os.environ if env is None else env
    clock = clock or (lambda: datetime.now(timezone.utc))
    parser, args = parse_arguments(argv, parser_class)
    fail = _failer(parser_class is output.Parser)
    home = agent_config.cos_home(environ)
    workspace = agent_config.cos_workspace(environ)
    if args.attach:
        return attach.register(home=home, workspace=workspace, project=args.project, source=args.source,
                               session_id=args.session_id, clock=clock)
    if args.release:
        return attach.release(home=home, workspace=workspace, project=args.project, source=args.source,
                              session_id=args.session_id, clock=clock)

    cfg_path = home / "config.toml"
    if not cfg_path.is_file():
        return fail("usage", f"{parser.prog}: config file {cfg_path} is missing; create it following {SETUP_DOC}", 2)

    try:
        orchestrator_config = agent_config.load(cfg_path)
    except ValueError as exc:
        return fail("usage", f"{parser.prog}: {exc} (see {SETUP_DOC})", 2)

    try:
        args.extra_prompt = output.read_texts(args.prompt_file)
    except (OSError, UnicodeDecodeError) as exc:
        return fail("usage", f"{parser.prog}: --prompt-file を読めない: {exc}", 2)

    if not (args.project or args.global_):
        args.project = orch_start.route(home, workspace, Path.cwd() if cwd is None else cwd, prog=parser.prog)

    try:
        project = projects.load(workspace, args.project) if args.project else None
    except ValueError as exc:
        registered = (projects.workspace_dir(workspace, args.project) / projects.PROJECT_FILE).exists()
        return fail("usage" if registered else "not_found", f"{parser.prog}: {exc} (see {SETUP_DOC})", 2)
    slug = project.slug if project else None
    launch_scope = "project" if project else "global"
    before = state.last(home, scope=launch_scope, project=slug, ran=True) if args.resume else None
    try:
        choice = launch_choice(orchestrator_config, "orchestrator", agent=args.agent or (before or {}).get("agent"),
                               model=args.model, effort=args.effort,
                               project_ids=[args.project] if args.project else [])
    except ValueError as exc:
        return fail("usage", f"{parser.prog}: {cfg_path}: {exc} (see {SETUP_DOC})", 2)
    try:
        agents.spec(choice["agent"])
    except agents.UnsupportedAgent as exc:
        return fail("unsupported_agent", f"{parser.prog}: {exc}; nothing was started", 2)

    launch = lambda: _launch(parser, args, environ, clock, run, trust_probe, home, workspace, project, choice, fail)
    if args.print:  # --print changes nothing, so it never takes the lock
        return launch()
    # Held from before rule placement until the record is finished: a second start of this scope changes nothing.
    lock = state.ScopeLock(home, scope=launch_scope, project=slug, agent=choice["agent"], now=clock(), timeout=2)
    try:
        lock.__enter__()
    except state.ScopeLocked as exc:
        print(f"{parser.prog}: {exc}; 二重起動のため nothing was started", file=sys.stderr)
        return EXIT_LOCKED
    except OSError as exc:
        print(f"{parser.prog}: could not take the scope lock ({exc}); nothing was started", file=sys.stderr)
        return 1
    try:
        # The durable registration remains active until explicitly released.
        try:
            live = attach.read_registration(home, scope=launch_scope, project=slug)
        except (OSError, ValueError) as exc:
            print(f"{parser.prog}: registration could not be checked ({exc}); nothing was started", file=sys.stderr)
            return 1
        label = f"project {slug}" if slug else "全体"
        if live is not None and live["status"] == "active":
            release_hint = "明示解除が必要" if attach.procinfo.SUPPORTED else "明示解除が必要（この OS では解除未対応）"
            print(f"{parser.prog}: {label}: 登録済み {live['source']}:{live['session_id']}（{release_hint}）; nothing was started",
                  file=sys.stderr)
            return EXIT_LOCKED
        # Advisory only: a resumed session that was never registered holds no lock, but neither can a scan tell
        # it from a worker agent in the same folder, nor see a session whose process is gone for now.
        seen = attach.unaccounted(sessions or attach.default_sessions(), workspace, slug)
        if seen:
            print(f"{parser.prog}: {attach.describe_unaccounted(seen, label)}", file=sys.stderr)
        return launch()
    finally:
        lock.__exit__(None, None, None)


def _continued(parser, args, home: Path, scope: str, slug: str | None, agent: str, environ,
               workdir: Path) -> tuple[dict | None, dict | None, list[dict]]:
    """(record --resume goes on from, the same when its conversation continues, warnings). Read here, under the scope
    lock: the previous orchestrator may have written its record while this start waited for the lock."""
    previous = state.last(home, scope=scope, project=slug, ran=True) if args.resume else None
    if not args.resume or (previous and previous.get("agent") != agent):  # another agent was asked for
        return previous, None, []
    if conversations.can_continue(previous, agent):
        if conversations.exists(agent, previous["conversation_id"], environ, workdir) is not False:
            return previous, previous, []
        reason = f"前回の会話 {previous['conversation_id']} が見つからない"
    else:
        reason = "前回の会話 ID の記録が無い" if previous else "前回の起動の記録が無い"
    print(f"{parser.prog}: 注意: {reason}ため 新しい会話で起動する", file=sys.stderr)
    return previous, None, [{"code": "conversation_missing", "agent": agent,
                             "conversation_id": (previous or {}).get("conversation_id"),
                             "hint": f"{reason}ため新しい会話で起動する"}]


def _launch(parser, args, environ, clock, run, trust_probe, home: Path, workspace: Path,
            project, choice: dict, fail) -> int:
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
            return fail("io", f"{parser.prog}: {exc}; nothing was started", 1)

    if not args.print:
        try:
            repaired = projects.relink_all(workspace, home)  # every workspace, whichever scope starts
            if project:
                projects.prepare_workspace(workspace, project, home)
            else:
                projects.place_rules(workspace, home)
        except (OSError, ValueError) as exc:
            print(f"start: {exc}; nothing was started", file=sys.stderr)
            return 1
        for fixed in repaired:
            if fixed.error:
                print(f"start: 注意: 製品ルール {fixed.path} を張り直せなかった（{fixed.error}）", file=sys.stderr)
            elif fixed.previous != "missing":
                kept = f"（元の内容は {fixed.backup} に控えた）" if fixed.backup else ""
                print(f"start: 製品ルール {fixed.path} をリンクに張り直した{kept}", file=sys.stderr)
    try:
        memory_status = managed_memory_config(
            workdir, choice["agent"], project=slug, memory_project=memory_project_id(project, environ),
            install=not args.print, env=environ, probe_trust=not args.print, trust_probe=trust_probe)
    except orch_start.MemoryScopeError as exc:
        return fail("io", f"{parser.prog}: {exc}; nothing was started", 1)
    except (OSError, ValueError) as exc:
        if project:
            return fail("io", f"{parser.prog}: Memory 設定を確認できない ({exc}); nothing was started", 1)
        memory_status = MemoryEntryStatus()
        if not args.print:
            print(f"start: project memory settings were not installed ({type(exc).__name__}); "
                  "entry is unconfirmed", file=sys.stderr)
    if memory_status.trust_pending:
        print(f"{parser.prog}: {codex_trust_guidance(print_mode=args.print)}", file=sys.stderr)

    resumed_from, continued, warnings = _continued(parser, args, home, launch_scope, slug, choice["agent"], environ, workdir)
    conversation, source = conversations.identify(choice["agent"], continued)
    title, workdir, prompt = orch_start.target(
        home, workspace, project, environ,
        managed_entry=memory_status.enabled,
        trust_pending=memory_status.trust_pending,
        print_mode=args.print, agent=choice["agent"],
    )
    if continued:  # the conversation already has the rules and the memory entry
        prompt = orch_start.resumed_prompt(project)
    elif choice["agent"] == "codex" and not memory_status.enabled and (not project or memory_project_id(project, environ)):
        prompt += "\n\n" + orch_start.memory_startup_fallback(
            "project" if project else "full", memory_project_id(project, environ),
            env=environ, print_mode=args.print)
    if last_line and not continued:
        prompt += "\n\n" + last_line
    for text in args.extra_prompt:
        prompt += "\n\n" + text.rstrip()

    try:
        command = agents.session_argv(choice["agent"], choice["model"], choice["effort"], prompt,
                                      conversation=conversation, resume=continued is not None).argv
    except agents.UnsupportedAgent as exc:
        return fail("unsupported_agent", f"{parser.prog}: {exc}; nothing was started", 2)
    if args.print and args.json:
        held = state.active_lock(home, scope=launch_scope, project=slug)
        return output.emit("cos.launch-plan/1", {
            "title": title, "argv": command, "cwd": str(workdir), "env": {}, "prompt": prompt,
            "lock": state.lock_path(home, scope=launch_scope, project=slug).name,
            # --print never takes the lock: held tells the caller that a start now would exit 3.
            "lock_state": ({"held": False} if held is None else
                           {"held": True, **{key: held.get(key) for key in ("pid", "agent", "started_at")}}),
            "resume": ({"from": (resumed_from or {}).get("started_at"), "conversation": continued is not None}
                       if args.resume else None),
            "warnings": warnings, "supported_agents": list(agents.REGISTRY),
            # What state.begin would write to ~/.cos/state/launches/ (started_at is set at launch).
            "record": {"schema_version": 1, "agent": choice["agent"],
                       "command": [part for part in command if part != prompt], "result": state.STARTING,
                       "scope": launch_scope, **({"project": slug} if slug else {}),
                       "conversation_id": conversation, "conversation_source": source},
        }, as_json=True)
    if args.print:
        print(json.dumps({"title": title, "workdir": str(workdir), "argv": command, "prompt": prompt},
                         ensure_ascii=False, indent=2))
        return 0

    try:
        record = state.begin(home, agent=choice["agent"], command=[part for part in command if part != prompt], now=clock(),
                             scope=launch_scope, project=slug, conversation_id=conversation, conversation_source=source)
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

    since = clock()
    try:
        result = run(command, cwd=workdir if workdir.is_dir() else None)
    except OSError as exc:
        save(result=state.FAILED, note=str(exc))
        print(f"start: could not start {command[0]}: {exc}", file=sys.stderr)
        return 2
    matched = {}
    if choice["agent"] == "codex" and not continued:
        found = conversations.match_codex(environ, workdir, since, clock(), set())
        matched = {"conversation_id": found, "conversation_source": "matched"} if found else {}
    if result.returncode:
        # The interactive process ran: a non-zero exit may follow real work, so it is not a safe retry.
        save(result=state.UNKNOWN, note=f"{command[0]} exited {result.returncode}", **matched)
        print(f"start: {command[0]} exited {result.returncode}; the session may have done work. "
              "Check it before starting again", file=sys.stderr)
        return 1
    saved = save(result=state.STARTED, **matched)
    print(f"started {title}", file=sys.stderr)
    return 0 if saved else 1
