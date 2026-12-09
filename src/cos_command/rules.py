"""Workspace rules a task session must not read, and the task-session rules it is pointed at.

The workspace rules (~/COS/AGENTS.md, ~/COS/projects/<slug>/AGENTS.md and any other instruction file the user put
there) are written for the orchestrator. A task session (`cos task start|resume`) runs in a worktree or task folder
below them, and agents that search upward (Claude Code, Pi) would read them. The range is decided by place, not by
who wrote the file: every instruction file in a folder above the working folder, from its parent up to and including
COS_WORKSPACE. The working folder itself (a worktree's top, or the task folder) and everything below it are kept,
and so is each agent's user-wide setting (~/.claude/CLAUDE.md, ~/.pi/agent/AGENTS.md, ...), which lies outside.
"""
from __future__ import annotations

import os
from pathlib import Path

# Every file name Claude Code or Pi reads as instructions from a folder above the working folder.
INSTRUCTION_NAMES = frozenset({"AGENTS.md", "AGENTS.MD", "AGENTS.override.md", "CLAUDE.md", "CLAUDE.MD",
                               "CLAUDE.local.md"})
DOT_CLAUDE_NAMES = frozenset({"AGENTS.md", "CLAUDE.md"})
TASK_RULES = "AGENTS.task.md"  # read only because the first prompt names it; no agent picks it up by itself
PI_EXTENSION = Path(__file__).resolve().with_name("cos-task-rules.ts")
PI_EXCLUDE_ENV = "COS_RULES_EXCLUDE"


def _names(directory: Path, allowed: frozenset[str]) -> list[Path]:
    """Files in directory whose exact (case-sensitive) name is allowed; a case-insensitive volume lists each once."""
    try:
        entries = sorted(os.listdir(directory))
    except OSError:
        return []
    return [directory / name for name in entries if name in allowed and (directory / name).is_file()]


def above(workspace: Path, workdir: Path) -> list[Path]:
    """Folders from COS_WORKSPACE down to the working folder's parent; empty when workdir is not below it."""
    workspace, workdir = Path(os.path.abspath(workspace)), Path(os.path.abspath(workdir))
    if workdir == workspace or not workdir.is_relative_to(workspace):
        return []
    parts = workdir.parent.relative_to(workspace).parts
    return [workspace.joinpath(*parts[:depth]) for depth in range(len(parts) + 1)]


def excluded(workspace: Path, workdir: Path) -> list[str]:
    """Absolute paths of the instruction files a task session must not read, top folder first."""
    found: list[str] = []
    for directory in above(workspace, workdir):
        found += [str(path) for path in _names(directory, INSTRUCTION_NAMES)]
        found += [str(path) for path in _names(directory / ".claude", DOT_CLAUDE_NAMES)]
    return found


def task_rules(workspace: Path, project_workspace: Path | None) -> list[str]:
    """The AGENTS.task.md files that exist: COS_WORKSPACE's first, then the project workspace's."""
    places = [Path(os.path.abspath(workspace))]
    if project_workspace is not None:
        places.append(Path(os.path.abspath(project_workspace)))
    return [str(place / TASK_RULES) for place in places if (place / TASK_RULES).is_file()]
