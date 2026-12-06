"""Explicit, persistent scope registrations; independent of Memory."""
from __future__ import annotations

import dataclasses
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
from datetime import datetime
from typing import Callable

from cos_orchestrator import projects
from cos_memory.config import ConfigError, validate_home

from . import procinfo, state

EXIT_LOCKED = 3


def agent_kind(info: procinfo.ProcInfo) -> str | None:
    """claude / codex / pi / antigravity from the process name, or None when it is not one of the supported agent CLIs.

    Exact names only: helpers such as codex-code-mode-host share the agent's cwd but not its lifetime.
    """
    comm = info.comm
    if comm in ("agy", "antigravity"):
        return "antigravity"
    if comm in ("claude", "codex", "pi"):
        return comm
    if info.path:
        # Claude's native installer runs ~/.local/share/claude/versions/<version>, so comm is the version.
        parts = Path(info.path).parts
        if len(parts) >= 3 and parts[-3:-1] == ("claude", "versions"):
            return "claude"
    if comm == "node" and info.argv:
        # Pi sets process.title to "pi" (argv[0]); an npm-wrapped CLI shows its script as argv[1].
        names = [os.path.basename(part) for part in info.argv[:2]]
        if "agy" in names:
            return "antigravity"
        if "pi" in names:
            return "pi"
        if len(info.argv) > 1 and info.argv[1].endswith(("/claude-code/cli.js", "/bin/claude")):
            return "claude"
        if len(info.argv) > 1 and info.argv[1].endswith(("/bin/codex.js", "/bin/codex")):
            return "codex"
    return None


def scope_dir(workspace: Path, project: str | None) -> Path:
    return projects.workspace_dir(workspace, project) if project else Path(workspace)


