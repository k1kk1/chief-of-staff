"""Explicit, non-destructive links from a project to managed skill projections."""
from __future__ import annotations

import json
import os
import tempfile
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
        base = root
        for part in Path(_CONSUMERS[consumer]).parts:
            base = base / part
            if base.is_symlink():
                raise ValueError("symlink in standard skill path")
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
    registry = current.parent / ".skill_delivery_roots.json"
    if registry.is_symlink() or (registry.exists() and not registry.is_file()):
        for path in reversed(created_links):
            path.unlink(missing_ok=True)
        raise ValueError("invalid managed setup registry")
    roots = []
    managed_links = []
    if registry.exists():
        data = json.loads(registry.read_text(encoding="utf-8"))
        roots = data.get("roots", []) if isinstance(data, dict) else []
        managed_links = data.get("links", []) if isinstance(data, dict) else []
        if (not isinstance(roots, list) or any(not isinstance(value, str) for value in roots)
                or not isinstance(managed_links, list) or any(not isinstance(value, str) for value in managed_links)):
            raise ValueError("invalid managed setup registry")
    root_text = str(root)
    new_root = root_text not in roots
    if new_root:
        roots.append(root_text)
    managed_links = sorted(set(managed_links) | {str(path) for path in created_links})
    if new_root or created_links:
        fd, temp_name = tempfile.mkstemp(prefix=".skill-delivery-", dir=registry.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump({"roots": roots, "links": managed_links}, stream, ensure_ascii=False, sort_keys=True)
                stream.write("\n")
            os.replace(temp_name, registry)
        finally:
            Path(temp_name).unlink(missing_ok=True)
    return created_links


def synchronize(project_root: str | Path, current_projection: str | Path, *, consumers: tuple[str, ...] = tuple(_CONSUMERS), managed_links: set[str] | None = None) -> list[Path]:
    """Update/remove only links whose old target proves they belong to this projection."""
    root = Path(project_root).resolve(strict=True)
    current = Path(os.path.abspath(current_projection))
    _validate_current(current)
    skills = {name: current / "skills" / name for name in _skill_dirs(current)}
    changed: list[Path] = []
    for consumer in consumers:
        if consumer not in _CONSUMERS:
            raise ValueError("unsupported consumer")
        base = root
        for part in Path(_CONSUMERS[consumer]).parts:
            base = base / part
            if base.is_symlink():
                raise ValueError("symlink in standard skill path")
        if not base.exists():
            continue
        if base.is_symlink() or not base.is_dir():
            raise ValueError("skill directory is not a managed directory")
        for entry in base.iterdir():
            if not entry.is_symlink() or managed_links is None or str(entry) not in managed_links:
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


def synchronize_registered(managed_project: str | Path, current_projection: str | Path, *, allowed_roots: set[str] | None = None) -> int:
    """Synchronize all project roots explicitly registered by ``skills setup``."""
    registry = Path(managed_project) / ".skill_delivery_roots.json"
    if not registry.exists():
        return 0
    if registry.is_symlink() or not registry.is_file():
        raise ValueError("invalid managed setup registry")
    data = json.loads(registry.read_text(encoding="utf-8"))
    roots = data.get("roots") if isinstance(data, dict) else None
    if not isinstance(roots, list) or any(not isinstance(root, str) for root in roots):
        raise ValueError("invalid managed setup registry")
    if allowed_roots is not None:
        roots = [root for root in roots if str(Path(root).resolve()) in allowed_roots]
    links = data.get("links", [])
    if not isinstance(links, list) or any(not isinstance(link, str) for link in links):
        raise ValueError("invalid managed setup registry")
    changed_total = 0
    for root in roots:
        canonical_root = str(Path(root).resolve())
        if allowed_roots is not None and canonical_root not in allowed_roots:
            continue
        owned = {link for link in links if Path(link).is_relative_to(Path(canonical_root))}
        changed = synchronize(root, current_projection, managed_links=owned)
        changed_total += len(changed)
        links = [link for link in links if link not in {str(path) for path in changed}]
        links.extend(str(path) for path in changed if path.is_symlink())
    temp = registry.with_name(f".{registry.name}.{os.getpid()}.tmp")
    temp.write_text(json.dumps({"roots": roots, "links": sorted(set(links))}, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temp, registry)
    return changed_total
