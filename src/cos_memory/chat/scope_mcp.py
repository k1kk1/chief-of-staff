"""Project-scoped read-only MCP server for COS-managed agent work folders."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import sqlite3
import sys
from typing import Any

from ..cli import BackupError, _open_db, _require_home
from ..config import ConfigError, Paths, load_config, resolve_paths
from ..store.db import PRAGMAS, LockBusy, WriterLock
from ..store.migrate import SCHEMA_VERSION, SchemaError, current_version
from .ingest import _project_for_cwd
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
    """Open the DB for an MCP server without the writer lock when nothing needs to change.

    The lock-free path only reads: it opens the existing file (``mode=rw`` never creates it),
    checks that it is already in WAL mode at the current schema version, and applies only the
    connection-local PRAGMAs (no ``journal_mode`` assignment). Creating the DB, migrating an
    older schema, or switching a non-WAL DB to WAL goes through ``_open_db`` under the writer
    lock (bounded wait), which re-checks the version so a concurrent migration is not repeated.
    """
    if paths.db.exists() and not paths.db.is_symlink():
        conn = sqlite3.connect(paths.db.resolve().as_uri() + "?mode=rw", uri=True,
                               isolation_level=None, timeout=5.0)
        try:
            conn.row_factory = sqlite3.Row
            for pragma in PRAGMAS:
                if "journal_mode" not in pragma:
                    conn.execute(pragma)
            wal = str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower() == "wal"
            version = current_version(conn)
            if version is not None and version > SCHEMA_VERSION:
                raise SchemaError(f"DB の schema_version（{version}）がこのコードの版（{SCHEMA_VERSION}）より新しい")
            if wal and version == SCHEMA_VERSION:
                return conn
        except BaseException:
            conn.close()
            raise
        conn.close()
    with WriterLock(paths.lock, wait=LOCK_WAIT_SECONDS if wait is None else wait):
        return _open_db(paths)


def resolve_cwd_project(cwd: str | Path | None = None, *, paths: Paths | None = None) -> str | None:
    """Resolve a unique registered project ID from cwd using ingest._project_for_cwd (fail-closed)."""
    if cwd is None:
        try:
            target_cwd = os.getcwd()
        except OSError:
            return None
    else:
        target_cwd = str(cwd)
    if not target_cwd or not os.path.isabs(target_cwd):
        return None
    target_paths = paths or resolve_paths()
    if not target_paths.config.is_file():
        return None
    cfg = load_config(target_paths.config, require_projects=False)
    return _project_for_cwd(target_cwd, cfg.projects)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Serve scoped COS Memory MCP tools over stdio. "
            "With --scope cwd, resolves the project from runtime cwd via memory.toml [[projects]] "
            "(fail-closed empty scope when unmatched or ambiguous; stdio MCP inherits session cwd in "
            "Claude Code, Pi, and Codex sessions, while Codex out-of-session probes use CODEX_HOME "
            "and safely receive empty results)."
        )
    )
    parser.add_argument(
        "--scope",
        choices=("full", "project", "cwd"),
        required=True,
        help="full, explicit project, or runtime cwd project resolution (fail-closed)",
    )
    parser.add_argument("--project", help="registered project slug (required for project scope)")
    parser.add_argument("--cwd", help="working directory override for cwd scope (defaults to runtime cwd)")
    args = parser.parse_args(argv)
    if args.scope == "project" and (not args.project or not _PROJECT.fullmatch(args.project)):
        parser.error("project scope requires a valid --project slug")
    if args.scope != "project" and args.project is not None:
        parser.error("--project is only valid with project scope")
    if args.scope != "cwd" and args.cwd is not None:
        parser.error("--cwd is only valid with cwd scope")

    paths = resolve_paths()
    try:
        _require_home(paths)
        if args.scope == "cwd":
            resolved_project = resolve_cwd_project(args.cwd, paths=paths)
            if resolved_project is None:
                serve(MemoryMCP(None, own_log="", scope="empty", project=None))  # type: ignore[arg-type]
                return 0
            conn = open_mcp_db(paths)
            server = _LockedServer(
                MemoryMCP(conn, own_log="", scope="project", project=resolved_project),
                paths.lock,
            )
        else:
            conn = open_mcp_db(paths)
            server = _LockedServer(
                MemoryMCP(conn, own_log="", scope=args.scope,
                          project=args.project if args.scope == "project" else None),
                paths.lock,
            )
        try:
            serve(server)  # type: ignore[arg-type]
        finally:
            conn.close()
    except (OSError, ValueError, RuntimeError, sqlite3.Error, LockBusy, SchemaError, ConfigError, BackupError) as exc:
        print(f"cos memory scoped MCP: failed: {type(exc).__name__}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
