"""Explicit, non-interactive placement of scope instructions.

No paths other than the supplied directory are inspected.  Failed transactions
may leave a recovery directory; its path is returned to the caller.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import stat
import tempfile
from typing import Literal


@dataclass(frozen=True)
class PlacementResult:
    status: str
    warnings: tuple[str, ...] = ()
    detail: str = ""
    recovery: str | None = None


def _exists(path: Path) -> bool:
    return os.path.lexists(path)


def _create(path: Path, data: bytes, mode: int | None = None) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666 if mode is None else mode)
    try:
        with os.fdopen(fd, "wb") as stream:
            if mode is not None:
                os.fchmod(stream.fileno(), mode)
            stream.write(data)
    except BaseException:
        # A partially written file is retained, not silently removed.
        raise


def place_rules(directory: str | os.PathLike[str], scope: Literal["global", "project"],
                scope_template: str, personal_template: str, *,
                choice: Literal["replace", "append"] | None = None) -> PlacementResult:
    """Place rules, returning created, replaced, appended, unchanged, choice_required,
    conflict, or error. personal_template is explicit input, not written here.

    On error, recovery names a directory containing the original file, when one
    was moved. Callers must surface it instead of attempting automatic cleanup.
    """
    if scope not in ("global", "project") or choice not in (None, "replace", "append"):
        raise ValueError("invalid scope or choice")
    if not isinstance(scope_template, str) or not isinstance(personal_template, str):
        raise TypeError("templates must be strings")
    root = Path(directory)
    target = root / "AGENTS.md"
    backup = root / "AGENTS.bak.md"
    extra = root / f"AGENTS.{scope}.md"
    marker = root / f".cos-rule-placement-{scope}"
    data = scope_template.encode("utf-8")
    marker_data = ("cos-rule-placement-v1\n" + scope + "\n" + hashlib.sha256(data).hexdigest() + "\n").encode()
    reference = f"<!-- cos-rule-placement:{scope} -->\nPlease also read AGENTS.{scope}.md.\n".encode()
    recovery = None
    warnings: tuple[str, ...] = ()
    try:
        if not root.is_dir():
            return PlacementResult("conflict", detail="directory does not exist or is not a directory")
        # A marker alone is not enough: both the generated content and reference
        # must still be intact. Never adopt an identical unmarked owner file.
        if _exists(marker):
            if marker.is_symlink() or not marker.is_file():
                return PlacementResult("conflict", detail=f"invalid marker: {marker}")
            if marker.read_bytes() == marker_data and not target.is_symlink() and target.is_file():
                current = target.read_bytes()
                if current == data or (reference in current and not extra.is_symlink()
                                       and extra.is_file() and extra.read_bytes() == data):
                    return PlacementResult("unchanged")
            return PlacementResult("conflict", detail=f"marker already exists: {marker}")
        if not _exists(target):
            _create(target, data)
            _create(marker, marker_data)
            return PlacementResult("created")
        if target.is_symlink() or not target.is_file():
            return PlacementResult("conflict", detail=f"not a regular file: {target}")
        original = target.read_bytes()
        warnings = (("Existing instructions reference RECOMMENDED.md or AGENTS.local.md; append may keep them active.",)
                    if b"RECOMMENDED.md" in original or b"AGENTS.local.md" in original else ())
        if choice is None:
            return PlacementResult("choice_required", warnings)
        for path in (backup, marker, *((extra,) if choice == "append" else ())):
            if _exists(path):
                return PlacementResult("conflict", warnings, f"output already exists: {path}")
        mode = stat.S_IMODE(target.stat().st_mode)
        # Move rather than overwrite: even if another writer replaces the path
        # during the transaction, whichever inode is moved remains recoverable.
        recovery = tempfile.mkdtemp(prefix=".cos-rule-recovery-", dir=root)
        saved = Path(recovery) / "AGENTS.md"
        os.rename(target, saved)
        if saved.is_symlink() or not saved.is_file() or saved.read_bytes() != original:
            return PlacementResult("conflict", warnings, "source changed during placement", recovery)
        os.link(saved, backup, follow_symlinks=False)
        if choice == "append":
            _create(extra, data, mode)
            combined = original + (b"\n" if original and not original.endswith(b"\n") else b"") + reference
            _create(target, combined, mode)
        else:
            _create(target, data, mode)
        _create(marker, marker_data)
        # Keep the recovery hard link: it also protects against a concurrent
        # replacement of the publicly named backup during the transaction.
        return PlacementResult("appended" if choice == "append" else "replaced", warnings, recovery=recovery)
    except OSError as exc:
        return PlacementResult("error", warnings, str(exc), recovery)
