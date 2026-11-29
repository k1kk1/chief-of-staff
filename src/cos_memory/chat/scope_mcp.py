"""Project-scoped read-only MCP server for COS-managed agent work folders."""
from __future__ import annotations

import argparse
import re
import sqlite3
import sys
from typing import Any

from ..cli import _open_db, _require_home
from ..config import resolve_paths
from ..store.db import WriterLock
from .mcp import MemoryMCP, serve

_PROJECT = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}\Z")


class _LockedServer:
    """Take the Memory writer lock only while serving one request, not for the process lifetime."""

    def __init__(self, server: MemoryMCP, lock_path):
        self.server = server
        self.lock_path = lock_path

    def handle(self, request: dict[str, Any]):
        with WriterLock(self.lock_path):
            return self.server.handle(request)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Serve scoped COS Memory MCP tools over stdio")
    parser.add_argument("--scope", choices=("full", "project"), required=True)
    parser.add_argument("--project", help="registered project slug (required for project scope)")
    args = parser.parse_args(argv)
    if args.scope == "project" and (not args.project or not _PROJECT.fullmatch(args.project)):
        parser.error("project scope requires a valid --project slug")
    if args.scope == "full" and args.project is not None:
        parser.error("--project is only valid with project scope")

    paths = resolve_paths()
    try:
        _require_home(paths)
        with WriterLock(paths.lock):
            conn = _open_db(paths)
        server = _LockedServer(MemoryMCP(conn, own_log="", scope=args.scope,
                                         project=args.project if args.scope == "project" else None), paths.lock)
        try:
            serve(server)  # type: ignore[arg-type]
        finally:
            conn.close()
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        print(f"cos memory scoped MCP: failed: {type(exc).__name__}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
