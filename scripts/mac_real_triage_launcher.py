"""Run triage on one explicitly selected isolated DB, via a fixed macOS sandbox.

Trust boundary: this parent launcher, its runtime and macOS Seatbelt are trusted.
The sandbox permits only the selected DB/config and SQLite sidecars as input, and a
new dedicated output directory as output. This is defense in depth, not protection
against a compromised same-user process or modified launcher/runtime.
"""
from __future__ import annotations

import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import sysconfig
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent.parent
_MAX_CHILD_TIMEOUT = 120.0
_BACKUP_TIMEOUT = 15.0
_BACKUP_BUSY_TIMEOUT_MS = 100
_BACKUP_DEADLINE_EXIT_CODE = 40
_BACKUP_STATUS_ENUM = frozenset({
    "PROGRESS", "DONE", "BUSY", "LOCKED", "READONLY", "IOERR", "OTHER", "UNKNOWN",
})
_BACKUP_PROGRESS_ENUM = frozenset({
    "ADVANCED", "REPEATED", "MIXED", "INCREASED", "UNKNOWN",
})
_BACKUP_PAGE_BUCKET_ENUM = frozenset({"ZERO", "SMALL", "MEDIUM", "LARGE", "UNKNOWN"})
_SQLITE_OTHER_STATUS_CODES = frozenset({
    sqlite3.SQLITE_ERROR, sqlite3.SQLITE_INTERNAL, sqlite3.SQLITE_PERM,
    sqlite3.SQLITE_ABORT, sqlite3.SQLITE_NOMEM, sqlite3.SQLITE_INTERRUPT,
    sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTFOUND, sqlite3.SQLITE_FULL,
    sqlite3.SQLITE_CANTOPEN, sqlite3.SQLITE_PROTOCOL, sqlite3.SQLITE_EMPTY,
    sqlite3.SQLITE_SCHEMA, sqlite3.SQLITE_TOOBIG, sqlite3.SQLITE_CONSTRAINT,
    sqlite3.SQLITE_MISMATCH, sqlite3.SQLITE_MISUSE, sqlite3.SQLITE_NOLFS,
    sqlite3.SQLITE_AUTH, sqlite3.SQLITE_FORMAT, sqlite3.SQLITE_RANGE,
    sqlite3.SQLITE_NOTADB, sqlite3.SQLITE_NOTICE, sqlite3.SQLITE_WARNING,
    sqlite3.SQLITE_ROW,
})

# These numeric child statuses are the only diagnostic channel across Seatbelt.
_STAGE_CODES = {
    "output-open": 31, "source-open": 32, "backup": 33, "config": 34,
    "triage": 35, "commit": 36, "close": 37, "unknown": 39,
}
_CODE_STAGES = {code: stage for stage, code in _STAGE_CODES.items()}
_HEARTBEAT_STAGES = frozenset(_STAGE_CODES)


def _sqlite_backup_status(status: object) -> str:
    """Reduce SQLite callback status to a fixed, non-sensitive enum."""
    if not isinstance(status, int) or isinstance(status, bool):
        return "UNKNOWN"
    primary = status & 0xFF  # extended result codes share SQLite's primary low byte
    if primary == sqlite3.SQLITE_OK:
        return "PROGRESS"
    if primary == sqlite3.SQLITE_DONE:
        return "DONE"
    if primary == sqlite3.SQLITE_BUSY:
        return "BUSY"
    if primary == sqlite3.SQLITE_LOCKED:
        return "LOCKED"
    if primary == sqlite3.SQLITE_READONLY:
        return "READONLY"
    if primary == sqlite3.SQLITE_IOERR:
        return "IOERR"
    if primary in _SQLITE_OTHER_STATUS_CODES:
        return "OTHER"
    return "UNKNOWN"


@dataclass(frozen=True)
class _BackupDiagnostic:
    status: str = "UNKNOWN"
    progress: str = "UNKNOWN"
    first_remaining: str = "UNKNOWN"
    first_total: str = "UNKNOWN"
    last_remaining: str = "UNKNOWN"
    last_total: str = "UNKNOWN"


