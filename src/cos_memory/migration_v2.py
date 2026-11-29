"""Staging and transformation for the one-time Memory v2 home migration.

All database work is performed on an online-backup copy. The original home is
never modified; the staged database carries an explicit completion marker.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import sqlite3
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path

from .store.migrate import ensure_schema


class MigrationError(RuntimeError):
    """Migration cannot proceed without risking an existing user's data."""


MIGRATION_MARKER = "memory_v2_migration"
MIGRATION_VERSION = "1"


@dataclass(frozen=True)
class StagedMigration:
    backup: Path
    staging: Path
    destination: Path
    legacy_database: Path
    schema_transformed: bool = False
    destination_backup: Path | None = None
    destination_fingerprint: str | None = None
    legacy_database_fingerprint: str | None = None
    legacy_files_fingerprint: str | None = None


def _path_fingerprint(path: Path, *, exclude_names: set[str] = frozenset()) -> str:
    """Fingerprint directory contents without following symlinks for cutover checks."""
    digest = hashlib.sha256()
    def visit(item: Path, relative: str) -> None:
        info = item.lstat()
        digest.update(f"{relative}|{info.st_mode}".encode())
        if stat.S_ISLNK(info.st_mode):
            digest.update(os.readlink(item).encode("utf-8", "surrogateescape"))
        elif stat.S_ISDIR(info.st_mode):
            for child in sorted(item.iterdir(), key=lambda p: p.name):
                if child.name not in exclude_names:
                    visit(child, f"{relative}/{child.name}")
        elif stat.S_ISREG(info.st_mode):
            digest.update(f"{info.st_size}|{info.st_mtime_ns}".encode())
            with item.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(chunk)
        else:
            raise MigrationError(f"unsupported special file: {item}")
    visit(path, ".")
    return digest.hexdigest()


def _destination_fingerprint(path: Path) -> str:
    value = _path_fingerprint(path)
    if path.is_symlink():
        value += _path_fingerprint(path.resolve(strict=True))
    return hashlib.sha256(value.encode()).hexdigest()


def _file_fingerprint(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sqlite_snapshot_fingerprint(source: Path) -> str:
    """Hash a normalized online-backup snapshot, not volatile DB/WAL file metadata."""
    with tempfile.TemporaryDirectory(prefix="cos-memory-snapshot-") as directory:
        snapshot = Path(directory) / "snapshot.sqlite3"
        _copy_sqlite(source, snapshot)
        return _file_fingerprint(snapshot)


def _copy_sqlite(source: Path, destination: Path) -> None:
    """Create a consistent standalone copy, including committed WAL content."""
    src = sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)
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


def _copy_tree(source: Path, destination: Path, *, exclude: set[str] = frozenset(),
               create: bool = True) -> None:
    """Copy a user tree without following symlinks; reject special files."""
    if create:
        destination.mkdir(mode=0o700)
    elif not destination.is_dir():
        raise MigrationError(f"copy destination is not a directory: {destination}")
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


