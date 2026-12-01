"""`cos setup`: orchestrator config, then Memory init, then (interactive) each function's LLM and projects.

Each stage is idempotent: an existing COS config is kept (never replaced; --force is not offered here), the
shared rules (~/.cos/AGENTS.md, skills) are placed only where missing, Memory init keeps its config, key and DB,
and every registered project is allowed once in Memory's [[projects]]. On an existing config, --<function>-agent/-model/-effort rewrite
only that [functions.<name>] table (the fix lines of `cos status`). The questions follow `cos status`:
each function's LLM, then project registration. A failed stage stops the run and names itself, so running
`cos setup` again continues from there. PATH placement is not done (location undecided, design §12).
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys

from cos_command import functions as function_choice
from cos_orchestrator import config as agent_config
from cos_orchestrator import projects


def _migrate_legacy_memory() -> None:
    """Move the default legacy Memory home only after creating and verifying a backup."""
    if os.environ.get("COS_MEMORY_HOME") or os.environ.get("AI_COMPANION_HOME"):
        print("setup: Memory migration skipped (explicit COS_MEMORY_HOME/AI_COMPANION_HOME remains active; no environment settings changed)")
        return  # Explicit Memory routing remains compatible and is not rewritten here.
    old_home = Path.home() / ".cos-memory"
    home = Path.home() / ".cos"
    if not old_home.exists() and not old_home.is_symlink():
        return
    target = home / "cos.sqlite3"
    if target.exists():
        import sqlite3
        try:
            conn = sqlite3.connect(target.resolve().as_uri() + "?mode=ro", uri=True)
            try:
                complete = conn.execute("SELECT value FROM meta WHERE key='memory_v2_migration'").fetchone()
            finally:
                conn.close()
        except sqlite3.Error as exc:
            raise RuntimeError(f"既存 {target} を移行DBとして確認できない: {type(exc).__name__}") from None
        if complete and complete[0] == "1":
            if home.is_symlink() or target.is_symlink():
                raise RuntimeError("v2 database/home is still a symlink; refusing setup until it is a normal directory and file")
            return
        raise RuntimeError(f"既存DBが未移行のため自動上書きしない: {target}")
    from cos_memory.migration_v2 import activate_staged_migration, prepare_migration
    from cos_memory.store.db import WriterLock
    # Hold the same non-blocking lock as Memory writers through staging and cutover.
    with WriterLock(old_home / "lock"):
        staged = prepare_migration(legacy_home=old_home, destination=home)
        activate_staged_migration(staged)


def _stage_failed(name: str, code: int) -> int:
    sys.stdout.flush()  # the finished stages' stdout first, so the failure is the last line
    print(f"setup: stage '{name}' failed (exit {code}); fix it and run `cos setup` again "
          "(finished stages are kept)", file=sys.stderr)
    return code if isinstance(code, int) and code else 1


def main(argv: list[str] | None = None, *, prog: str = "cos setup") -> int:
    try:
        return _main(argv, prog=prog)
    except EOFError:  # the questions met the end of input (e.g. Ctrl-D or a closed pipe)
        sys.stdout.flush()
        print("\nsetup: 入力が終わったため中断した。終わった段階は保持される（続きは `cos setup` か "
              "`cos setup --yes`）", file=sys.stderr)
        return 1


def _main(argv: list[str] | None, *, prog: str) -> int:
    parser = argparse.ArgumentParser(prog=prog,
                                     description="Create the COS config (kept if present) and initialise Memory")
    parser.add_argument("--agent", help="default agent ID")
    parser.add_argument("--model", help="model for the default agent")
    parser.add_argument("--effort", help="reasoning effort for the default agent (needs a model)")
    parser.add_argument("--common-agent", help="agent for every function that can run it ([functions.default])")
    for name in function_choice.FUNCTIONS:
        flag = name.replace("_", "-")
        for key in ("agent", "model", "effort"):
            parser.add_argument(f"--{flag}-{key}", dest=f"{name}_{key}", help=f"{key} for the {name} function")
    parser.add_argument("--config", type=Path, help="config path (default: $COS_HOME/config.toml)")
    parser.add_argument("--register", action="store_true",
                        help="register the current folder as a project (COS and Memory) without asking")
    parser.add_argument("--slug", help="project slug for --register (default: the folder name)")
    parser.add_argument("--yes", action="store_true", help="do not ask; use flags and defaults")
    parser.add_argument("--rules-choice", choices=("replace", "append"), help="explicit choice for existing global AGENTS.md")
    parser.add_argument("--hook-agent", choices=("claude", "codex", "pi"),
                        help="opt in to installing a normal-session hook after setup")
    parser.add_argument("--hook-project-dir", type=Path,
                        help="install the hook in this project's settings instead of the global settings")
    args = parser.parse_args(argv)
    if args.hook_project_dir and not args.hook_agent:
        parser.error("--hook-project-dir requires --hook-agent")
    if args.hook_agent == "codex":
        print("setup: Codex hooks are unsupported until the provider schema is verified", file=sys.stderr)
        return 2

    home = agent_config.cos_home()
    new_home = not home.exists() and not home.is_symlink()
    path = args.config or agent_config.config_path()
    interactive = not args.yes and sys.stdin.isatty()
    changes = {name: {key: getattr(args, f"{name}_{key}") for key in ("agent", "model", "effort")
                      if getattr(args, f"{name}_{key}")} for name in function_choice.FUNCTIONS}
    changes = {name: entry for name, entry in changes.items() if entry}
    if path.exists():
        print(f"setup: config kept {path}")
        if changes:
            from cos_orchestrator import setup as orchestrator_setup
            try:
                orchestrator_setup.update_functions(path, changes)
            except (OSError, ValueError) as exc:
                print(f"setup: {path} was not changed: {exc}", file=sys.stderr)
                return _stage_failed("functions", 2)
            print(f"setup: updated {', '.join(f'[functions.{name}]' for name in changes)} in {path}")
    else:
        from cos_orchestrator import setup as orchestrator_setup
        forwarded = ["--config", str(path)]
        for flag in ("agent", "model", "effort"):
            if getattr(args, flag):
                forwarded += [f"--{flag}", getattr(args, flag)]
        if args.common_agent:
            forwarded += ["--common-agent", args.common_agent]
        for name in function_choice.FUNCTIONS:
            for key in ("agent", "model", "effort"):
                if getattr(args, f"{name}_{key}"):
                    forwarded += [f"--{name.replace('_', '-')}-{key}", getattr(args, f"{name}_{key}")]
        if args.yes:
            forwarded.append("--yes")
        try:
            code = orchestrator_setup.main(forwarded)
        except SystemExit as exc:  # the legacy parser exits on invalid input
            code = exc.code if isinstance(exc.code, int) else 1
        if code:
            return _stage_failed("config", code)

    try:
        _migrate_legacy_memory()
    except Exception as exc:  # migration primitives always preserve the source on failure
        print(f"setup: Memory migration failed safely: {type(exc).__name__}: {exc}", file=sys.stderr)
        return _stage_failed("memory-migration", 1)
    try:
        placed = projects.place_rules(home, new_home=new_home, choice=args.rules_choice, interactive=interactive)
    except (OSError, ValueError) as exc:
        print(f"setup: could not place the shared rules in {home}: {exc}", file=sys.stderr)
        return _stage_failed("rules", 1)
    if placed:
        print(f"setup: placed {', '.join(placed)} in {home}")

    from cos_memory import cli as memory
    sys.stdout.flush()
    code = memory.main(["init"])
    if code:
        return _stage_failed("memory-init", code)
    if args.register:
        code = register_here(home, Path.cwd(), args.slug)
        if code:
            return code
    for project in projects.registered(home):
        print(f"setup: {project.slug}: {projects.sync_memory(project)}")
    if args.hook_agent:
        hook_args = ["hook", "install", args.hook_agent]
        if args.hook_agent == "claude":
            hook_args.append("--session")
        if args.hook_project_dir:
            hook_args += ["--project-dir", str(args.hook_project_dir)]
        code = memory.main(hook_args)
        if code:
            return _stage_failed("hook-install", code)
    if interactive:
        code = ask_functions(path, input) or (0 if args.register else ask_project(home, Path.cwd(), input))
        if code:
            return code
    print("setup: done（確認は cos status）")
    return 0


def ask_functions(path: Path, ask) -> int:
    """Same order as `cos status`: show each function's LLM and where it is set; Enter keeps it."""
    from cos_orchestrator import setup as orchestrator_setup
    from cos_orchestrator import status
    data = status.collect(agent_config.cos_home(), os.environ, status.Probes(
        sessions=lambda: None, installed=lambda: None, schedule=lambda env: []))
    print("\n1. 機能ごとの LLM（Enter で変更なし）")
    changes = {}
    for row in data["rows"]:
        now = "未設定" if row.unset or not row.agent else f"{status._llm(row)} ← {row.source}"
        allowed = "|".join(sorted(function_choice.AGENTS_BY_FUNCTION[row.function]))
        agent = ask(f"  {status.LABELS[row.function]}: {now}\n    agent <{allowed}>: ").strip()
        if not agent:
            continue
        entry = {"agent": agent}
        model = ask("    model（Enter でエージェントの既定）: ").strip()
        if model:
            entry["model"] = model
        changes[row.function] = entry
    if changes:
        try:
            orchestrator_setup.update_functions(path, changes)
        except (OSError, ValueError) as exc:
            print(f"setup: {path} was not changed: {exc}", file=sys.stderr)
            return _stage_failed("functions", 2)
        print(f"setup: updated {', '.join(f'[functions.{name}]' for name in changes)}")
    return 0


