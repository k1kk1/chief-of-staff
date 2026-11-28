"""Write project knowledge projections into an explicit, managed directory."""
from __future__ import annotations

import os
import re
import shutil
import sqlite3
import tempfile
from pathlib import Path

from .distribute import generate

_COMPONENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")


def _reject_path_symlink_components(path: Path) -> None:
    """Reject symlinks in every component of the caller-selected root path."""
    absolute = Path(os.path.abspath(path))
    current = Path(absolute.anchor)
    for part in absolute.parts[1:]:
        current /= part
        if current.is_symlink():
            raise ValueError("management_root path contains a symlink component")


def _reject_symlinks(directory: Path) -> None:
    """Fail closed if any existing release entry redirects outside its directory."""
    for entry in directory.iterdir():
        if entry.is_symlink():
            raise ValueError("symlinks are not allowed in releases")
        if entry.is_dir():
            _reject_symlinks(entry)


def publish(conn: sqlite3.Connection, project_id: str, management_root: str | Path) -> Path:
    """Build a versioned projection and atomically switch <project>/current to it.

    The root must be an existing, explicitly managed directory. Existing unmanaged
    paths are rejected; current is the only managed symlink and must point at releases.
    """
    if not isinstance(project_id, str) or not _COMPONENT.fullmatch(project_id) or project_id in {".", "..", "global"}:
        raise ValueError("invalid project_id")
    root = Path(management_root)
    _reject_path_symlink_components(root)
    if not root.is_dir():
        raise ValueError("management_root must be an existing non-symlink directory")
    base = root / project_id
    if base.is_symlink():
        raise ValueError("project directory must not be a symlink")
    if not base.exists():
        base.mkdir(mode=0o700)
    releases = base / "releases"
    if releases.is_symlink():
        raise ValueError("releases must not be a symlink")
    if not releases.exists():
        releases.mkdir(mode=0o700)
    if not releases.is_dir():
        raise ValueError("releases must be a directory")
    _reject_symlinks(releases)

    files = generate(conn, project_id, include_evidence=True)
    manifest = __import__("json").loads(files["manifest.json"])
    revision = manifest["knowledge_revision"]
    version = f"r{revision}-{manifest['content_hash'][:16]}"
    target = releases / version
    current = base / "current"
    if current.exists() and not current.is_symlink():
        raise FileExistsError("current is an unmanaged path")
    if current.is_symlink():
        old = os.readlink(current)
        if Path(old).is_absolute() or len(Path(old).parts) != 2 or Path(old).parts[0] != "releases" or ".." in Path(old).parts:
            raise ValueError("current symlink is outside managed releases")
        current_target = base / old
        if current_target.is_symlink() or not current_target.is_dir():
            raise ValueError("current symlink target is invalid")
        if old == f"releases/{version}":
            return current
    if target.exists() or target.is_symlink():
        raise FileExistsError("projection release already exists")

    stage = Path(tempfile.mkdtemp(prefix=".stage-", dir=releases))
    installed = False
    try:
        for relative, data in files.items():
            parts = Path(relative).parts
            if not parts or any(part in {".", ".."} for part in parts):
                raise ValueError("invalid generated path")
            destination = stage.joinpath(*parts)
            destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with destination.open("xb") as stream:
                stream.write(data)
        # Exclusive mkdir reserves the version name; unlike replacing a directory,
        # it cannot overwrite a concurrently installed release.
        target.mkdir(mode=0o700)
        installed = True
        try:
            for child in stage.iterdir():
                os.rename(child, target / child.name)
        finally:
            if stage.exists():
                shutil.rmtree(stage)
        temporary_link = base / f".current-{os.getpid()}-{next(tempfile._get_candidate_names())}"
        os.symlink(f"releases/{version}", temporary_link)
        try:
            os.replace(temporary_link, current)
        except BaseException:
            temporary_link.unlink(missing_ok=True)
            raise
    except BaseException:
        if stage.exists():
            shutil.rmtree(stage)
        # If switching current fails, the prior current remains untouched.
        if installed and target.exists() and (not current.is_symlink() or os.readlink(current) != f"releases/{version}"):
            shutil.rmtree(target)
        raise
    return current