def _copy_relocated_entry(source: Path, destination: Path, relocation_root: Path,
                          active_directories: set[Path]) -> None:
    """Copy entries under a moved home without leaving broken relative links.

    Internal relative links and valid absolute links keep their link text. An external
    relative link to a regular file is materialized as a file. Broken/cyclic links,
    external directory links, and links to special files are refused before cutover.
    """
    info = source.lstat()
    if stat.S_ISLNK(info.st_mode):
        link = os.readlink(source)
        try:
            resolved = source.resolve(strict=True)
        except (OSError, RuntimeError):
            raise MigrationError(f"broken or cyclic symlink cannot be migrated: {source}") from None
        if not (resolved.is_file() or resolved.is_dir()):
            raise MigrationError(f"symlink target is not a regular file or directory: {source}")
        if Path(link).is_absolute():
            destination.symlink_to(link, target_is_directory=resolved.is_dir())
            return
        raw_target = Path(os.path.normpath(source.parent / link))
        # Canonicalize parent components only: resolving the leaf would follow another
        # symlink (for example .hermes.md -> AGENTS.md) and misclassify an internal link.
        lexical_target = Path(os.path.realpath(raw_target.parent)) / raw_target.name
        try:
            lexical_target.relative_to(relocation_root.resolve(strict=True))
        except ValueError:
            # A relative link leaving the moved tree would resolve elsewhere after cutover.
            if resolved.is_file():
                shutil.copy2(resolved, destination, follow_symlinks=True)
                return
            raise MigrationError(f"external relative symlink target must be a regular file: {source}")
        destination.symlink_to(link, target_is_directory=resolved.is_dir())
        return
    if stat.S_ISDIR(info.st_mode):
        _copy_relocated_tree(source, destination, relocation_root, active_directories)
        os.chmod(destination, stat.S_IMODE(info.st_mode))
    elif stat.S_ISREG(info.st_mode):
        shutil.copy2(source, destination, follow_symlinks=False)
    else:
        raise MigrationError(f"unsupported special file: {source}")


def _copy_relocated_tree(source: Path, destination: Path, relocation_root: Path,
                         active_directories: set[Path] | None = None) -> None:
    """Copy a moved directory tree, resolving only relative links that escape its root."""
    active = set() if active_directories is None else active_directories
    resolved_source = source.resolve(strict=True)
    if resolved_source in active:
        raise MigrationError(f"recursive directory symlink cannot be migrated: {source}")
    active.add(resolved_source)
    destination.mkdir(mode=0o700)
    try:
        for child in source.iterdir():
            _copy_relocated_entry(child, destination / child.name, relocation_root, active)
    finally:
        active.remove(resolved_source)


def _merge_copy(source: Path, destination: Path, *, exclude: set[str] = frozenset()) -> None:
    """Merge a home tree, preserving internal links and fixing external relative links."""
    root = source.resolve(strict=True)
    for child in source.iterdir():
        if child.name in exclude:
            continue
        target = destination / child.name
        if target.exists() or target.is_symlink():
            raise MigrationError(f"destination collision: {target}")
        _copy_relocated_entry(child, target, root, set())


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is not None


def _column_names(conn: sqlite3.Connection, table: str) -> set[str]:
    return {str(row[1]) for row in conn.execute(f'PRAGMA table_info("{table}")')}


def _mapped_chat_interval(conn: sqlite3.Connection, digest: sqlite3.Row):
    """Map only if digest endpoint events resolve to exact chat source byte boundaries."""
    first = conn.execute("SELECT session_id,source_id,byte_start FROM events WHERE event_id=?",
                         (digest["first_event_id"],)).fetchone()
    last = conn.execute("SELECT session_id,source_id,byte_end FROM events WHERE event_id=?",
                        (digest["last_event_id"],)).fetchone()
    if first is None or last is None or first["session_id"] != last["session_id"]:
        return None
    if first["source_id"] != last["source_id"]:
        return None
    source = conn.execute("SELECT path FROM log_sources WHERE source_id=? AND session_id=?",
                          (first["source_id"], first["session_id"])).fetchone()
    if source is None:
        return None
    path = str(Path(source["path"]).expanduser().resolve())
    matches = conn.execute("""SELECT log_id,source_id FROM chat_sources
        WHERE source_path=?""", (path,)).fetchall()
    if len(matches) != 1:
        return None
    log_id, chat_source_id = matches[0]["log_id"], matches[0]["source_id"]
    session = conn.execute("SELECT agent_kind,native_session_id FROM sessions WHERE session_id=?",
                           (first["session_id"],)).fetchone()
    if session is None:
        return None
    expected_log = f"session:{session['agent_kind']}:{session['native_session_id']}"
    if log_id != expected_log:
        return None
    offsets = conn.execute("""SELECT m.seq,o.byte_start,o.byte_end FROM messages m
        JOIN chat_message_offsets o ON o.log_id=m.log_id AND o.source_id=m.source_id AND o.source_uid=m.source_uid
        WHERE m.log_id=? AND m.source_id=? ORDER BY o.byte_start,m.seq""",
        (log_id, chat_source_id)).fetchall()
    starts = [row for row in offsets if int(row["byte_start"]) == int(first["byte_start"])]
    ends = [row for row in offsets if int(row["byte_end"]) == int(last["byte_end"])]
    if len(starts) != 1 or len(ends) != 1 or int(starts[0]["seq"]) > int(ends[0]["seq"]):
        return None
    # Disallow interleaving another source inside the mapped range.
    other = conn.execute("SELECT 1 FROM messages WHERE log_id=? AND seq BETWEEN ? AND ? AND source_id<>? LIMIT 1",
                         (log_id, starts[0]["seq"], ends[0]["seq"], chat_source_id)).fetchone()
    if other:
        return None
    return log_id, int(starts[0]["seq"]), int(ends[0]["seq"])


