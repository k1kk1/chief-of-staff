"""Explicit, non-interactive placement of scope instructions.

No paths other than the supplied directory are inspected. Failed transactions
may leave outputs and a recovery directory; the caller must report them.

The final check and os.replace are not an atomic compare-and-swap. A concurrent
writer can change the destination between them, or write through an old open
file descriptor after the snapshot. The caller must ensure exclusive access to
the directory for a lossless update; this API cannot enforce that requirement.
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
    operation: str | None = None
    proof: tuple[str, str, str] | None = None


def _exists(path: Path) -> bool:
    return os.path.lexists(path)


def _create(path: Path, data: bytes, mode: int | None = None) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666 if mode is None else mode)
    try:
        with os.fdopen(fd, "wb") as stream:
            if mode is not None:
                os.fchmod(stream.fileno(), mode)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        # A partially written file is retained, not silently removed.
        raise


def _snapshot(path: Path) -> tuple[os.stat_result, bytes]:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    with os.fdopen(fd, "rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise OSError("source is not a regular file")
        content = stream.read()
        after = os.fstat(stream.fileno())
    if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
        after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns
    ):
        raise OSError("source changed while reading")
    return after, content


def place_rules(directory: str | os.PathLike[str], scope: Literal["global", "project"],
                scope_template: str, personal_template: str, *,
                choice: Literal["replace", "append"] | None = None) -> PlacementResult:
    """Place rules, returning created, replaced, appended, unchanged, choice_required,
    conflict, error, or committed_needs_recovery. The last means AGENTS.md
    has already changed but its marker failed; retain the result and call
    recover_marker under exclusive access. personal_template is not written here.

    On error, recovery names a directory with any snapshot and staging file.
    The caller must ensure exclusive access while updating an existing file:
    identity/content rechecks cannot close the final race before os.replace.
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
    proof = (str(root.absolute()), scope, hashlib.sha256(data).hexdigest())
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
        # Never start a new placement over either existing scope instruction,
        # even if the selected operation would not itself write that file.
        for scope_file in (root / "AGENTS.global.md", root / "AGENTS.project.md"):
            if _exists(scope_file):
                return PlacementResult("conflict", detail=f"scope file already exists: {scope_file}")
        if not _exists(target):
            _create(target, data)
            try:
                _create(marker, marker_data)
            except OSError as exc:
                return PlacementResult("committed_needs_recovery", detail=f"AGENTS.md created; marker failed: {exc}; retain this result and call recover_marker under exclusive access", operation="created", proof=proof)
            return PlacementResult("created")
        if target.is_symlink() or not target.is_file():
            return PlacementResult("conflict", detail=f"not a regular file: {target}")
        source_stat, original = _snapshot(target)
        warnings = (("Existing instructions reference RECOMMENDED.md or AGENTS.local.md; append may keep them active.",)
                    if b"RECOMMENDED.md" in original or b"AGENTS.local.md" in original else ())
        if choice is None:
            return PlacementResult("choice_required", warnings)
        for path in (backup, marker):
            if _exists(path):
                return PlacementResult("conflict", warnings, f"output already exists: {path}")
        mode = stat.S_IMODE(source_stat.st_mode)
        recovery = tempfile.mkdtemp(prefix=".cos-rule-recovery-", dir=root)
        saved = Path(recovery) / "AGENTS.md"
        staged = Path(recovery) / "new-AGENTS.md"
        # Independent snapshots: writes via an old descriptor cannot mutate them.
        _create(saved, original, mode)
        _create(backup, original, mode)
        if choice == "append":
            _create(extra, data, mode)
            combined = original + (b"\n" if original and not original.endswith(b"\n") else b"") + reference
        else:
            combined = data
        _create(staged, combined, mode)
        try:
            current_stat, current = _snapshot(target)
            path_stat = target.lstat()
        except OSError as exc:
            return PlacementResult("conflict", warnings, f"source changed: {exc}", recovery)
        identity = (source_stat.st_dev, source_stat.st_ino)
        if ((current_stat.st_dev, current_stat.st_ino) != identity
                or (path_stat.st_dev, path_stat.st_ino) != identity
                or current != original
                or (current_stat.st_mtime_ns, current_stat.st_ctime_ns) !=
                   (source_stat.st_mtime_ns, source_stat.st_ctime_ns)):
            return PlacementResult("conflict", warnings, "source changed during placement; outputs retained", recovery)
        # No portable atomic identity-conditional replace exists. The caller's
        # exclusive access is essential between this check and replacement.
        os.replace(staged, target)
        operation = "appended" if choice == "append" else "replaced"
        try:
            _create(marker, marker_data)
        except OSError as exc:
            return PlacementResult("committed_needs_recovery", warnings,
                                   f"AGENTS.md {operation}; marker failed: {exc}; retain this result and call recover_marker under exclusive access",
                                   recovery, operation, proof)
        return PlacementResult(operation, warnings, recovery=recovery)
    except OSError as exc:
        return PlacementResult("error", warnings, str(exc), recovery)


