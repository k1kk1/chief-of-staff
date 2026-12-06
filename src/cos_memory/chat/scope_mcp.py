"""Project-scoped read-only MCP server for COS-managed agent work folders."""
from __future__ import annotations

import argparse
import re
import sqlite3
import sys
from typing import Any

from ..cli import _open_db, _require_home
from ..config import Paths, resolve_paths
from ..store.db import LockBusy, WriterLock, connect
from ..store.migrate import SCHEMA_VERSION, SchemaError, current_version
from .mcp import MemoryMCP, serve

_PROJECT = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}\Z")


# Bounded wait for the Memory writer lock. A hook `cos chat sync` holds it for about its
# 2-second budget; waiting a little instead of failing on the first LOCK_NB miss keeps the
# MCP stdio session alive. Long holders (learn) still end in a per-request busy error.
LOCK_WAIT_SECONDS = 10.0
_BUSY_TEXT = "cos memory is busy (another cos process holds the lock); retry later"


class _LockedServer:
    """Take the Memory writer lock only while serving one tool call, not for the process lifetime.

    initialize / tools/list / notifications never touch the DB, so they answer without the lock
    (an agent's version-negotiation probe or a concurrent sync cannot make them fail). A tool
    call that still cannot get the lock after LOCK_WAIT_SECONDS returns an MCP tool error
    instead of raising out of the stdio loop and dropping the connection.
    """

    def __init__(self, server: MemoryMCP, lock_path, *, wait: float | None = None):
        self.server = server
        self.lock_path = lock_path
        self.wait = LOCK_WAIT_SECONDS if wait is None else wait

    def handle(self, request: dict[str, Any]):
        if not isinstance(request, dict) or request.get("method") != "tools/call":
            return self.server.handle(request)
        try:
            with WriterLock(self.lock_path, wait=self.wait):
                return self.server.handle(request)
        except LockBusy:
            if "id" not in request:
                return None
            return {"jsonrpc": "2.0", "id": request.get("id"),
                    "result": {"isError": True, "content": [{"type": "text", "text": _BUSY_TEXT}]}}


def open_mcp_db(paths: Paths, *, wait: float | None = None) -> sqlite3.Connection:
    """Open the DB for an MCP server without the writer lock when the schema is already current.

    Only creating or migrating the DB needs the lock (bounded wait); in WAL mode the server can
    open and read while a sync or learn holds it.
    """
    if paths.db.exists() and not paths.db.is_symlink():
        conn = connect(paths.db, create=False)
        try:
            version = current_version(conn)
            if version is not None and version > SCHEMA_VERSION:
                raise SchemaError(f"DB の schema_version（{version}）がこのコードの版（{SCHEMA_VERSION}）より新しい")
            if version == SCHEMA_VERSION:
                return conn
        except BaseException:
            conn.close()
            raise
        conn.close()
    with WriterLock(paths.lock, wait=LOCK_WAIT_SECONDS if wait is None else wait):
        return _open_db(paths)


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
        conn = open_mcp_db(paths)
        server = _LockedServer(MemoryMCP(conn, own_log="", scope=args.scope,
                                         project=args.project if args.scope == "project" else None), paths.lock)
        try:
            serve(server)  # type: ignore[arg-type]
        finally:
            conn.close()
    except (OSError, ValueError, RuntimeError, sqlite3.Error, LockBusy, SchemaError) as exc:
        print(f"cos memory scoped MCP: failed: {type(exc).__name__}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
