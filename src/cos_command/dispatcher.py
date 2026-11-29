"""Route ``cos`` commands to their existing CLI implementations."""
from __future__ import annotations

import sys
from collections.abc import Sequence


MEMORY_VERBS = frozenset({
    "init", "project", "discover", "ingest", "run", "triage", "learn", "chat",
    "skills", "knowledge", "ct", "hook", "backup", "schedule",
    "hint", "status", "judge-reject", "replay",
})
ORCHESTRATOR_VERBS = frozenset({"delegate", "collect", "verify"})


USAGE = """usage: cos [command] [args...]

commands:
  start | restart | setup | status
  launch [-- codex args]   start Codex with the project's knowledge (args after -- reach codex)
  delegate | collect | verify
  """ + " | ".join(sorted(MEMORY_VERBS - {"status"})) + """

Run `cos <command> --help` for command options. With no command, cos starts the orchestrator of the
current directory's project. Before setup is done, cos and cos start run `cos setup` (on a terminal) and
then start. `cos status` shows the overview; `cos status --ingest` is Memory's ingest status."""


def _split_passthrough(rest: list[str]) -> tuple[list[str], str, list[str]]:
    if "--" not in rest:
        return rest, "", []
    index = rest.index("--")
    return rest[:index], "--", rest[index + 1:]


def _setup_gaps() -> list[tuple[str, str]]:
    import os
    from cos_orchestrator import config, status
    return status.setup_gaps(config.cos_home(), os.environ)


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
        code = setup.main([])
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
    if verb == "launch":  # everything after "--" reaches codex untouched
        from cos_memory import cli as memory
        before, marker, after = _split_passthrough(rest)
        launch_args = ["start", "codex", *before, *([marker, *after] if marker else [])]
        return memory.main(launch_args, prog="cos launch",
                           command_names={"start": "launch"}) if command_help else memory.main(launch_args, prog="cos")
    if verb in ("start", "restart"):
        if command_help:
            from . import start
            return start.main(rest, restart=verb == "restart")
        return first_run(rest, restart=verb == "restart")
    if verb == "status" and (not rest or rest[0] in ("-h", "--help")):
        from cos_orchestrator import status
        return status.main(rest)
    if verb == "status" and rest[0] == "--ingest":  # Memory's ingest status; other options also reach it
        rest = rest[1:]
    if verb in ORCHESTRATOR_VERBS:
        from cos_orchestrator import __main__ as orchestrator
        return orchestrator.main(args, public=True) if command_help else orchestrator.main(args)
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