def _legacy_digest_history(conn: sqlite3.Connection) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS legacy_digest_origins (
        knowledge_id TEXT NOT NULL, version INTEGER NOT NULL, digest_id TEXT NOT NULL,
        evidence_kind TEXT NOT NULL, session_id TEXT, project_id TEXT,
        first_event_id TEXT, last_event_id TEXT, triage_score REAL, triage_reasons TEXT,
        policy_version TEXT, created_at TEXT, mapping_status TEXT NOT NULL,
        mapping_reason TEXT NOT NULL, PRIMARY KEY(knowledge_id,version,digest_id,evidence_kind))""")
    if not (_table_exists(conn, "provenance") and _table_exists(conn, "digests")):
        return
    rows = conn.execute("""SELECT p.knowledge_id,p.version,p.digest_id,p.evidence_kind,
        d.session_id,d.project_id,d.first_event_id,d.last_event_id,d.triage_score,
        d.triage_reasons,d.policy_version,d.created_at
        FROM provenance p LEFT JOIN digests d USING(digest_id)
        ORDER BY p.knowledge_id,p.version,p.digest_id,p.evidence_kind""").fetchall()
    for row in rows:
        digest = conn.execute("SELECT * FROM digests WHERE digest_id=?", (row["digest_id"],)).fetchone()
        mapped = _mapped_chat_interval(conn, digest) if digest is not None else None
        status, reason = ("mapped", "exact_source_and_byte_boundaries") if mapped else (
            "unmapped", "missing_or_ambiguous_chat_correspondence")
        conn.execute("""INSERT OR IGNORE INTO legacy_digest_origins VALUES
            (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (row["knowledge_id"],row["version"],row["digest_id"],row["evidence_kind"],
             row["session_id"],row["project_id"],row["first_event_id"],row["last_event_id"],
             row["triage_score"],row["triage_reasons"],row["policy_version"],row["created_at"],status,reason))
        if mapped:
            conn.execute("INSERT OR IGNORE INTO chat_knowledge_origins VALUES (?,?,?,?,?)",
                         (row["knowledge_id"],row["version"],mapped[0],mapped[1],mapped[2]))


