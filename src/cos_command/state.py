"""Launch history under COS_HOME/state: one JSON record per launch, replaced atomically.

A record is written as "starting" before the agent CLI is run, so a crash between the launch and the final
write leaves a visible unknown outcome instead of no trace. Retention is not decided (design §12): every
record has its own file, so concurrent runs never share a file and none is rotated.

One orchestrator per scope: `ScopeLock` holds an OS lock (flock) on COS_HOME/state/locks/<scope>.lock while
the agent runs; the OS releases it when the process ends, so a crash never leaves a stale lock.
Persistent session registrations use the same scope lock while reading or updating their separate records.
"""
from __future__ import annotations

from datetime import datetime, timezone
import fcntl
import json
import os
import stat
from pathlib import Path
import tempfile
import time
import uuid

from cos_orchestrator.projects import SLUG

STARTING, STARTED, FAILED, UNKNOWN = "starting", "started", "failed", "unknown"
# starting means the final write never happened, so it is reported like unknown.
UNCERTAIN = frozenset({STARTING, UNKNOWN})
LOCK_INFO_KEYS = ("mode", "pid", "agent", "started_at")


def launches_dir(home: Path) -> Path:
    return Path(home) / "state" / "launches"


def _write(path: Path, record: dict) -> None:
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, prefix=".tmp-", delete=False) as out:
        staged = Path(out.name)
        try:
            json.dump(record, out, ensure_ascii=False, indent=2)
            out.write("\n")
            out.flush()
            os.fsync(out.fileno())
        except BaseException:
            staged.unlink(missing_ok=True)
            raise
    try:
        os.chmod(staged, 0o600)
        os.replace(staged, path)
    except BaseException:
        staged.unlink(missing_ok=True)
        raise


def begin(home: Path, *, agent: str, command: list[str], now: datetime | None = None,
          scope: str | None = None, project: str | None = None) -> Path:
    """Create the record before launching; raises OSError when it cannot be saved."""
    now = now or datetime.now(timezone.utc)
    directory = launches_dir(home)
    Path(home).mkdir(mode=0o700, parents=True, exist_ok=True)
    (Path(home) / "state").mkdir(mode=0o700, exist_ok=True)
    directory.mkdir(mode=0o700, exist_ok=True)
    path = directory / f"{now.strftime('%Y%m%dT%H%M%S%fZ')}-{uuid.uuid4().hex[:8]}.json"
    record: dict = {
        "schema_version": 1,
        "started_at": now.isoformat(),
        "agent": agent,
        "command": command,
        "result": STARTING,
    }
    if scope is not None:
        record["scope"] = scope
    if project is not None:
        record["project"] = project
    _write(path, record)
    return path


def finish(path: Path, **fields) -> dict:
    """Merge the outcome (result, note) into the record."""
    record = json.loads(Path(path).read_text(encoding="utf-8"))
    record.update({key: value for key, value in fields.items() if value is not None})
    _write(Path(path), record)
    return record


def last(home: Path, *, scope: str | None = None, project: str | None = None) -> dict | None:
    """Newest readable record matching scope/project (or newest overall when both omitted)."""
    directory = launches_dir(home)
    if not directory.is_dir():
        return None
    for path in sorted(directory.glob("*.json"), reverse=True):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not (isinstance(record, dict) and isinstance(record.get("started_at"), str)):
            continue
        if scope is not None and (record.get("scope") != scope or record.get("project") != project):
            continue
        if scope is None and project is not None and record.get("project") != project:
            continue
        return record
    return None


def describe(record: dict, now: datetime | None = None) -> str:
    """One line for the previous launch; an uncertain result tells the reader to check that session."""
    now = now or datetime.now(timezone.utc)
    try:
        started = datetime.fromisoformat(record["started_at"])
        when = f"{started.astimezone().strftime('%Y-%m-%d %H:%M')}（{(now - started).total_seconds() / 3600:.1f} 時間前）"
    except (KeyError, ValueError, TypeError):
        when = "時刻不明"
    result = record.get("result")
    parts = [record.get("agent", "?"), f"結果 {result or '不明'}"]
    line = f"前回起動: {when} " + " ".join(parts)
    if result in UNCERTAIN or result is None:
        line += "（結果不明: 前回のセッションを確認する。自動では再起動しない）"
    return line


