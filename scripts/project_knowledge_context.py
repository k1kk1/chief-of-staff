#!/usr/bin/env python3
"""Print current project-scoped published knowledge from an explicitly selected DB.

Evidence output contains provenance references only; referenced evidence existence
and content are not independently verified by this command.
"""
from __future__ import annotations

import argparse
import os
import re
import sqlite3
import sys
from pathlib import Path
from urllib.parse import quote

from ai_companion.distribute import generate

_COMPONENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")


def reject_symlink_components(path: Path) -> None:
    absolute = Path(os.path.abspath(path))
    current = Path(absolute.anchor)
    for part in absolute.parts[1:]:
        current /= part
        if current.is_symlink():
            raise ValueError("database path contains symlink component")


def render(database: Path, project_id: str) -> dict[str, bytes]:
    if not _COMPONENT.fullmatch(project_id) or project_id in {".", "..", "global"}:
        raise ValueError("invalid project id")
    reject_symlink_components(database)
    if not database.is_file():
        raise ValueError("database must be an existing regular file")
    uri = "file:" + quote(str(database.resolve()), safe="/:") + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    try:
        project = conn.execute("SELECT project_id, scope FROM projects WHERE project_id=?", (project_id,)).fetchone()
        if project is None or project["scope"] != "project":
            raise ValueError("project does not exist as a project-scoped project in selected DB")
        return generate(conn, project_id, include_evidence=True, max_context_chars=None)
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Print current project-scoped published knowledge from an explicitly selected DB.",
        epilog="Evidence is provenance reference data only; referenced evidence existence and content are not independently verified.",
    )
    parser.add_argument("--database", required=True, type=Path, help="explicit existing knowledge SQLite database (opened read-only)")
    parser.add_argument("--project", required=True, help="project identifier; global is forbidden")
    args = parser.parse_args()
    try:
        files = render(args.database, args.project)
        sys.stdout.write(files["CONTEXT.md"].decode("utf-8"))
        sys.stdout.write("\n## 出所参照（存在・内容の独立検証なし）\n")
        sys.stdout.write("以下は保存された provenance の参照情報です。参照先の証拠の実在性・内容はこのコマンドで独立検証していません。\n\n")
        sys.stdout.write(files["evidence.json"].decode("utf-8"))
        for name in sorted(files):
            if name.startswith("skills/"):
                sys.stdout.write(f"\n## {name}\n")
                sys.stdout.write(files[name].decode("utf-8"))
    except (OSError, ValueError, sqlite3.Error, KeyError, TypeError, UnicodeError) as exc:
        print(f"project knowledge rejected: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
