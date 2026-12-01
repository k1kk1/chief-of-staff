"""Route ``cos`` commands to their existing CLI implementations."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys
from collections.abc import Sequence


MEMORY_VERBS = frozenset({
    "init", "project", "discover", "ingest", "run", "triage", "learn", "chat",
    "skills", "knowledge", "ct", "hook", "backup", "schedule",
    "status", "judge-reject", "replay",
})
RETIRED = {
    "delegate": "task-brief スキル＋パックの起動ルールで依頼・起動する",
    "collect": "~/.cos/tasks/<task>/returns/ の返却ファイルを読む",
    "verify": "task-brief の完了条件と返却を照合する",
    "launch": "cos hook install codex",
    "hint": "代替手順はありません",
}


USAGE = """usage: cos [command] [args...]

commands:
  start | restart | setup | status
  """ + " | ".join(sorted(MEMORY_VERBS - {"status"})) + """

Run `cos <command> --help` for command options. With no command, cos starts the orchestrator of the
current directory's project. Before setup is done, cos and cos start run `cos setup` (on a terminal) and
then start. A folder is registered when cos runs in it; `cos project list` and `cos project remove <slug>`
undo a wrong one. `cos status` shows the overview; `cos status --ingest` is Memory's ingest status."""


def _split_passthrough(rest: list[str]) -> tuple[list[str], str, list[str]]:
    if "--" not in rest:
        return rest, "", []
    index = rest.index("--")
    return rest[:index], "--", rest[index + 1:]


def _setup_gaps() -> list[tuple[str, str]]:
    import os
    from cos_orchestrator import config, status
    return status.setup_gaps(config.cos_home(), os.environ)


def _first_setup_rules_choice(rest: list[str]) -> list[str]:
    """Forward consent only when the selected launch scope is global.

    A project launch's choice applies to its separate workspace, not COS_HOME.
    This routing is read-only; actual registration remains the start command's job.
    """
    from cos_orchestrator import config, projects
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument('--rules-choice', choices=('replace', 'append'))
    parser.add_argument('--project')
    parser.add_argument('--global', dest='global_', action='store_true')
    parser.add_argument('--register', action='store_true')
    args, _ = parser.parse_known_args(rest)
    if not args.rules_choice or args.project or args.register:
        return []
    if args.global_:
        return ['--rules-choice', args.rules_choice]
    home = config.cos_home()
    cwd = Path.cwd()
    kind, _ = projects.find_for_path(home, cwd)
    if kind == 'project':
        return []
    if kind == 'unregistered':
        root = projects.registration_root(cwd)
        if not (projects.removal_marker(home, root).exists() or projects.not_registrable(home, cwd)
                or projects.not_registrable(home, root)):
            return []
    return ['--rules-choice', args.rules_choice]


def first_run(rest: list[str], *, restart: bool = False) -> int:
    """`cos` and `cos start`: start with the setup defaults; before setup is done, `cos setup` asks first.

    Without a terminal (or with --print) an unfinished setup stops with guidance and writes nothing.
    """
    from cos_orchestrator import status
    from . import setup, start
    prog = "cos restart" if restart else "cos start"
    gaps = _setup_gaps()
    if gaps:
        if not sys.stdin.isatty() or "--print" in rest or any(fix != "cos setup" for _, fix in gaps):
            print(status.setup_guidance(gaps, prog), file=sys.stderr)
            return 2
        print("cos: 初回の設定（cos setup）から始める。終わったら続けて起動する")
        code = setup.main(_first_setup_rules_choice(rest))
        if code:
            return code
        gaps = _setup_gaps()
        if gaps:
            print(status.setup_guidance(gaps, prog), file=sys.stderr)
            return 2
    return start.main(rest, restart=restart)


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        args = ["start"]
    verb, rest = args[0], args[1:]
    if verb in ("-h", "--help", "help"):
        print(USAGE)
        return 0
    # Help belongs to the selected command's parser, not the top-level usage.
    command_help = bool(rest and rest[-1] in ("-h", "--help"))
    if verb == "setup":
        from . import setup
        return setup.main(rest, prog="cos setup") if command_help else setup.main(rest)
    if verb in RETIRED:
        print(f"cos {verb}: 廃止。代わりは {RETIRED[verb]}。旧処理は実行しない", file=sys.stderr)
        return 2
    if verb in ("start", "restart"):
        if command_help:
            from . import start
            return start.main(rest, restart=verb == "restart")
        return first_run(rest, restart=verb == "restart")
    if verb == "project" and not (rest and rest[0] in ("add", "merge", "access")):  # COS-019: list・remove
        from . import project
        return project.main(rest)
    if verb == "status" and (not rest or rest[0] in ("-h", "--help")):
        from cos_orchestrator import status
        return status.main(rest)
    if verb == "status" and rest[0] == "--ingest":  # Memory's ingest status; other options also reach it
        rest = rest[1:]
    if verb in MEMORY_VERBS:
        mapped_reject = verb == "knowledge" and bool(rest) and rest[0] == "reject"
        if mapped_reject:
            rest = ["judge-reject", *rest[1:]]
        from cos_memory import cli as memory
        memory_args = rest if mapped_reject else [verb, *rest]
        command_names = {"judge-reject": "knowledge reject"} if mapped_reject else None
        if mapped_reject and command_help:
            return memory.main(memory_args, prog="cos", command_names=command_names)
        return memory.main(memory_args, prog="cos")
    print(f"cos: unknown command {verb!r}", file=sys.stderr)
    return 2