def register_here(home: Path, cwd: Path, slug: str | None) -> int:
    """`--register`: the current folder's root, unless it already belongs to a project or the COS home."""
    kind, project = projects.find_for_path(home, cwd)
    if kind == "project":
        print(f"setup: {cwd} is already registered as {project.slug}")
        return 0
    if kind == "global":
        print(f"setup: {cwd} is inside {home}; run --register in the project folder", file=sys.stderr)
        return _stage_failed("project", 2)
    try:
        project, notes = projects.adopt(home, cwd, slug, note="cos setup で登録")
    except (OSError, ValueError) as exc:
        print(f"setup: {exc}", file=sys.stderr)
        return _stage_failed("project", 2)
    print(f"setup: registered {project.registration}（取り消し: cos project remove {project.slug}）")
    for note in notes[1:-1]:  # the [[projects]] result is printed with the other registrations
        print(f"setup: {project.slug}: {note}")
    return 0


def ask_project(home: Path, cwd: Path, ask) -> int:
    """Then projects: list them and offer to register the current folder when it is not registered."""
    print("\n2. プロジェクト登録")
    for project in projects.registered(home):
        print(f"  {project.slug}  {project.root}")
    kind, _ = projects.find_for_path(home, cwd)
    if kind != "unregistered":
        print("  今のフォルダは登録済みか ~/.cos の中")
        return 0
    root = projects.registration_root(cwd)
    slug = projects.suggest_slug(root)
    answer = ask(f"  今のフォルダ（ルート {root}）を登録する？ slug を入力（Enter で {slug}、n でしない）: ").strip()
    if answer.lower() == "n":
        return 0
    try:
        project, notes = projects.adopt(home, cwd, answer or slug, note="cos setup で登録")
    except (OSError, ValueError) as exc:
        print(f"setup: {exc}", file=sys.stderr)
        return _stage_failed("project", 2)
    print(f"setup: registered {project.registration}（取り消し: cos project remove {project.slug}）")
    for note in notes[1:]:
        print(f"setup: {project.slug}: {note}")
    return 0