def _sanitize_backup_diagnostic(diagnostic: _BackupDiagnostic) -> _BackupDiagnostic:
    def allowed(value: object, choices: frozenset[str]) -> str:
        return value if isinstance(value, str) and value in choices else "UNKNOWN"

    return _BackupDiagnostic(
        allowed(diagnostic.status, _BACKUP_STATUS_ENUM),
        allowed(diagnostic.progress, _BACKUP_PROGRESS_ENUM),
        allowed(diagnostic.first_remaining, _BACKUP_PAGE_BUCKET_ENUM),
        allowed(diagnostic.first_total, _BACKUP_PAGE_BUCKET_ENUM),
        allowed(diagnostic.last_remaining, _BACKUP_PAGE_BUCKET_ENUM),
        allowed(diagnostic.last_total, _BACKUP_PAGE_BUCKET_ENUM),
    )


def _page_count_bucket(value: object) -> str:
    # Fixed coarse bands: zero, 1-255, 256-65535, and 65536+ pages.
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        return "UNKNOWN"
    if value == 0:
        return "ZERO"
    if value <= 255:
        return "SMALL"
    if value <= 65535:
        return "MEDIUM"
    return "LARGE"


class _BackupProgress:
    """Keep exact counts private; expose only fixed status and coarse buckets."""

    def __init__(self):
        self.calls = 0
        self.status = "UNKNOWN"
        self.first_remaining: int | None = None
        self.first_total: int | None = None
        self.last_remaining: int | None = None
        self.last_total: int | None = None
        self.previous_remaining: int | None = None
        self.saw_advance = False
        self.saw_repeat = False
        self.saw_increase = False

    def observe(self, status: object, remaining: object, total: object) -> None:
        self.calls += 1
        self.status = _sqlite_backup_status(status)
        remaining_value = remaining if type(remaining) is int and remaining >= 0 else None
        total_value = total if type(total) is int and total >= 0 else None
        if self.calls == 1:
            self.first_remaining, self.first_total = remaining_value, total_value
        if remaining_value is not None and self.previous_remaining is not None:
            if remaining_value < self.previous_remaining:
                self.saw_advance = True
            elif remaining_value > self.previous_remaining:
                self.saw_increase = True
            else:
                self.saw_repeat = True
        self.previous_remaining = remaining_value
        self.last_remaining, self.last_total = remaining_value, total_value

    def diagnostic(self) -> _BackupDiagnostic:
        if self.calls == 0:
            return _BackupDiagnostic()
        progress = "UNKNOWN"
        if self.saw_increase:
            progress = "INCREASED"
        elif self.saw_advance and self.saw_repeat:
            progress = "MIXED"
        elif self.saw_advance:
            progress = "ADVANCED"
        elif self.saw_repeat:
            progress = "REPEATED"
        return _BackupDiagnostic(
            self.status, progress,
            _page_count_bucket(self.first_remaining), _page_count_bucket(self.first_total),
            _page_count_bucket(self.last_remaining), _page_count_bucket(self.last_total),
        )


class _BackupDeadlineExceeded(TimeoutError):
    def __init__(self, diagnostic: _BackupDiagnostic):
        self.diagnostic = _sanitize_backup_diagnostic(diagnostic)


class TriageStageError(RuntimeError):
    """Fixed, non-sensitive parent-side diagnostic."""

    def __init__(self, stage: str, *, timed_out: bool = False,
                 backup_diagnostic: _BackupDiagnostic | None = None):
        self.stage = stage if stage in _STAGE_CODES else "unknown"
        self.timed_out = timed_out
        self.backup_diagnostic = (_sanitize_backup_diagnostic(backup_diagnostic)
                                  if self.stage == "backup" and
                                  isinstance(backup_diagnostic, _BackupDiagnostic) else None)
        self.backup_status = (self.backup_diagnostic.status if self.backup_diagnostic else None)
        self.exit_code = (_BACKUP_DEADLINE_EXIT_CODE if self.stage == "backup" and timed_out
                          else _STAGE_CODES[self.stage])
        result = "timed out" if timed_out else "failed"
        suffix = ""
        if self.backup_diagnostic is not None:
            diagnostic = self.backup_diagnostic
            suffix = (f" sqlite_status={diagnostic.status} backup_progress={diagnostic.progress}"
                      f" remaining={diagnostic.first_remaining}->{diagnostic.last_remaining}"
                      f" total={diagnostic.first_total}->{diagnostic.last_total}")
        super().__init__(f"sandbox child {result} at stage={self.stage}{suffix}")


def _stage_call(stage: str, operation):
    try:
        return operation()
    except _BackupDeadlineExceeded as exc:
        raise TriageStageError(stage, timed_out=True,
                               backup_diagnostic=exc.diagnostic) from None
    except BaseException:
        raise TriageStageError(stage) from None


