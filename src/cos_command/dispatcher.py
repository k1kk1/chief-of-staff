"""Route ``cos`` commands to their existing CLI implementations."""
from __future__ import annotations

import sys
from collections.abc import Sequence


MEMORY_VERBS = frozenset({
    "init", "project", "discover", "ingest", "run", "triage", "learn",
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
current directory's project. `cos status` shows the overview; `cos status --ingest` is Memory's ingest status."""


def _split_passthrough(rest: list[str]) -> tuple[list[str], str, list[str]]:
    if "--" not in rest:
        return rest, "", []
    index = rest.index("--")
    return rest[:index], "--", rest[index + 1:]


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
                           command_names={"start": "launch"}) if command_help else memory.main(launch_args)
    if verb in ("start", "restart"):
        from . import start
        return start.main(rest, restart=verb == "restart")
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
        if mapped_reject and command_help:
            return memory.main(memory_args, prog="cos", command_names={"judge-reject": "knowledge reject"})
        return memory.main(memory_args, prog="cos") if command_help else memory.main(memory_args)
    print(f"cos: unknown command {verb!r}", file=sys.stderr)
    return 2