def recover_marker(directory: str | os.PathLike[str], scope: Literal["global", "project"],
                   scope_template: str, result: PlacementResult) -> PlacementResult:
    """Finish marker creation after committed_needs_recovery, not a general retry.

    Supply the actual result from that invocation and the exact original scope
    template. Hold exclusive access, including no writers with open descriptors,
    throughout recovery. For replacements/appends both independent original
    copies must match, and current content must exactly match the expected update.
    For a new file the retained result is the evidence of creation; identical
    owner files alone do not authorize adoption. Existing partial markers are
    never removed or overwritten; resolve them manually after inspection.
    """
    if scope not in ("global", "project") or not isinstance(scope_template, str):
        raise ValueError("invalid scope or template")
    if result.status != "committed_needs_recovery" or result.operation not in ("created", "replaced", "appended"):
        raise ValueError("result is not a committed placement requiring recovery")
    root = Path(directory)
    data = scope_template.encode("utf-8")
    marker_data = ("cos-rule-placement-v1\n" + scope + "\n" + hashlib.sha256(data).hexdigest() + "\n").encode()
    marker = root / f".cos-rule-placement-{scope}"
    if result.proof != (str(root.absolute()), scope, hashlib.sha256(data).hexdigest()):
        return PlacementResult("conflict", detail="directory, scope or template differs from original invocation", recovery=result.recovery)
    try:
        if result.operation == "created":
            expected = data
        else:
            if result.recovery is None:
                return PlacementResult("conflict", detail="missing recovery directory")
            recovery = Path(result.recovery)
            if recovery.parent.resolve() != root.resolve() or recovery.is_symlink() or not recovery.is_dir():
                return PlacementResult("conflict", detail="invalid recovery directory")
            _, original = _snapshot(recovery / "AGENTS.md")
            _, backup = _snapshot(root / "AGENTS.bak.md")
            if original != backup:
                return PlacementResult("conflict", detail="backup differs from original snapshot", recovery=result.recovery)
            if result.operation == "appended":
                _, extra = _snapshot(root / f"AGENTS.{scope}.md")
                if extra != data:
                    return PlacementResult("conflict", detail="scope file differs from template", recovery=result.recovery)
                reference = f"<!-- cos-rule-placement:{scope} -->\nPlease also read AGENTS.{scope}.md.\n".encode()
                expected = original + (b"\n" if original and not original.endswith(b"\n") else b"") + reference
            else:
                expected = data
        _, current = _snapshot(root / "AGENTS.md")
        if current != expected:
            return PlacementResult("conflict", detail="AGENTS.md differs from committed content", recovery=result.recovery)
        if _exists(marker):
            _, existing = _snapshot(marker)
            if existing != marker_data:
                return PlacementResult("conflict", detail="marker exists with different content; inspect manually", recovery=result.recovery)
        else:
            _create(marker, marker_data)
        return PlacementResult("unchanged", detail="marker recovered", recovery=result.recovery)
    except OSError as exc:
        return PlacementResult("committed_needs_recovery", result.warnings, f"recovery failed: {exc}", result.recovery, result.operation, result.proof)
