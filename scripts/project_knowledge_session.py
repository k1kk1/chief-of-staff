#!/usr/bin/env python3
"""Prepare explicitly selected project knowledge for a coding-session prompt.

This command only prints a prompt-ready briefing. It does not launch an agent,
write project files, or contact external services.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from project_knowledge_context import render


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Print a read-only, project-scoped knowledge briefing suitable for "
            "pasting into a new Codex or Claude Code development session."
        ),
        epilog=(
            "Examples (run from the repository root):\n"
            "  PYTHONPATH=src python3 scripts/project_knowledge_session.py "
            "--database /explicit/path/knowledge.sqlite --project my-project --consumer codex\n"
            "  PYTHONPATH=src python3 scripts/project_knowledge_session.py "
            "--database /explicit/path/knowledge.sqlite --project my-project --consumer claude_code\n"
            "Copy the output into that session's initial prompt. To compose a prompt in a shell, "
            "capture this command's output explicitly; the command itself never invokes an agent. "
            "The database is opened read-only and is never selected implicitly. Existing AGENTS.md, "
            "CLAUDE.md, settings, and global knowledge are not read or changed."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--database", required=True, type=Path,
        help="explicit existing knowledge SQLite database (opened read-only)",
    )
    parser.add_argument(
        "--project", required=True,
        help="project identifier; only this project's published, eligible knowledge is included",
    )
    parser.add_argument(
        "--consumer", required=True, choices=("codex", "claude_code"),
        help="intended consumer; used to label the briefing, not to launch it",
    )
    args = parser.parse_args()
    try:
        files = render(args.database, args.project)
        context = files["CONTEXT.md"].decode("utf-8")
        skill_files = sorted(name for name in files if name.startswith("skills/") and name.endswith("/SKILL.md"))
        consumer = "Codex" if args.consumer == "codex" else "Claude Code"
        print(f"# Project knowledge briefing for {consumer}")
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


if __name__ == "__main__":
    raise SystemExit(main())
