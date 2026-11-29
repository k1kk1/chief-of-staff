"""Collect a Pi return, then record the manager's separate Done when verdict."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

from .task_workspace import collect_pi_return, verify_return


def main(argv: list[str] | None = None, *, prog_prefix: str = "cos_orchestrator ") -> int:
    command = (argv or sys.argv[1:] or ["collect"])[0]
    replacement = ("~/.cos/tasks/<task>/returns/ の返却ファイルを読む" if command == "collect"
                   else "task-brief の完了条件と返却を照合する")
    print(f"{prog_prefix}{command}: 廃止。代わりは {replacement}。旧処理は実行しない", file=sys.stderr)
    return 2


def _legacy_main(argv: list[str] | None = None, *, prog_prefix: str = "cos_orchestrator ") -> int:
    parser = argparse.ArgumentParser(prog=f"{prog_prefix}collect|verify",
                                     description="Record a Pi return and manager verification")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("collect", "verify"):
        command = commands.add_parser(name, prog=f"{prog_prefix}{name}")
        command.add_argument("--workspace", type=Path, required=True)
        command.add_argument("--session", required=True)
        if name == "verify":
            command.add_argument("--done-when-met", choices=("yes", "no"), required=True)
            command.add_argument("--evidence", action="append", required=True)
    args = parser.parse_args(argv)
    workspace = args.workspace
    if (not workspace.is_absolute() or workspace.is_symlink()
            or (workspace / "task").is_symlink()
            or (workspace / "task" / "index.yaml").is_symlink()
            or not (workspace / "task" / "index.yaml").is_file()):
        parser.error("workspace must be an existing absolute task with non-symlink metadata")
    try:
        if args.command == "collect":
            result = collect_pi_return(workspace, args.session)
        else:
            result = verify_return(workspace, args.session,
                                   done_when_met=args.done_when_met == "yes", evidence=args.evidence)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
