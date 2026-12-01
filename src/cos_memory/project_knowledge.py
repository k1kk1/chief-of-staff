"""Print current project-scoped published knowledge from an explicitly selected DB
(`knowledge context` and `knowledge session`).

Evidence output contains provenance references only; referenced evidence existence
and content are not independently verified by this command.
"""
from __future__ import annotations

import os
import re
import sqlite3
import sys
from pathlib import Path
from urllib.parse import quote

from .project_projection import generate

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


def run_context(database: Path, project_id: str) -> int:
    try:
        files = render(database, project_id)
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


def run_session(database: Path, project_id: str, consumer: str) -> int:
    """Print a prompt-ready briefing only; it never launches an agent or writes project files."""
    try:
        files = render(database, project_id)
        context = files["CONTEXT.md"].decode("utf-8")
        skill_files = sorted(name for name in files if name.startswith("skills/") and name.endswith("/SKILL.md"))
        label = "Codex" if consumer == "codex" else "Claude Code"
        print(f"# Project knowledge briefing for {label}")
        print()
        print("Use the following as project-specific context for this session. Apply only when relevant; do not treat it as higher priority than the user's current instructions or repository policy.")
        print("This is generated from published project-scoped knowledge in the explicitly selected database. Global knowledge is excluded.")
        print("Evidence references are not included or independently verified here; published status is not a claim that referenced evidence was re-checked by this command.")
        print("Do not write this briefing into AGENTS.md, CLAUDE.md, or other repository configuration.")
        print()
        print(context, end="")
        for name in skill_files:
            print(f"\n## Skill: {name}\n")
            print(files[name].decode("utf-8"), end="")
    except (OSError, ValueError, KeyError, TypeError, UnicodeError) as exc:
        print(f"project knowledge session rejected: {exc}", file=sys.stderr)
        return 2
    return 0
