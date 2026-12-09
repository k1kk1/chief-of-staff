"""Route ``cos`` commands strictly to the core CLI commands."""
from __future__ import annotations

from collections.abc import Sequence
import sys

MEMORY_VERBS = frozenset({"chat", "learn", "knowledge", "hook", "schedule", "backup"})

USAGE = """usage: cos [command] [args...]

commands:
  start      start the global (~/COS) or project (~/COS/projects/<slug>) orchestrator
  status     read-only overview of config, registered projects, sessions and schedule
  project    project workspaces ~/COS/projects/<slug> (new | list | show)
  task       task records, worktrees and task sessions (new | list | show | start | resume | update | done | clean)
  chat       session log sync, binary-tree view, and stdio MCP server (sync | view | mcp)
  learn      learn from conversation tree and publish project knowledge
  knowledge  manage published knowledge (list | search | add | revoke)
  hook       manage minimal entry and MCP hooks (install | status | uninstall)
  schedule   manage daily macOS launchd backup + chat sync + learn
  backup     create a safe SQLite DB backup

Run `cos <command> --help` for command options. With no command, `cos` runs `cos start`.
Configuration uses source files (~/.cos/config.toml, ~/.cos/memory.toml, ~/COS/projects/<slug>/project.md);
see docs/orchestrator/cos-orchestrator-setup.md."""


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        args = ["start"]
    verb, rest = args[0], args[1:]
    if verb in ("-h", "--help", "help"):
        print(USAGE)
        return 0
    if verb == "start":
        from . import start
        return start.main(rest)
    if verb == "status":
        from cos_orchestrator import status
        return status.main(rest)
    if verb == "project":
        from . import project
        return project.main(rest)
    if verb == "task":
        from . import task
        return task.main(rest)
    if verb in MEMORY_VERBS:
        from cos_memory import cli as memory
        return memory.main([verb, *rest], prog="cos")
    print(f"cos: unknown command {verb!r}", file=sys.stderr)
    return 2