class ScopeLocked(RuntimeError):
    """Another `cos start` or registration holds this scope; `info` is what its lock file says."""

    def __init__(self, scope: str, project: str | None, info: dict):
        self.scope, self.project, self.info = scope, project, info
        target = f"project {project}" if project else "全体"
        details = " ".join(f"{key}={info[key]}" for key in ("pid", "agent", "started_at") if key in info)
        super().__init__(f"{target} の範囲ロックは使用中" + (f"（参考: {details}）" if details else ""))


def lock_path(home: Path, *, scope: str, project: str | None = None) -> Path:
    if scope == "global" and project is None:
        name = "global.lock"
    elif scope == "project" and isinstance(project, str) and SLUG.fullmatch(project):
        name = f"project-{project}.lock"
    else:
        raise ValueError(f"invalid lock scope {scope!r} / project {project!r}")
    return Path(home) / "state" / "locks" / name


def check_private_home(home: Path) -> None:
    info = Path(home).lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise PermissionError(f"COS_HOME must be a private directory owned by this user: {home}")


def _read_info(fd: int) -> dict:
    """What a lock file says; anything unreadable or malformed reads as nothing."""
    try:
        os.lseek(fd, 0, os.SEEK_SET)
        raw = os.read(fd, 65536)
        info = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(info, dict):
        return {}
    return {key: info[key] for key in LOCK_INFO_KEYS if isinstance(info.get(key), (str, int))}


def write_lock_info(fd: int, info: dict) -> None:
    """Replace what the held lock file says (display and --release only; exclusion is the flock itself).

    One positioned write padded with spaces over the old length, then a truncate: a concurrent reader sees
    either the old or the new JSON (trailing spaces are valid JSON whitespace), never an empty file.
    """
    data = (json.dumps({"schema_version": 1, **info}, ensure_ascii=False) + "\n").encode("utf-8")
    old_size = os.fstat(fd).st_size
    os.pwrite(fd, data + b" " * max(0, old_size - len(data)), 0)
    os.ftruncate(fd, max(len(data), old_size))


class ScopeLock:
    """Exclusive scope lock, retrying up to timeout; raises ScopeLocked if still held."""

    def __init__(self, home: Path, *, scope: str, project: str | None = None, agent: str,
                 now: datetime | None = None, mode: str = "start", timeout: float = 0):
        self.path = lock_path(home, scope=scope, project=project)
        self.scope, self.project, self.agent, self.now, self.mode = scope, project, agent, now, mode
        self.fd: int | None = None
        self.timeout = timeout

    def __enter__(self) -> "ScopeLock":
        home = self.path.parent.parent.parent
        home.mkdir(mode=0o700, parents=True, exist_ok=True)
        check_private_home(home)
        (home / "state").mkdir(mode=0o700, exist_ok=True)
        parent = (home / "state").lstat()
        if not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.getuid() or parent.st_mode & 0o022:
            raise PermissionError("state directory must be owned by this user and not group/world writable")
        self.path.parent.mkdir(mode=0o700, exist_ok=True)
        directory = self.path.parent.lstat()
        if not stat.S_ISDIR(directory.st_mode) or directory.st_uid != os.getuid() or directory.st_mode & 0o022:
            raise PermissionError("scope lock directory must be owned by this user and not group/world writable")
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0), 0o600)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
                raise PermissionError("unsafe scope lock file")
            os.set_inheritable(fd, False)  # the agent CLI must not keep the lock after cos exits
            deadline = time.monotonic() + self.timeout
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise ScopeLocked(self.scope, self.project, _read_info(fd)) from None
                    time.sleep(min(0.02, max(0, deadline - time.monotonic())))
            write_lock_info(fd, {"mode": self.mode, "pid": os.getpid(), "scope": self.scope, "project": self.project,
                                 "agent": self.agent,
                                 "started_at": (self.now or datetime.now(timezone.utc)).isoformat()})
        except BaseException:
            os.close(fd)
            raise
        self.fd = fd
        return self

    def __exit__(self, *exc) -> None:
        if self.fd is not None:
            try:
                fcntl.flock(self.fd, fcntl.LOCK_UN)
            finally:
                os.close(self.fd)
                self.fd = None


def active_lock(home: Path, *, scope: str, project: str | None = None) -> dict | None:
    """Lock file info when a `cos start` holds this scope right now, else None. Never creates a file."""
    try:
        fd = os.open(lock_path(home, scope=scope, project=project), os.O_RDONLY | getattr(os, "O_CLOEXEC", 0))
    except (OSError, ValueError):
        return None
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return _read_info(fd)
        except OSError:
            return None
        fcntl.flock(fd, fcntl.LOCK_UN)
        return None
    finally:
        os.close(fd)