def _backup_with_deadline(origin: sqlite3.Connection, destination: sqlite3.Connection,
                          *, timeout: float = _BACKUP_TIMEOUT,
                          _progress_observer=None) -> None:
    """Bound SQLite busy/locked retries; progress communicates no DB contents."""
    if timeout <= 0:
        raise ValueError("invalid backup timeout")
    # Busy handlers are connection-local. A short wait lets the progress callback
    # enforce one absolute deadline instead of sleeping SQLite's default 5 seconds.
    origin.execute(f"PRAGMA busy_timeout={_BACKUP_BUSY_TIMEOUT_MS}")
    destination.execute(f"PRAGMA busy_timeout={_BACKUP_BUSY_TIMEOUT_MS}")
    deadline = time.monotonic() + timeout

    # Pin a read snapshot for WAL sources. Without it, SQLite's backup loop can
    # repeatedly report SQLITE_OK with unchanged remaining pages on a static,
    # read-only WAL source; BEGIN/metadata read stabilizes the snapshot only.
    try:
        journal_mode = origin.execute("PRAGMA journal_mode").fetchone()
    except sqlite3.Error:
        # A rollback-journal lock may block even this metadata query; let the
        # ordinary backup path report its bounded busy/locked status instead.
        journal_mode = None
    if journal_mode and str(journal_mode[0]).lower() == "wal":
        origin.execute("BEGIN")
        origin.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone()

    progress = _BackupProgress()

    def check_deadline(status: int, remaining: int, total: int) -> None:
        progress.observe(status, remaining, total)
        if _progress_observer is not None:
            _progress_observer(progress.diagnostic())
        if time.monotonic() >= deadline:
            raise _BackupDeadlineExceeded(progress.diagnostic())

    origin.backup(destination, pages=128, progress=check_deadline, sleep=0.01)


def _write_stage(output: Path, stage: str) -> None:
    """Atomically publish one allowlisted token; never serialize arbitrary errors."""
    if stage not in _HEARTBEAT_STAGES:
        stage = "unknown"
    marker = output / ".stage"
    temporary = output / ".stage.tmp"
    with temporary.open("w", encoding="ascii") as stream:
        stream.write(stage + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, marker)


def _read_stage(output: Path) -> str:
    try:
        with (output / ".stage").open("rb") as stream:
            token = stream.read(64).decode("ascii").strip()
    except (OSError, UnicodeError):
        return "unknown"
    return token if token in _HEARTBEAT_STAGES else "unknown"


def _write_backup_diagnostic(output: Path, diagnostic: _BackupDiagnostic) -> None:
    """Publish only six fixed enum tokens; never serialize raw SQLite values."""
    safe = _sanitize_backup_diagnostic(diagnostic)
    fields = (safe.status, safe.progress, safe.first_remaining, safe.first_total,
              safe.last_remaining, safe.last_total)
    temporary = output / ".backup-status.tmp"
    with temporary.open("w", encoding="ascii") as stream:
        stream.write("\n".join(fields) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, output / ".backup-status")


def _read_backup_diagnostic(output: Path) -> _BackupDiagnostic:
    try:
        with (output / ".backup-status").open("rb") as stream:
            lines = stream.read(128).decode("ascii").splitlines()
    except (OSError, UnicodeError):
        return _BackupDiagnostic()
    if len(lines) != 6:
        return _BackupDiagnostic()
    return _sanitize_backup_diagnostic(_BackupDiagnostic(*lines))


def _write_backup_status(output: Path, status: str) -> None:
    """Compatibility test seam: write status with all other fields unknown."""
    _write_backup_diagnostic(output, _BackupDiagnostic(status=status))


def _read_backup_status(output: Path) -> str:
    return _read_backup_diagnostic(output).status


def _child_error(returncode: int, output: Path) -> TriageStageError:
    if returncode == _BACKUP_DEADLINE_EXIT_CODE:
        return TriageStageError("backup", timed_out=True,
                                backup_diagnostic=_read_backup_diagnostic(output))
    return TriageStageError(_CODE_STAGES.get(returncode, "unknown"))


def _clear_stage(output: Path) -> None:
    for name in (".stage", ".stage.tmp", ".backup-status", ".backup-status.tmp"):
        try:
            (output / name).unlink(missing_ok=True)
        except OSError:
            pass