def _detach_legacy_digest_foreign_keys(conn: sqlite3.Connection) -> None:
    """Keep audit rows/IDs but remove FK dependencies before dropping digest bodies."""
    conn.execute("PRAGMA foreign_keys=OFF")
    conn.execute("BEGIN IMMEDIATE")
    try:
        # Keep proposal -> job history stable; remove digest bodies from jobs.
        conn.execute("""CREATE TABLE review_jobs_v2 (
            job_id INTEGER PRIMARY KEY, idempotency_key TEXT NOT NULL UNIQUE,
            digest_id TEXT NOT NULL, tier TEXT NOT NULL CHECK(tier IN ('judge','review','merge')),
            priority INTEGER NOT NULL, state TEXT NOT NULL CHECK(state IN ('queued','leased','completed','retry_wait','quarantined')),
            attempt INTEGER NOT NULL DEFAULT 0, lease_until TEXT, next_attempt_at TEXT,
            result TEXT, error TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            lease_token TEXT)""")
        old_cols = _column_names(conn, "review_jobs")
        target_cols = [c for c in ("job_id","idempotency_key","digest_id","tier","priority","state","attempt",
            "lease_until","next_attempt_at","created_at","updated_at","lease_token") if c in old_cols]
        cols = ",".join(f'"{c}"' for c in target_cols)
        conn.execute(f"INSERT INTO review_jobs_v2 ({cols},result,error) SELECT {cols},NULL,NULL FROM review_jobs")
        conn.execute("DROP TABLE review_jobs")
        conn.execute("ALTER TABLE review_jobs_v2 RENAME TO review_jobs")

        conn.execute("""CREATE TABLE provenance_v2 (
            knowledge_id TEXT NOT NULL, version INTEGER NOT NULL, digest_id TEXT NOT NULL,
            evidence_kind TEXT NOT NULL, PRIMARY KEY(knowledge_id,version,digest_id))""")
        conn.execute("INSERT INTO provenance_v2 SELECT knowledge_id,version,digest_id,evidence_kind FROM provenance")
        conn.execute("DROP TABLE provenance")
        conn.execute("ALTER TABLE provenance_v2 RENAME TO provenance")

        # The stable IDs and triage metadata now live in legacy_digest_origins / provenance.
        for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'ct_%'").fetchall():
            conn.execute(f'DROP TABLE "{name}"')
        conn.execute("DROP TABLE IF EXISTS digests")
        conn.execute("""UPDATE review_jobs SET
            state=CASE WHEN state IN ('queued','leased','retry_wait') THEN 'quarantined' ELSE state END,
            lease_until=NULL,lease_token=NULL,result=NULL,error=NULL""")
        conn.execute("INSERT OR REPLACE INTO meta(key,value) VALUES(?,?)", (MIGRATION_MARKER,MIGRATION_VERSION))
        violations = conn.execute("PRAGMA foreign_key_check").fetchall()
        if violations:
            raise MigrationError(f"foreign_key_check failed: {violations[:5]!r}")
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.execute("PRAGMA foreign_keys=ON")


