"""Explicit, persistent scope registrations; independent of Memory."""
from __future__ import annotations

import dataclasses
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
from datetime import datetime, timezone
from typing import Callable

from cos_orchestrator import projects

from . import procinfo, state

EXIT_LOCKED = 3


def agent_kind(info: procinfo.ProcInfo) -> str | None:
    """claude / codex / pi from the process name, or None when it is not one of the supported agent CLIs.

    Exact names only: helpers such as codex-code-mode-host share the agent's cwd but not its lifetime.
    """
    comm = info.comm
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
    """This user's running claude / codex / pi processes (read only). Raises Unverifiable if listing fails."""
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
        parts.append(f"{label} の作業場所で cos start・登録の外にあるエージェントが稼働中（{listed}）。"
                     "それがオーケストレーターなら二重になる: 使い続けるなら利用者が会話 ID を確認し "
                     "で会話 ID を確認して登録し、使わないなら終了する。同じフォルダで動かした作業エージェント（Worker）"
                     "なら問題ない")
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


def read_registration(home: Path, scope: str, project: str | None) -> dict | None:
    path = registration_path(home, scope, project)
    try:
        directory = path.parent.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISDIR(directory.st_mode) or directory.st_uid != os.getuid() or directory.st_mode & 0o022:
        raise PermissionError(f"unsafe registration directory: {path.parent}")
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except FileNotFoundError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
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
        if (not isinstance(record, dict) or record.get("version") != 1
                or record.get("scope") != scope or record.get("project") != project
                or record.get("status") not in ("active", "released")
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
    if project:
        try:
            projects.load(workspace, project)
        except ValueError as exc:
            print(f"cos start --attach: {exc}", file=sys.stderr)
            return 2
    scope, label = _scope(project)
    try:
        with state.ScopeLock(home, scope=scope, project=project, agent=source, now=clock(), mode="attach"):
            old = read_registration(home, scope, project)
            if old and old["status"] == "active":
                print(f"{label}: 登録済み {old['source']}:{old['session_id']}; 解除が必要", file=sys.stderr)
                return EXIT_LOCKED
            path = registration_path(home, scope, project)
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            _sync_directory(path.parent.parent)
            record = {"version": 1, "scope": scope, "project": project, "status": "active",
                      "source": source, "session_id": session_id, "registered_at": clock().isoformat()}
            record["checksum"] = _checksum(record)
            state._write(path, record)
            _sync_directory(path.parent)
    except state.ScopeLocked as exc:
        print(f"cos start --attach: {exc}", file=sys.stderr)
        return EXIT_LOCKED
    except (OSError, ValueError) as exc:
        print(f"cos start --attach: 登録できない ({exc})", file=sys.stderr)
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
    scope, label = _scope(project)
    try:
        with state.ScopeLock(home, scope=scope, project=project, agent=source, now=clock(), mode="release"):
            record = read_registration(home, scope, project)
            if not record or record["status"] != "active":
                print(f"{label} に登録は無い")
                return 0
            if (record["source"], record["session_id"]) != (source, session_id):
                print(f"{label}: 指定された会話 ID が登録と一致しない", file=sys.stderr)
                return 2
            record.update(status="released", released_at=clock().isoformat())
            record["checksum"] = _checksum(record)
            path = registration_path(home, scope, project)
            state._write(path, record)
            _sync_directory(path.parent)
    except state.ScopeLocked as exc:
        print(f"cos start --release: {exc}", file=sys.stderr)
        return EXIT_LOCKED
    except (OSError, ValueError) as exc:
        print(f"cos start --release: 解除できない ({exc})", file=sys.stderr)
        return 1
    print(f"{label} の {source}:{session_id} を解除した（会話は終了しない）")
    return 0