def _quoted(path: Path) -> str:
    # Preserve macOS aliases such as /var -> /private/var: Seatbelt evaluates
    # the path spelling used by the process, which may differ from realpath().
    value = os.path.abspath(os.fspath(path))
    if not value or any(not (c.isascii() and (c.isalnum() or c in "_./-")) for c in value):
        raise ValueError("unsafe path for sandbox profile")
    return '"' + value + '"'


def _profile(source: Path, config: Path, output: Path) -> str:
    prefix = Path(sys.prefix).resolve(strict=True)
    stdlib = Path(sysconfig.get_path("stdlib")).resolve(strict=True)
    purelib = Path(sysconfig.get_path("purelib")).resolve(strict=True)
    if not stdlib.is_dir() or not purelib.is_dir() or not stdlib.is_relative_to(prefix) or not purelib.is_relative_to(prefix):
        raise RuntimeError("unrecognized Python runtime")
    runtime_dirs = (stdlib, purelib, ROOT / "src", Path("/System/Library"), Path("/usr/lib"), Path("/dev"))
    targets = (Path(sys.executable).resolve(strict=True), Path(__file__).resolve(strict=True), source, config)
    lines = ["(version 1)", "(deny default)", "(allow process*)", "(allow sysctl-read)"]
    for directory in runtime_dirs:
        if directory.is_dir():
            lines.append(f"(allow file-read* (subpath {_quoted(directory)}))")
    # Literal ancestors grant traversal only; no source/config containing directory.
    ancestors = {p for target in targets for p in target.resolve().parents}
    ancestors.update(output.parents)
    ancestors.update(output.resolve().parents)
    for parent in sorted(ancestors, key=str):
        lines.append(f"(allow file-read* (literal {_quoted(parent)}))")
    for path in targets:
        lines.append(f"(allow file-read* (literal {_quoted(path)}))")
    for suffix in ("-wal", "-shm", "-journal"):
        lines.append(f'(allow file-read* (literal {_quoted(Path(str(source) + suffix))}))')
    # Grant writes only below the dedicated DB output directory (and its
    # /var-/private/var spelling alias). Its parent is traversal-only, never writable.
    write_roots = {output, output.resolve()}
    lines.extend(f"(allow file-read* (subpath {_quoted(path)}))"
                 for path in sorted({output, output.resolve()}, key=str))
    lines.extend(f"(allow file-write* (subpath {_quoted(path)}))" for path in sorted(write_roots, key=str))
    lines.append("(deny network*)")
    return "\n".join(lines) + "\n"


def _child(source: Path, config: Path, output: Path, *, _backup_fn=None, _triage_fn=None) -> None:
    """Run one sandbox child; only fixed stage codes can escape to the parent.

    _triage_fn is a private synthetic-test seam and is never populated by CLI input.
    """
    sys.path.insert(0, str(ROOT / "src"))
    from ai_companion.config import load_config
    from ai_companion.store.digests import triage_events

    backup_fn = _backup_fn or _backup_with_deadline
    triage_fn = _triage_fn or triage_events
    _write_stage(output, "output-open")
    destination = _stage_call("output-open", lambda: sqlite3.connect(output / "triage.sqlite3"))
    try:
        uri = "file:" + quote(str(source.resolve())) + "?mode=ro"
        _write_stage(output, "source-open")
        origin = _stage_call("source-open", lambda: sqlite3.connect(uri, uri=True, timeout=5))
        try:
            _write_stage(output, "backup")
            try:
                _stage_call("backup", lambda: backup_fn(origin, destination))
            except TriageStageError as exc:
                if exc.backup_diagnostic is not None:
                    try:
                        _write_backup_diagnostic(output, exc.backup_diagnostic)
                    except BaseException:
                        pass
                raise
        finally:
            _write_stage(output, "close")
            _stage_call("close", origin.close)
        destination.row_factory = sqlite3.Row
        _write_stage(output, "config")
        cfg = _stage_call("config", lambda: load_config(config))
        phase = ["triage"]
        _write_stage(output, "triage")

        def note_commit(statement: str) -> None:
            if statement.lstrip().rstrip(";").upper() == "COMMIT":
                phase[0] = "commit"
                try:
                    _write_stage(output, "commit")
                except BaseException:
                    pass

        _stage_call("triage", lambda: destination.set_trace_callback(note_commit))
        try:
            report = triage_fn(destination, cfg.projects)
        except BaseException:
            raise TriageStageError(phase[0]) from None
        finally:
            _stage_call("triage", lambda: destination.set_trace_callback(None))
        _write_stage(output, "triage")
        if report.get("segments", 0) < 0 or destination.execute(
                "SELECT 1 FROM digests WHERE project_id='global' LIMIT 1").fetchone():
            raise TriageStageError("triage")
    finally:
        _write_stage(output, "close")
        _stage_call("close", destination.close)