def transform_database(path: Path) -> None:
    """Upgrade a staged DB, preserve digest provenance, and detach legacy tables."""
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        ensure_schema(conn)
        marker = conn.execute("SELECT value FROM meta WHERE key=?", (MIGRATION_MARKER,)).fetchone()
        if marker:
            if marker[0] != MIGRATION_VERSION:
                raise MigrationError(f"unsupported migration marker version: {marker[0]!r}")
            leftovers = [row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND (name='digests' OR name LIKE 'ct_%')")]
            if leftovers:
                raise MigrationError(f"migration marker conflicts with legacy tables: {leftovers!r}")
            return
        _legacy_digest_history(conn)
        conn.commit()
        _detach_legacy_digest_foreign_keys(conn)
        integrity = conn.execute("PRAGMA integrity_check").fetchone()
        if integrity is None or integrity[0] != "ok":
            raise MigrationError(f"transformed database integrity_check failed: {integrity!r}")
    finally:
        conn.close()


def prepare_migration(*, legacy_home: Path, destination: Path,
                      database_name: str = "companion.sqlite3") -> StagedMigration:
    """Build a transformed candidate from a legacy Memory home and existing COS home.

    Existing ~/.cos symlinks are copied through their target, never followed for
    activation. Existing ordinary directories are staged and retained as a
    rollback directory when activation occurs.
    """
    legacy_home = Path(os.path.abspath(legacy_home))
    destination = Path(os.path.abspath(destination))
    if legacy_home.is_symlink() or not legacy_home.is_dir():
        raise MigrationError("legacy home must be a real directory")
    if destination.exists() and not destination.is_dir() and not destination.is_symlink():
        raise MigrationError(f"destination is not a directory: {destination}")
    if destination.is_symlink():
        try:
            cos_source = destination.resolve(strict=True)
        except OSError:
            raise MigrationError("destination symlink target does not exist") from None
        if not cos_source.is_dir():
            raise MigrationError("destination symlink target must be a directory")
    elif destination.is_dir():
        cos_source = destination
    else:
        cos_source = None
    if cos_source is not None and ((cos_source / "cos.sqlite3").exists() or (cos_source / "cos.sqlite3").is_symlink()):
        raise MigrationError(f"destination database collision: {cos_source / 'cos.sqlite3'}")
    destination_fingerprint = _destination_fingerprint(destination) if cos_source is not None else None
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    sqlite_artifacts = {database_name, database_name + "-wal", database_name + "-shm",
                        database_name + "-journal"}
    legacy_fingerprint = _path_fingerprint(legacy_home, exclude_names=sqlite_artifacts)
    backup = legacy_home.with_name(legacy_home.name + ".backup")
    destination_backup = destination.with_name(destination.name + ".pre-v2")
    if backup.exists() or backup.is_symlink():
        raise MigrationError(f"backup already exists: {backup}")
    if destination_backup.exists() or destination_backup.is_symlink():
        raise MigrationError(f"destination backup already exists: {destination_backup}")
    temporary: Path | None = None
    backup_created = False
    try:
        old_db = legacy_home / database_name
        if old_db.is_symlink():
            raise MigrationError(f"legacy database cannot be a symlink: {old_db}")
        backup.mkdir(mode=0o700)  # exclusive reservation; never clean up another run's backup
        backup_created = True
        _copy_tree(legacy_home, backup,
                   exclude=sqlite_artifacts, create=False)
        backup_db = backup / database_name
        legacy_database_fingerprint = "absent"
        if old_db.exists():
            if not old_db.is_file():
                raise MigrationError(f"legacy database is not a file: {old_db}")
            _copy_sqlite(old_db, backup_db)
            legacy_database_fingerprint = _file_fingerprint(backup_db)
            check = sqlite3.connect(backup_db.resolve().as_uri() + "?mode=ro", uri=True)
            try:
                if check.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                    raise MigrationError("backup integrity_check failed")
            finally:
                check.close()
        temporary = Path(tempfile.mkdtemp(prefix=f".{destination.name}.staging-", dir=destination.parent))
        os.chmod(temporary, 0o700)
        if cos_source is not None:
            _merge_copy(cos_source, temporary)
        memory_exclude = sqlite_artifacts
        # The old Memory config takes the dedicated name in the unified home.
        for child in legacy_home.iterdir():
            if child.name in memory_exclude:
                continue
            target_name = "memory.toml" if child.name == "config.toml" else child.name
            target = temporary / target_name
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
        staged_db = temporary / "cos.sqlite3"
        if old_db.exists():
            _copy_sqlite(old_db, staged_db)
            if _file_fingerprint(staged_db) != legacy_database_fingerprint:
                raise MigrationError("legacy database content changed while staging; no cutover performed")
        else:
            fresh = sqlite3.connect(staged_db)
            try:
                ensure_schema(fresh)
                fresh.commit()
            finally:
                fresh.close()
        transform_database(staged_db)
        if _path_fingerprint(legacy_home, exclude_names=sqlite_artifacts) != legacy_fingerprint:
            raise MigrationError("legacy home changed while staging; no cutover performed")
        if old_db.exists() and _sqlite_snapshot_fingerprint(old_db) != legacy_database_fingerprint:
            raise MigrationError("legacy database content changed while staging; no cutover performed")
        if cos_source is not None and _destination_fingerprint(destination) != destination_fingerprint:
            raise MigrationError("destination changed while staging; no cutover performed")
        return StagedMigration(backup, temporary, destination, old_db, True,
                               destination_backup if cos_source is not None else None,
                               destination_fingerprint, legacy_database_fingerprint,
                               legacy_fingerprint)
    except BaseException:
        if temporary is not None:
            shutil.rmtree(temporary, ignore_errors=True)
        if backup_created and backup.exists():
            shutil.rmtree(backup, ignore_errors=True)
        raise


def restore_backup(backup: Path, destination: Path) -> None:
    """Restore a staged backup into an absent directory without overwriting data."""
    backup = Path(os.path.abspath(backup))
    destination = Path(os.path.abspath(destination))
    if backup.is_symlink() or not backup.is_dir():
        raise MigrationError("backup must be a real directory")
    if destination.exists() or destination.is_symlink():
        raise MigrationError(f"restore destination already exists: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = Path(tempfile.mkdtemp(prefix=f".{destination.name}.restore-", dir=destination.parent))
    # Copy into a separate nested directory because _copy_tree creates its target.
    staged = temporary / "restored"
    try:
        _copy_tree(backup, staged)
        restored_db = staged / "companion.sqlite3"
        if restored_db.exists():
            conn = sqlite3.connect(restored_db.resolve().as_uri() + "?mode=ro", uri=True)
            try:
                result = conn.execute("PRAGMA integrity_check").fetchone()
                if result != ("ok",):
                    raise MigrationError(f"restored database integrity_check failed: {result!r}")
            finally:
                conn.close()
        os.replace(staged, destination)
    except BaseException:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    shutil.rmtree(temporary, ignore_errors=True)


def activate_staged_migration(staged: StagedMigration) -> None:
    """Atomically install a prepared directory; refuse collisions and rollback on failure."""
    if not staged.schema_transformed:
        raise MigrationError("staged database is not schema-transformed")
    moved_old = False
    source_guard: sqlite3.Connection | None = None
    try:
        destination_exists = staged.destination.exists() or staged.destination.is_symlink()
        if staged.destination_fingerprint is None and destination_exists:
            raise MigrationError(f"destination appeared after staging: {staged.destination}")
        if staged.destination_fingerprint is not None:
            if not destination_exists or _destination_fingerprint(staged.destination) != staged.destination_fingerprint:
                raise MigrationError(f"destination changed after staging: {staged.destination}")
        artifacts = {staged.legacy_database.name, staged.legacy_database.name + "-wal",
                     staged.legacy_database.name + "-shm", staged.legacy_database.name + "-journal"}
        if staged.legacy_files_fingerprint is not None:
            if _path_fingerprint(staged.legacy_database.parent, exclude_names=artifacts) != staged.legacy_files_fingerprint:
                raise MigrationError("legacy home changed after staging; no cutover performed")
        if staged.legacy_database_fingerprint == "absent":
            if staged.legacy_database.exists() or staged.legacy_database.is_symlink():
                raise MigrationError(f"legacy database appeared after staging: {staged.legacy_database}")
        elif staged.legacy_database_fingerprint is not None:
            if not staged.legacy_database.is_file():
                raise MigrationError(f"legacy database changed after staging: {staged.legacy_database}")
            # Reserve SQLite's writer slot across the final snapshot check and atomic rename.
            # This also covers writers such as append_hint that do not use WriterLock.
            source_guard = sqlite3.connect(staged.legacy_database, timeout=0)
            source_guard.execute("BEGIN IMMEDIATE")
            if _sqlite_snapshot_fingerprint(staged.legacy_database) != staged.legacy_database_fingerprint:
                raise MigrationError(f"legacy database changed after staging: {staged.legacy_database}")
        if destination_exists:
            if staged.destination_backup is None or staged.destination_backup.exists() or staged.destination_backup.is_symlink():
                raise MigrationError(f"destination collision: {staged.destination}")
            os.replace(staged.destination, staged.destination_backup)
            moved_old = True
        os.replace(staged.staging, staged.destination)
    except BaseException:
        if staged.destination.exists() and not staged.staging.exists():
            os.replace(staged.destination, staged.staging)
        if moved_old and staged.destination_backup is not None and not staged.destination.exists():
            os.replace(staged.destination_backup, staged.destination)
        raise
    finally:
        if source_guard is not None:
            source_guard.rollback()
            source_guard.close()
