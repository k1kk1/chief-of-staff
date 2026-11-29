"""Non-destructive staging primitives for the ~/.cos v2 migration.

This deliberately does not transform the legacy schema. The staged database is
an online SQLite backup and must not be treated as a completed v2 migration.
"""
from __future__ import annotations

import os
import shutil
import sqlite3
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path


class MigrationError(RuntimeError):
    """Migration cannot proceed without risking an existing user's data."""


@dataclass(frozen=True)
class StagedMigration:
    backup: Path
    staging: Path
    destination: Path
    legacy_database: Path
    schema_transformed: bool = False


def _copy_sqlite(source: Path, destination: Path) -> None:
    """Create a consistent standalone copy, including committed WAL content."""
    src = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    dst = sqlite3.connect(destination)
    try:
        src.backup(dst)
        result = dst.execute("PRAGMA integrity_check").fetchone()
        if result != ("ok",):
            raise MigrationError(f"SQLite integrity_check failed: {result!r}")
    finally:
        dst.close()
        src.close()
    os.chmod(destination, 0o600)


def _copy_tree(source: Path, destination: Path, *, exclude: set[str] = frozenset()) -> None:
    """Copy a user tree without following symlinks; reject special files."""
    destination.mkdir(mode=0o700)
    for child in source.iterdir():
        if child.name in exclude:
            continue
        target = destination / child.name
        if child.is_symlink():
            target.symlink_to(os.readlink(child), target_is_directory=child.is_dir())
        elif child.is_dir():
            _copy_tree(child, target)
            os.chmod(target, stat.S_IMODE(child.stat().st_mode))
        elif child.is_file():
            shutil.copy2(child, target, follow_symlinks=False)
            if child.name == "redact.key":
                os.chmod(target, 0o600)
        else:
            raise MigrationError(f"unsupported special file: {child}")


def _merge_copy(source: Path, destination: Path, *, exclude: set[str] = frozenset()) -> None:
    """Copy source entries into a fresh destination; collisions are errors."""
    for child in source.iterdir():
        if child.name in exclude:
            continue
        target = destination / child.name
        if target.exists() or target.is_symlink():
            raise MigrationError(f"destination collision: {target}")
        if child.is_symlink():
            target.symlink_to(os.readlink(child), target_is_directory=child.is_dir())
        elif child.is_dir():
            _copy_tree(child, target)
            os.chmod(target, stat.S_IMODE(child.stat().st_mode))
        elif child.is_file():
            shutil.copy2(child, target, follow_symlinks=False)
            if child.name == "redact.key":
                os.chmod(target, 0o600)
        else:
            raise MigrationError(f"unsupported special file: {child}")


def _copy_database(src: Path, dst: Path) -> None:
    if src.exists():
        _copy_sqlite(src, dst)


def prepare_migration(*, legacy_home: Path, destination: Path,
                      database_name: str = "companion.sqlite3") -> StagedMigration:
    """Build a fully verified backup and a non-destructive v2-directory candidate.

    No schema changes or source deletion occur. Existing destination directories
    are refused (including symlink targets); callers must separately integrate
    this staging API after schema-14 conversion is available.
    """
    legacy_home = Path(legacy_home).absolute()
    destination = Path(destination).absolute()
    if legacy_home.is_symlink() or not legacy_home.is_dir():
        raise MigrationError("legacy home must be a real directory")
    if destination.exists() or destination.is_symlink():
        raise MigrationError(f"destination already exists: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)

    backup = legacy_home.with_name(legacy_home.name + ".backup")
    if backup.exists() or backup.is_symlink():
        raise MigrationError(f"backup already exists: {backup}")
    temporary: Path | None = None
    try:
        # Create a backup snapshot first; SQLite is backed up online rather than
        # copied as a main file so WAL transactions are included.
        old_db = legacy_home / database_name
        _copy_tree(legacy_home, backup,
                   exclude={database_name, database_name + "-wal", database_name + "-shm"})
        backup_db = backup / database_name
        if old_db.exists():
            backup_db.unlink(missing_ok=True)
            _copy_database(old_db, backup_db)
        check = sqlite3.connect(f"file:{backup_db}?mode=ro", uri=True)
        try:
            if check.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                raise MigrationError("backup integrity_check failed")
        finally:
            check.close()

        temporary = Path(tempfile.mkdtemp(prefix=f".{destination.name}.staging-",
                                          dir=destination.parent))
        os.chmod(temporary, 0o700)
        # A ~/.cos symlink is represented by its target's user files. The link
        # itself is never changed by this staging-only operation.
        if destination.is_symlink():
            raise MigrationError("destination symlink is not allowed")
        # When destination is ~/.cos, its existing link target is provided by
        # the caller as legacy_home; migration activation is intentionally absent.
        _merge_copy(legacy_home, temporary,
                    exclude={database_name, database_name + "-wal", database_name + "-shm"})
        if old_db.exists():
            _copy_database(old_db, temporary / "cos.sqlite3")
        # Legacy database is kept intact in staging as an explicit marker: no
        # ct_*/digest objects are dropped until schema-14 transforms references.
        return StagedMigration(backup=backup, staging=temporary,
                               destination=destination, legacy_database=old_db,
                               schema_transformed=False)
    except BaseException:
        if temporary is not None:
            shutil.rmtree(temporary, ignore_errors=True)
        if backup.exists():
            shutil.rmtree(backup, ignore_errors=True)
        raise


def activate_staged_migration(staged: StagedMigration) -> None:
    """Atomically install a prepared directory; refuse all collisions.

    Rollback removes only the directory installed by this invocation; it never
    overwrites or deletes a pre-existing destination or legacy source.
    """
    if staged.schema_transformed is not True:
        raise MigrationError("staged database is not schema-transformed; activation is disabled")
    if staged.destination.exists() or staged.destination.is_symlink():
        raise MigrationError(f"destination already exists: {staged.destination}")
    try:
        os.replace(staged.staging, staged.destination)
    except BaseException:
        if staged.destination.exists() and not staged.staging.exists():
            os.replace(staged.destination, staged.staging)
        raise
