"""Explicit, non-destructive links from a project to managed skill projections."""
from __future__ import annotations

import os
from pathlib import Path

_CONSUMERS = {"codex": ".agents/skills", "claude_code": ".claude/skills"}


def _validate_current(current: Path) -> None:
    if not current.is_symlink():
        raise ValueError("managed current projection must be a symlink")
    target = Path(os.readlink(current))
    if (target.is_absolute() or len(target.parts) != 2 or target.parts[0] != "releases"
            or any(part in {".", ".."} for part in target.parts)):
        raise ValueError("current projection is outside managed releases")
    resolved = (current.parent / target).resolve(strict=True)
    if resolved.parent != (current.parent / "releases").resolve(strict=True) or not resolved.is_dir():
        raise ValueError("current projection target is invalid")


def _skill_dirs(current: Path) -> dict[str, Path]:
    skills = current / "skills"
    if not skills.is_dir() or skills.is_symlink():
        raise ValueError("managed projection has no safe skills directory")
    return {entry.name: entry for entry in skills.iterdir() if entry.is_dir() and not entry.is_symlink()}


def setup(project_root: str | Path, current_projection: str | Path, *, consumers: tuple[str, ...] = tuple(_CONSUMERS)) -> list[Path]:
    """Install only absent per-skill symlinks; never overwrite pre-existing entries.

    This function is intended to be called only by an explicit, confirmed setup
    action. Links resolve through the stable managed ``current`` projection.
    """
    root = Path(project_root).resolve(strict=True)
    current = Path(os.path.abspath(current_projection))
    if not root.is_dir():
        raise ValueError("project root must be a directory")
    _validate_current(current)
    if len(set(consumers)) != len(consumers) or any(item not in _CONSUMERS for item in consumers):
        raise ValueError("unsupported consumer")
    skills = {name: current / "skills" / name for name in _skill_dirs(current)}
    targets = []
    for consumer in consumers:
        base = root / _CONSUMERS[consumer]
        if base.exists() or base.is_symlink():
            if base.is_symlink() or not base.is_dir():
                raise FileExistsError("skill directory is not a managed directory")
        for skill_id, source in skills.items():
            target = base / skill_id
            if target.exists() or target.is_symlink():
                raise FileExistsError(f"existing skill entry: {consumer}/{skill_id}")
            targets.append((base, target, source))
    created_dirs: list[Path] = []
    created_links: list[Path] = []
    try:
        for base, target, source in targets:
            if not base.exists():
                base.mkdir(mode=0o700, parents=True)
                created_dirs.append(base)
            target.symlink_to(source, target_is_directory=True)
            created_links.append(target)
    except BaseException:
        for path in reversed(created_links):
            path.unlink(missing_ok=True)
        for path in reversed(created_dirs):
            try:
                path.rmdir()
            except OSError:
                pass
        raise
    return created_links


def synchronize(project_root: str | Path, current_projection: str | Path, *, consumers: tuple[str, ...] = tuple(_CONSUMERS)) -> list[Path]:
    """Update/remove only links whose old target proves they belong to this projection."""
    root = Path(project_root).resolve(strict=True)
    current = Path(os.path.abspath(current_projection))
    _validate_current(current)
    skills = {name: current / "skills" / name for name in _skill_dirs(current)}
    changed: list[Path] = []
    for consumer in consumers:
        if consumer not in _CONSUMERS:
            raise ValueError("unsupported consumer")
        base = root / _CONSUMERS[consumer]
        if not base.exists():
            continue
        if base.is_symlink() or not base.is_dir():
            raise ValueError("skill directory is not a managed directory")
        for entry in base.iterdir():
            if not entry.is_symlink():
                continue
            old_target = Path(os.path.abspath(entry.parent / os.readlink(entry)))
            managed_parent = current / "skills"
            if old_target.parent != managed_parent:
                continue
            source = skills.get(entry.name)
            if source is None:
                entry.unlink()
                changed.append(entry)
            elif old_target != source:
                temporary = entry.with_name(f".{entry.name}.cos-memory-{os.getpid()}")
                temporary.symlink_to(source, target_is_directory=True)
                os.replace(temporary, entry)
                changed.append(entry)
        for skill_id, source in skills.items():
            target = base / skill_id
            if not target.exists() and not target.is_symlink():
                target.symlink_to(source, target_is_directory=True)
                changed.append(target)
    return changed