def _same_dir(a: str | Path, b: str | Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


# --- unregistered sessions ---------------------------------------------------------------------------------


def running_agents(*, list_pids: Callable[[], list[int]] | None = None,
                   inspect: Callable[[int], procinfo.ProcInfo] = procinfo.inspect,
                   uid: int | None = None) -> list[procinfo.ProcInfo]:
    """This user's running agent processes (read only). Raises Unverifiable if listing fails."""
    uid = os.getuid() if uid is None else uid
    found = []
    for pid in (list_pids or procinfo.list_pids)():
        try:
            info = inspect(pid)
        except (procinfo.ProcessGone, procinfo.Unverifiable):
            continue  # gone meanwhile, or another user's process: never touched
        if info.uid == uid and agent_kind(info):
            found.append(info)
    return found


def memoized(sessions: Callable[[], list[procinfo.ProcInfo]]) -> Callable[[], list[procinfo.ProcInfo]]:
    """One process scan shared by several scopes (cos status)."""
    cache: dict = {}

    def scan():
        if not cache:
            try:
                cache["value"] = sessions()
            except procinfo.Unverifiable as exc:
                cache["error"] = exc
        if "error" in cache:
            raise cache["error"]
        return cache["value"]
    return scan


def no_sessions() -> list[procinfo.ProcInfo]:
    return []


def default_sessions() -> Callable[[], list[procinfo.ProcInfo]]:
    """The process scan on macOS; elsewhere nothing can be detected (normal `cos start` is unchanged)."""
    return running_agents if procinfo.SUPPORTED else no_sessions


def _within_trees(info: procinfo.ProcInfo, roots: set[int], by_pid: dict[int, procinfo.ProcInfo],
                  inspect: Callable[[int], procinfo.ProcInfo]) -> bool:
    pid, seen = info.pid, 0
    while pid > 1 and seen < 64:
        if pid in roots:
            return True
        parent = by_pid.get(pid)
        if parent is None:
            try:
                parent = inspect(pid)
            except (procinfo.ProcessGone, procinfo.Unverifiable):
                return False
        pid, seen = parent.ppid, seen + 1
    return False


@dataclasses.dataclass(frozen=True)
class Unaccounted:
    """What the read-only scan saw in one scope's workspace. Advisory only: it cannot tell a second
    orchestrator from a worker agent started in the same folder, and it cannot see a session whose process
    does not exist right now (an idle Orca chat), so it never blocks anything."""
    found: tuple[procinfo.ProcInfo, ...] = ()      # agents with that cwd that no lock accounts for
    unchecked: tuple[procinfo.ProcInfo, ...] = ()  # own agents whose cwd could not be read
    error: str | None = None                       # the process list itself could not be read

    def __bool__(self) -> bool:
        return bool(self.found or self.unchecked or self.error)


def unaccounted(sessions: Callable[[], list[procinfo.ProcInfo]], workspace: Path, project: str | None, *,
                exclude: set[int] = frozenset(), skip: set[int] = frozenset(), with_unchecked: bool = True,
                inspect: Callable[[int], procinfo.ProcInfo] = procinfo.inspect) -> Unaccounted:
    """Agents whose cwd is this scope's COS workspace, other than the excluded pids with their descendants and
    the skipped pids themselves; topmost process of each tree only."""
    try:
        agents = sessions()
    except procinfo.Unverifiable as exc:
        return Unaccounted(error=str(exc))
    target = scope_dir(workspace, project)
    by_pid = {info.pid: info for info in agents}
    unchecked = tuple(info for info in agents if with_unchecked and not info.cwd and info.pid not in skip
                      and not _within_trees(info, set(exclude), by_pid, inspect))
    here = [info for info in agents if info.cwd and _same_dir(info.cwd, target) and info.pid not in skip]
    here = [info for info in here if not _within_trees(info, set(exclude), by_pid, inspect)]
    pids = {info.pid for info in here}
    found = tuple(info for info in here
                  if not _within_trees(dataclasses.replace(info, pid=info.ppid), pids, by_pid, inspect))
    return Unaccounted(found=found, unchecked=unchecked)


def describe_unaccounted(seen: Unaccounted, label: str) -> str:
    parts = []
    if seen.found:
        listed = "・".join(f"pid={info.pid} agent={agent_kind(info)}" for info in seen.found)
        parts.append(f"{label} の作業場所でエージェントが稼働中（{listed}）。会話登録との対応は判別できない。"
                     "登録された会話自身、同じ範囲の別のオーケストレーター、作業エージェントのどれかを確認する")
    if seen.unchecked:
        listed = "・".join(f"pid={info.pid}" for info in seen.unchecked)
        parts.append(f"作業フォルダを読めない自分のエージェント（{listed}）は判定していない")
    if seen.error:
        parts.append(f"稼働中のエージェントを確認できなかった（{seen.error}）")
    parts.append("この確認は現在のプロセスだけが対象で、停止中の会話は見えない")
    return "注意: " + "。".join(parts)


def registration_path(home: Path, scope: str, project: str | None) -> Path:
    return Path(home) / "state" / "registrations" / (state.lock_path(home, scope=scope, project=project).stem + ".json")


def _checksum(record: dict) -> str:
    payload = {key: value for key, value in record.items() if key != "checksum"}
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _valid_timestamp(value) -> bool:
    if not isinstance(value, str):
        return False
    try:
        return datetime.fromisoformat(value).utcoffset() is not None
    except ValueError:
        return False


def read_registration(home: Path, scope: str, project: str | None) -> dict | None:
    path = registration_path(home, scope, project)
    try:
        state.check_private_home(home)
        state_dir = path.parent.parent.lstat()
        if not stat.S_ISDIR(state_dir.st_mode) or state_dir.st_uid != os.getuid() or state_dir.st_mode & 0o022:
            raise PermissionError(f"unsafe state directory: {path.parent.parent}")
        directory = path.parent.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISDIR(directory.st_mode) or directory.st_uid != os.getuid() or directory.st_mode & 0o077:
        raise PermissionError(f"unsafe registration directory: {path.parent}")
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except FileNotFoundError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise PermissionError(f"unsafe registration: {path}")
        with os.fdopen(fd, "r", encoding="utf-8") as stream:
            fd = -1
            raw = stream.read()
    except UnicodeError as exc:
        raise ValueError(f"registration {path} is damaged: {exc}") from exc
    finally:
        if fd != -1:
            os.close(fd)
    try:
        record = json.loads(raw)
        if (not isinstance(record, dict) or type(record.get("version")) is not int or record.get("version") != 1
                or record.get("scope") != scope or record.get("project") != project
                or record.get("status") not in ("active", "released")
                or not _valid_timestamp(record.get("registered_at"))
                or (record.get("status") == "released" and not _valid_timestamp(record.get("released_at")))
                or set(record) != ({"version", "scope", "project", "status", "source", "session_id", "registered_at", "checksum"}
                                   | ({"released_at"} if record.get("status") == "released" else set()))
                or record.get("checksum") != _checksum(record)
                or not valid_identity(record.get("source"), record.get("session_id"))):
            raise ValueError("invalid registration fields")
    except (ValueError, UnicodeError, TypeError) as exc:
        raise ValueError(f"registration {path} is damaged: {exc}") from exc
    return record


def valid_identity(source, session_id) -> bool:
    import re
    return (isinstance(source, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}", source) is not None
            and isinstance(session_id, str) and 0 < len(session_id) <= 256
            and all(c.isprintable() and not c.isspace() for c in session_id))


def _scope(project):
    return ("project", f"project {project}") if project else ("global", "全体")


def register(*, home: Path, workspace: Path, project: str | None, source: str, session_id: str,
             clock: Callable[[], datetime]) -> int:
    if not procinfo.SUPPORTED:
        print("cos start --attach: この OS での登録は未対応", file=sys.stderr)
        return 2
    if not valid_identity(source, session_id):
        print("cos start --attach: invalid source or session ID", file=sys.stderr)
        return 2
    now = clock()
    if not _valid_timestamp(now.isoformat()):
        print("cos start --attach: タイムゾーン付き時刻が必要", file=sys.stderr)
        return 2
    if project:
        try:
            projects.load(workspace, project)
        except ValueError as exc:
            print(f"cos start --attach: {exc}", file=sys.stderr)
            return 2
    scope, label = _scope(project)
    written = False
    try:
        validate_home(home, create=True)
        with state.ScopeLock(home, scope=scope, project=project, agent=source, now=now, mode="attach", timeout=2):
            old = read_registration(home, scope, project)
            if old and old["status"] == "active":
                print(f"{label}: 登録済み {old['source']}:{old['session_id']}; 解除が必要", file=sys.stderr)
                return EXIT_LOCKED
            path = registration_path(home, scope, project)
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            _sync_directory(path.parent.parent)
            record = {"version": 1, "scope": scope, "project": project, "status": "active",
                      "source": source, "session_id": session_id, "registered_at": now.isoformat()}
            record["checksum"] = _checksum(record)
            state._write(path, record)
            written = True
            _sync_directory(path.parent)
    except state.ScopeLocked as exc:
        print(f"cos start --attach: {exc}", file=sys.stderr)
        return EXIT_LOCKED
    except (OSError, ValueError, ConfigError) as exc:
        detail = "書込済みだが同期に失敗。結果を cos status で確認" if written else "登録できない"
        print(f"cos start --attach: {detail} ({exc})", file=sys.stderr)
        return 1
    print(f"{label} に {source}:{session_id} を登録した。利用終了時に明示解除する。")
    return 0


def _sync_directory(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def release(*, home: Path, workspace: Path, project: str | None, source: str, session_id: str,
            clock: Callable[[], datetime]) -> int:
    if not procinfo.SUPPORTED:
        print("cos start --release: この OS での解除は未対応", file=sys.stderr)
        return 2
    if not valid_identity(source, session_id):
        print("cos start --release: invalid source or session ID", file=sys.stderr)
        return 2
    now = clock()
    if not _valid_timestamp(now.isoformat()):
        print("cos start --release: タイムゾーン付き時刻が必要", file=sys.stderr)
        return 2
    if project:
        try:
            projects.load(workspace, project)
        except ValueError as exc:
            try:
                registration_path(home, "project", project).lstat()
            except (FileNotFoundError, ValueError):
                print(f"cos start --release: {exc}", file=sys.stderr)
                return 2
            except OSError as error:
                print(f"cos start --release: 登録を確認できない ({error})", file=sys.stderr)
                return 1
    scope, label = _scope(project)
    written = False
    try:
        try:
            Path(home).lstat()
        except FileNotFoundError:
            print(f"{label} に登録は無い")
            return 0
        validate_home(home)
        if read_registration(home, scope, project) is None:
            try:
                state.lock_path(home, scope=scope, project=project).lstat()
            except FileNotFoundError:
                print(f"{label} に登録は無い")
                return 0
        with state.ScopeLock(home, scope=scope, project=project, agent=source, now=now, mode="release", timeout=2):
            record = read_registration(home, scope, project)
            if not record or record["status"] != "active":
                print(f"{label} に登録は無い")
                return 0
            if (record["source"], record["session_id"]) != (source, session_id):
                print(f"{label}: 指定された会話 ID が登録と一致しない", file=sys.stderr)
                return 2
            record.update(status="released", released_at=now.isoformat())
            record["checksum"] = _checksum(record)
            path = registration_path(home, scope, project)
            state._write(path, record)
            written = True
            _sync_directory(path.parent)
    except state.ScopeLocked as exc:
        print(f"cos start --release: {exc}", file=sys.stderr)
        return EXIT_LOCKED
    except (OSError, ValueError, ConfigError) as exc:
        detail = "書込済みだが同期に失敗。結果を cos status で確認" if written else "解除できない"
        print(f"cos start --release: {detail} ({exc})", file=sys.stderr)
        return 1
    print(f"{label} の {source}:{session_id} を解除した（会話は終了しない）")
    return 0
