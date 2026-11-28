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
  start | restart | setup | launch [-- codex args]
  delegate | collect | verify
  """ + " | ".join(sorted(MEMORY_VERBS)) + """

Run `cos <command> --help` for command options. With no command, cos starts."""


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
    if verb == "setup":
        from . import setup
        return setup.main(rest)
    if verb == "launch":  # everything after "--" reaches codex untouched
        from cos_memory import cli as memory
        before, marker, after = _split_passthrough(rest)
        return memory.main(["start", "codex", *before, *([marker, *after] if marker else [])])
    if verb in ("start", "restart"):
        from . import start
        return start.main(rest, restart=verb == "restart")
    if verb in ORCHESTRATOR_VERBS:
        from cos_orchestrator import __main__ as orchestrator
        return orchestrator.main(args)
    if verb in MEMORY_VERBS:
        mapped_reject = verb == "knowledge" and bool(rest) and rest[0] == "reject"
        if mapped_reject:
            rest = ["judge-reject", *rest[1:]]
        from cos_memory import cli as memory
        return memory.main(rest if mapped_reject else [verb, *rest])
    print(f"cos: unknown command {verb!r}", file=sys.stderr)
    return 2