def _run_child_process(command: list[str], env: dict[str, str], timeout: float, output: Path) -> int:
    """Run in a fresh session; timeout kills its group, not descendants that detach."""
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, env=env, start_new_session=True)
    try:
        process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except OSError:
            # Reap our direct child even if group signaling fails; do not claim
            # that descendants were terminated when the OS rejected killpg.
            try:
                process.kill()
            except ProcessLookupError:
                pass
            process.communicate()
            raise RuntimeError("sandbox process-group termination failed") from None
        process.communicate()  # wait/reap the direct child after group SIGKILL
        raise TriageStageError(_read_stage(output), timed_out=True) from None
    return process.returncode


def run(source: Path, config: Path, output: Path, timeout: float = 120) -> str:
    if sys.platform != "darwin":
        raise RuntimeError("macOS sandbox unavailable; refusing unsandboxed execution")
    sandbox = shutil.which("sandbox-exec")
    if not sandbox:
        raise RuntimeError("sandbox-exec unavailable")
    if timeout <= 0 or timeout > _MAX_CHILD_TIMEOUT or source.is_symlink() or config.is_symlink() or output.is_symlink():
        raise ValueError("invalid path or timeout")
    source = source.resolve(strict=True)
    config = config.resolve(strict=True)
    if not source.is_file() or not config.is_file() or source == config:
        raise ValueError("source DB and config must be distinct regular files")
    if any(Path(str(source) + suffix).is_symlink() for suffix in ("-wal", "-shm", "-journal")):
        raise ValueError("SQLite sidecar symlinks are not accepted")
    # Use a fresh mode-0700 workspace and nested output dir. The sandbox grants
    # writes only below the nested DB output, never to this workspace or its parent.
    output.mkdir(mode=0o700, parents=False, exist_ok=False)
    output = Path(os.path.abspath(os.fspath(output)))
    if source.is_relative_to(output.resolve(strict=True)) or config.is_relative_to(output.resolve(strict=True)):
        raise ValueError("output must not contain an input")
    database_dir = output / "triage"
    database_dir.mkdir(mode=0o700)
    profile_dir = tempfile.mkdtemp(prefix="real-triage-profile-")
    profile = Path(profile_dir) / "policy.sb"
    try:
        profile.write_text(_profile(source, config, database_dir), encoding="ascii")
        env = {"PATH": "/usr/bin:/bin", "HOME": str(output), "TMPDIR": str(output),
               "PYTHONDONTWRITEBYTECODE": "1"}
        # The only supported child entry is this fixed inline program, launched
        # here with the already-validated three paths; the public script has no
        # child switch. This is not intended to defend against deliberate Python.
        child_code = ("import sys\nfrom pathlib import Path\n"
                      "sys.path.insert(0, sys.argv[1])\n"
                      "from mac_real_triage_launcher import _child, TriageStageError\n"
                      "try:\n    _child(Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4]))\n"
                      "except TriageStageError as e:\n    sys.exit(e.exit_code)\n"
                      "except BaseException:\n    sys.exit(39)\n")
        command = [sandbox, "-f", str(profile), str(Path(sys.executable).resolve(strict=True)),
                   "-B", "-S", "-c", child_code, str(Path(__file__).resolve(strict=True).parent),
                   str(source), str(config), str(database_dir)]
        try:
            returncode = _run_child_process(command, env, timeout, database_dir)
        except TriageStageError:
            raise
        except OSError:
            raise TriageStageError("unknown") from None
        if returncode:
            raise _child_error(returncode, database_dir)
        if not (database_dir / "triage.sqlite3").is_file():
            raise TriageStageError("child")
    finally:
        _clear_stage(database_dir)
        shutil.rmtree(profile_dir, ignore_errors=True)
    return "triage completed in a fresh isolated DB; child output suppressed"


def main() -> int:
    if len(sys.argv) == 2 and sys.argv[1] == "--child":
        return 2
    if len(sys.argv) != 4:
        return 2
    try:
        print(run(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])))
        return 0
    except TriageStageError as exc:
        print(f"FAIL CLOSED: {exc}", file=sys.stderr)
        return 1
    except BaseException:
        print("FAIL CLOSED: sandbox triage failed; details suppressed", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
