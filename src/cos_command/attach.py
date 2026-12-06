"""`cos start --attach` / `--release`: register a resumed orchestrator session that `cos start` did not launch.

A registration holds the same scope lock (COS_HOME/state/locks/<scope>.lock) as `cos start`, so `cos start` and
registrations exclude each other. The lock is held by a detached guard process that watches the explicitly named
agent process (pid + start time, so a reused pid is never mistaken for it) with kqueue NOTE_EXIT and lets the lock
go when that process ends. A registration therefore lasts exactly as long as that OS process: a session that is
re-created (a new process, even for the same conversation) must be registered again.

Fail closed: if the guard dies while the agent lives, the OS drops the flock, so `cos start` and `--attach` also
check the newest attach records under the lock and refuse while a registered agent is alive or cannot be checked.

Registration is separate from COS Memory: nothing here reads or writes Memory settings, approvals, hooks or the DB,
and no rules are placed. macOS only; elsewhere --attach/--release refuse (exit 2) and `cos start` is unchanged.
"""
from __future__ import annotations

import dataclasses
import json
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from typing import Callable

from cos_orchestrator import projects

from . import procinfo, state

EXIT_LOCKED = 3
_CRITICAL_SIGNALS = {signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT, signal.SIGTSTP}
READY_TIMEOUT = 10.0
RELEASE_TIMEOUT = 5.0
AGENTS = ("claude", "codex", "pi")


class TargetError(ValueError):
    """The named process cannot be registered for this scope (exit 2)."""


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


def check_target(info: procinfo.ProcInfo, *, workspace: Path, project: str | None, agent: str | None,
                 uid: int) -> str:
    """The agent kind when info is a registrable orchestrator for this scope; raises TargetError otherwise."""
    if info.uid != uid:
        raise TargetError(f"pid {info.pid} は別ユーザーのプロセス")
    kind = agent_kind(info)
    if kind is None:
        raise TargetError(f"pid {info.pid}（{info.comm}）は対応エージェント（{', '.join(AGENTS)}）ではない")
    if agent and agent != kind:
        raise TargetError(f"pid {info.pid} は {kind}（--agent {agent} と不一致）")
    expected = scope_dir(workspace, project)
    if info.cwd is None:
        raise TargetError(f"pid {info.pid} の作業フォルダを確認できない")
    if not _same_dir(info.cwd, expected):
        label = f"project {project}" if project else "全体"
        raise TargetError(f"pid {info.pid} の作業フォルダ {info.cwd} は {label} の作業場所 {expected} ではない"
                          "（COS 作業場所で動くオーケストレーターだけを登録できる）")
    return kind


def ancestors(start: int, inspect: Callable[[int], procinfo.ProcInfo], limit: int = 64):
    """This process's ancestors, nearest first; stops quietly at anything unreadable."""
    pid = start
    for _ in range(limit):
        if pid <= 1:
            return
        try:
            info = inspect(pid)
        except (procinfo.ProcessGone, procinfo.Unverifiable):
            return
        yield info
        pid = info.ppid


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
                     "それがオーケストレーターなら二重になる: 使い続けるならそのセッションの中で cos start --attach --print "
                     "で自分の pid を確かめてから登録し、使わないなら終了する。同じフォルダで動かした作業エージェント（Worker）"
                     "なら問題ない")
    if seen.unchecked:
        listed = "・".join(f"pid={info.pid}" for info in seen.unchecked)
        parts.append(f"作業フォルダを読めない自分のエージェント（{listed}）は判定していない")
    if seen.error:
        parts.append(f"稼働中のエージェントを確認できなかった（{seen.error}）")
    parts.append("この確認はいま動いているプロセスだけが対象で、プロセスが無い間の Orca チャットなどは見えない")
    return "注意: " + "。".join(parts)


# --- records -----------------------------------------------------------------------------------------------


def _records(home: Path, scope: str, project: str | None):
    """(path, record) of attach registrations still marked attaching/attached for this scope, newest first."""
    directory = state.launches_dir(home)
    if not directory.is_dir():
        return
    for path in sorted(directory.glob("*.json"), reverse=True):
        try:
            raw = path.read_bytes()
            if b'"attach"' not in raw:  # cos start records: skip without parsing
                continue
            record = json.loads(raw.decode("utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(record, dict) or record.get("mode") != state.ATTACH_MODE:
            continue
        if record.get("scope") != scope or record.get("project") != project:
            continue
        if record.get("result") in state.ATTACH_ACTIVE:
            yield path, record


def live_attachment(home: Path, *, scope: str, project: str | None, uid: int | None = None,
                    alive: Callable[..., bool | None] = procinfo.alive,
                    mark_stale: bool = False, now: datetime | None = None) -> tuple[dict, bool | None] | None:
    """The newest active registration whose agent may still run: (record, True=alive / None=unknown).

    With mark_stale (only while the scope lock is held), registrations whose agent has ended are closed as
    ended(guard_lost). Unknown liveness is never closed and is returned, so callers refuse (fail closed).
    """
    uid = os.getuid() if uid is None else uid
    found = None
    for path, record in _records(home, scope, project):
        pid, start_us = record.get("agent_pid"), record.get("agent_started_us")
        if isinstance(pid, int) and isinstance(start_us, int):
            status = alive(pid, start_us, uid=uid)
        else:
            status = None  # a record without an identity cannot be checked
        if status is False:
            if mark_stale:
                state.finish(path, result=state.ENDED, note="guard_lost: agent process had ended",
                             ended_at=(now or datetime.now(timezone.utc)).isoformat())
            continue
        if found is None:
            found = (dict(record, _path=str(path)), status)
    return found


def describe_live(record: dict, status: bool | None, project: str | None) -> str:
    scope_opt = f"--project {project}" if project else "--global"
    what = "が生存している" if status else "の生存を確認できない"
    return (f"登録済みセッション（agent={record.get('agent', '?')} agent_pid={record.get('agent_pid', '?')}）{what}が"
            f"見張りは停止している。解除は cos start --release {scope_opt}")


# --- guard -------------------------------------------------------------------------------------------------


class _Released(Exception):
    pass


_TERM = {"raise": True}


def _on_term(signum, frame):
    if _TERM["raise"]:
        raise _Released()


class LineReader:
    """Lines from a pipe with a deadline; keeps what arrived after the first line for the next call."""

    def __init__(self, fd: int):
        self.fd, self.buffer = fd, b""

    def line(self, timeout: float) -> str:
        """The next line, "timeout", or "eof" (every writer is gone)."""
        deadline = time.monotonic() + timeout
        while b"\n" not in self.buffer:
            left = deadline - time.monotonic()
            if left <= 0:
                return "timeout"
            ready, _, _ = select.select([self.fd], [], [], left)
            if not ready:
                return "timeout"
            chunk = os.read(self.fd, 256)
            if not chunk:
                return "eof"
            self.buffer += chunk
        line, self.buffer = self.buffer.split(b"\n", 1)
        return line.decode("utf-8", "replace")


def guard_main(argv: list[str]) -> int:
    """Detached guard: holds the inherited lock fd until the agent process exits (or --release sends SIGTERM).

    Handshake with `cos start --attach` (which keeps its own lock fd open until the end, so the scope stays
    locked throughout and nobody else writes the record):
    1. the guard arms (kevent + identity re-check + lock info) and sends "armed <pid> <start_us>";
    2. the caller answers "commit";
    3. the guard records `attached` and sends "watching"; only then does the caller report success.
    Before step 3 the guard only ever writes `failed`, so a registration exists only once both sides agreed;
    if the caller is gone (EPIPE / EOF) or silent past the timeout, the guard marks the record failed and exits.
    """
    import argparse
    parser = argparse.ArgumentParser(prog="cos-attach-guard")
    for name in ("--record", "--home", "--scope", "--project", "--agent"):
        parser.add_argument(name)
    for name in ("--pid", "--start-us", "--lock-fd", "--ready-fd", "--commit-fd"):
        parser.add_argument(name, type=int, required=True)
    parser.add_argument("--commit-timeout", type=float, default=READY_TIMEOUT)
    args = parser.parse_args(argv)
    for sig in (signal.SIGHUP, signal.SIGINT, signal.SIGPIPE):
        signal.signal(sig, signal.SIG_IGN)
    signal.signal(signal.SIGTERM, _on_term)
    record = Path(args.record)

    def close(result: str, note: str) -> None:
        _TERM["raise"] = False
        try:
            state.finish(record, result=result, note=note, ended_at=datetime.now(timezone.utc).isoformat())
        except (OSError, ValueError):
            pass  # left attaching/attached: the agent-liveness check keeps the scope closed (fail closed)

    def fail(reason: str) -> int:
        close(state.FAILED, f"registration not confirmed: {reason}")
        try:
            os.write(args.ready_fd, f"fail {reason}\n".encode())
        except OSError:
            pass
        return 1

    try:
        queue = select.kqueue()
        try:
            queue.control([select.kevent(args.pid, select.KQ_FILTER_PROC, select.KQ_EV_ADD, select.KQ_NOTE_EXIT)], 0, 0)
        except ProcessLookupError:
            return fail("gone")
        # The kevent is now tied to whichever process had this pid; the same start time proves it is ours.
        if procinfo.alive(args.pid, args.start_us, uid=os.getuid()) is not True:
            return fail("gone")
        me = os.getpid()
        _, my_start = procinfo.start_time(me)
        state.write_lock_info(args.lock_fd, {
            "mode": state.ATTACH_MODE, "pid": me, "guard_started_us": my_start, "scope": args.scope,
            "project": args.project or None, "agent": args.agent, "agent_pid": args.pid,
            "agent_started_us": args.start_us, "started_at": datetime.now(timezone.utc).isoformat(),
            "record": record.name})
        try:
            os.write(args.ready_fd, f"armed {me} {my_start}\n".encode())
        except OSError:  # EPIPE: the caller is gone
            return fail("caller exited before confirming")
        answer = LineReader(args.commit_fd).line(args.commit_timeout)
        os.close(args.commit_fd)
        if answer != "commit":
            return fail(f"no commit from the caller ({answer})")
        state.finish(record, result=state.ATTACHED, guard_pid=me, guard_started_us=my_start)
        try:
            os.write(args.ready_fd, b"watching\n")
        except OSError:
            return fail("caller exited before the registration was reported")
        os.close(args.ready_fd)
    except _Released:
        return fail("released before confirmation")
    except (OSError, ValueError, procinfo.Unverifiable, procinfo.ProcessGone) as exc:
        return fail(type(exc).__name__)

    try:
        while True:
            events = queue.control(None, 4, None)
            if any(event.fflags & select.KQ_NOTE_EXIT for event in events):
                _TERM["raise"] = False
                result, note = state.ENDED, "agent process exited"
                break
    except _Released:
        result, note = state.RELEASED, "released by cos start --release"
    except OSError as exc:
        result, note = state.ENDED, f"guard stopped watching ({exc})"
    close(result, note)
    return 0  # exiting closes the lock fd, which releases the scope


def spawn_guard(*, home: Path, record: Path, scope: str, project: str | None, agent: str, pid: int,
                start_us: int, lock_fd: int, ready_fd: int, commit_fd: int,
                commit_timeout: float = READY_TIMEOUT) -> subprocess.Popen:
    package_root = str(Path(__file__).resolve().parents[1])
    env = dict(os.environ)
    env["PYTHONPATH"] = package_root + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    argv = [sys.executable, "-m", "cos_command.attach", "--record", str(record), "--home", str(home),
            "--scope", scope, "--project", project or "", "--agent", agent, "--pid", str(pid),
            "--start-us", str(start_us), "--lock-fd", str(lock_fd), "--ready-fd", str(ready_fd),
            "--commit-fd", str(commit_fd), "--commit-timeout", str(commit_timeout)]
    # Own session (setsid): no terminal signals; stdio on /dev/null so the caller's shell tool never waits on it.
    return subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            pass_fds=(lock_fd, ready_fd, commit_fd), start_new_session=True, cwd="/", env=env)


# --- commands ----------------------------------------------------------------------------------------------


def scope_option(project: str | None) -> str:
    return f"--project {project}" if project else "--global"


def _scope(project: str | None) -> tuple[str, str]:
    return ("project", f"project {project}") if project else ("global", "全体")


def print_candidate(*, workspace: Path, pid: int | None, project: str | None, global_: bool,
                    inspect: Callable[[int], procinfo.ProcInfo] = procinfo.inspect,
                    parent: int | None = None) -> int:
    """--attach --print: read only. Show the named process (or the nearest agent ancestor) and what it matches."""
    prog = "cos start --attach"
    if not procinfo.SUPPORTED:
        print(f"{prog}: このOS（{sys.platform}）では登録できない（macOS のみ）", file=sys.stderr)
        return 2
    try:
        if pid is not None:
            info = inspect(pid)
        else:
            info = next((item for item in ancestors(os.getppid() if parent is None else parent, inspect)
                         if agent_kind(item)), None)
            if info is None:
                print(f"{prog}: 祖先に対応エージェントが見つからない。--pid で指定する", file=sys.stderr)
                return 2
    except procinfo.ProcessGone:
        print(f"{prog}: pid {pid} は存在しない", file=sys.stderr)
        return 2
    except procinfo.Unverifiable as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return 2
    matches = None
    if info.cwd:
        kind, found = projects.find_for_path(workspace, workspace, Path(info.cwd))
        if _same_dir(info.cwd, workspace):
            matches = "global"
        elif kind == "project" and found and _same_dir(info.cwd, projects.workspace_dir(workspace, found.slug)):
            matches = f"project {found.slug}"
    out = {"pid": info.pid, "agent": agent_kind(info), "uid_matches": info.uid == os.getuid(), "cwd": info.cwd,
           "scope_from_cwd": matches, "started_us": info.start_us}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    if matches:
        option = "--global" if matches == "global" else f"--project {matches.split(' ', 1)[1]}"
        print(f"登録するには: cos start --attach --pid {info.pid} {option}", file=sys.stderr)
    return 0


def attach(*, home: Path, workspace: Path, pid: int, project: str | None, agent: str | None,
           inspect: Callable[[int], procinfo.ProcInfo] = procinfo.inspect,
           alive: Callable[..., bool | None] = procinfo.alive,
           spawn: Callable[..., subprocess.Popen] = spawn_guard,
           sessions: Callable[[], list[procinfo.ProcInfo]] | None = None,
           clock: Callable[[], datetime] | None = None, ready_timeout: float = READY_TIMEOUT) -> int:
    prog = "cos start --attach"
    clock = clock or (lambda: datetime.now(timezone.utc))
    if not procinfo.SUPPORTED:
        print(f"{prog}: このOS（{sys.platform}）では登録できない（macOS のみ）; nothing was registered", file=sys.stderr)
        return 2
    scope, label = _scope(project)
    if project:
        try:
            projects.load(workspace, project)
        except ValueError as exc:
            print(f"{prog}: {exc}; nothing was registered", file=sys.stderr)
            return 2
    try:
        info = inspect(pid)
        kind = check_target(info, workspace=workspace, project=project, agent=agent, uid=os.getuid())
    except procinfo.ProcessGone:
        print(f"{prog}: pid {pid} は存在しない; nothing was registered", file=sys.stderr)
        return 2
    except (procinfo.Unverifiable, TargetError) as exc:
        print(f"{prog}: {exc}; nothing was registered", file=sys.stderr)
        return 2

    lock = state.ScopeLock(home, scope=scope, project=project, agent=kind, now=clock(), mode=state.ATTACH_MODE)
    try:
        lock.__enter__()
    except state.ScopeLocked as exc:
        print(f"{prog}: {exc}; 二重起動のため nothing was registered", file=sys.stderr)
        return EXIT_LOCKED
    except OSError as exc:
        print(f"{prog}: could not take the scope lock ({exc}); nothing was registered", file=sys.stderr)
        return 1
    handed_off = False
    try:
        try:
            # Until the guard takes over, the lock names this process and the agent being registered.
            state.write_lock_info(lock.fd, {"mode": state.ATTACH_MODE, "pid": os.getpid(), "scope": scope,
                                            "project": project, "agent": kind, "agent_pid": info.pid,
                                            "agent_started_us": info.start_us, "started_at": clock().isoformat()})
            live = live_attachment(home, scope=scope, project=project, alive=alive, mark_stale=True, now=clock())
        except (OSError, ValueError) as exc:
            print(f"{prog}: launch records could not be checked ({exc}); nothing was registered", file=sys.stderr)
            return 1
        if live is not None:
            print(f"{prog}: {label}: {describe_live(*live, project)}; nothing was registered", file=sys.stderr)
            return EXIT_LOCKED
        ancestors_of_target = {item.pid for item in ancestors(info.ppid, inspect)}  # e.g. an npm wrapper
        seen = unaccounted(sessions or default_sessions(), workspace, project, exclude={info.pid},
                           skip=ancestors_of_target, inspect=inspect)
        if seen:
            print(f"{prog}: {describe_unaccounted(seen, label)}", file=sys.stderr)
        try:
            record = state.begin(home, agent=kind, command=[], now=clock(), scope=scope, project=project,
                                 mode=state.ATTACH_MODE, result=state.ATTACHING,
                                 extra={"agent_pid": info.pid, "agent_started_us": info.start_us})
        except OSError as exc:
            print(f"{prog}: could not save the launch record ({exc}); nothing was registered", file=sys.stderr)
            return 1
        ready_r, ready_w = os.pipe()
        commit_r, commit_w = os.pipe()
        guard = None
        blocked = False
        outcome = "not started"
        try:
            try:
                guard = spawn(home=home, record=record, scope=scope, project=project, agent=kind, pid=info.pid,
                              start_us=info.start_us, lock_fd=lock.fd, ready_fd=ready_w, commit_fd=commit_r)
            except OSError as exc:
                outcome = f"spawn {exc}"
            # Keep only our ends: the guard's exit must show as EOF here and as EPIPE on our commit.
            for fd in (ready_w, commit_r):
                os.close(fd)
            ready_w = commit_r = -1
            if guard is not None:
                replies = LineReader(ready_r)
                outcome = replies.line(ready_timeout)
                if outcome.startswith("armed "):
                    # Until the hand-off nothing may stop us half way (our unlock would also unlock the guard's
                    # shared fd). SIGKILL cannot be blocked: then the guard sees EOF instead of a commit.
                    signal.pthread_sigmask(signal.SIG_BLOCK, _CRITICAL_SIGNALS)
                    blocked = True
                    os.write(commit_w, b"commit\n")
                    outcome = replies.line(ready_timeout)
                    if outcome == "watching":
                        lock.handoff()  # the guard keeps the shared lock; closing our fd must not unlock it
                        handed_off = True
        except BaseException as exc:
            # Interrupted (e.g. Ctrl-C), or the guard vanished (EPIPE on the commit): stop it, then report.
            _stop_guard(guard)
            _mark_failed(record, f"not confirmed: {type(exc).__name__}")
            if isinstance(exc, (OSError, ValueError)):
                print(f"{prog}: 見張りが確定前に終了した（{exc}）; nothing was registered", file=sys.stderr)
                return 1
            raise
        finally:
            for fd in (ready_r, ready_w, commit_r, commit_w):
                if fd >= 0:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
            if blocked:
                signal.pthread_sigmask(signal.SIG_UNBLOCK, _CRITICAL_SIGNALS)
        if handed_off:
            rules = scope_dir(workspace, project) / "AGENTS.md"
            print(f"{label} のオーケストレーターとして pid {info.pid}（{kind}）を登録した。"
                  "登録はこのプロセスが動いている間だけ有効で、終了・再開・再生成（Orca のチャットは依頼の合間に"
                  "プロセスが作り直されることがある）で終わる。そのときは再登録が必要。"
                  f"確認: cos status　解除: cos start --release {scope_option(project)}")
            if not rules.is_file():
                print(f"{prog}: 注意: 製品ルール {rules} が無い（cos start で配置される）", file=sys.stderr)
            return 0
        # Not confirmed: the guard is stopped first, and our lock fd is still open, so nobody else (not even
        # a --release) can be writing this record while we close it as failed.
        _stop_guard(guard)
        _mark_failed(record, f"not confirmed: {outcome}")
        if outcome == "fail gone":
            print(f"{prog}: pid {pid} は登録前に終了した; nothing was registered", file=sys.stderr)
            return 2
        print(f"{prog}: 見張りを確定できない（{outcome}）; nothing was registered", file=sys.stderr)
        return 1
    finally:
        if not handed_off:
            lock.__exit__(None, None, None)


def _stop_guard(guard) -> None:
    if guard is not None and guard.poll() is None:
        guard.kill()  # our own child, never a stranger
        guard.wait()


def _mark_failed(record: Path, note: str) -> None:
    try:
        state.finish(record, result=state.FAILED, note=note)
    except (OSError, ValueError):
        pass  # left attaching: the agent-liveness check still keeps the scope closed (fail closed)


def release(*, home: Path, workspace: Path, project: str | None,
            start_time: Callable[[int], tuple[int, int]] = procinfo.start_time,
            kill: Callable[[int, int], None] = os.kill, clock: Callable[[], datetime] | None = None,
            timeout: float = RELEASE_TIMEOUT, sleep: Callable[[float], None] = time.sleep) -> int:
    prog = "cos start --release"
    clock = clock or (lambda: datetime.now(timezone.utc))
    if not procinfo.SUPPORTED:
        print(f"{prog}: このOS（{sys.platform}）では登録を扱えない（macOS のみ）", file=sys.stderr)
        return 2
    scope, label = _scope(project)
    if project:
        try:
            projects.load(workspace, project)
        except ValueError as exc:
            print(f"{prog}: {exc}", file=sys.stderr)
            return 2
    take = lambda: state.ScopeLock(home, scope=scope, project=project, agent="-", now=clock(),
                                   mode="release").__enter__()
    signalled = False
    try:
        lock = take()
    except state.ScopeLocked as exc:
        info = exc.info
        if info.get("mode") == "release":
            print(f"{prog}: {label} は別の解除が実行中", file=sys.stderr)
            return EXIT_LOCKED
        if not info:
            print(f"{prog}: {label} のロック保持者を確認できない; 何も送っていない。cos status で確認する", file=sys.stderr)
            return 1
        if info.get("mode") != state.ATTACH_MODE:  # "start", or a lock written before modes existed
            print(f"{prog}: {label} は cos start が実行中（pid={info.get('pid', '?')}）。登録ではないので解除できない。"
                  "そのエージェントを終了する", file=sys.stderr)
            return 2
        guard, guard_start = info.get("pid"), info.get("guard_started_us")
        if not (isinstance(guard, int) and isinstance(guard_start, int)):
            print(f"{prog}: {label} は登録処理の途中（見張りがまだ確定していない）; 何も送っていない。少し待って再実行する",
                  file=sys.stderr)
            return EXIT_LOCKED
        try:
            owner, started = start_time(guard)
        except procinfo.ProcessGone:
            owner, started = None, None
        except procinfo.Unverifiable as exc:
            print(f"{prog}: 見張り pid {guard} を確認できない（{exc}）; 何も送っていない", file=sys.stderr)
            return 1
        if started is not None:
            if owner != os.getuid() or started != guard_start:
                print(f"{prog}: pid {guard} は見張りと一致しない; 何も送っていない", file=sys.stderr)
                return 1
            try:
                kill(guard, signal.SIGTERM)
                signalled = True
            except ProcessLookupError:
                pass
        deadline = time.monotonic() + timeout
        while True:
            try:
                lock = take()
                break
            except state.ScopeLocked as again:
                if again.info.get("pid") != guard or again.info.get("guard_started_us") != guard_start:
                    # The guard ended, and another start or registration already holds the scope.
                    print(f"{prog}: {label} の登録は解除されたが、すでに別の起動・登録が範囲を取得している"
                          f"（{again}）", file=sys.stderr)
                    return EXIT_LOCKED
                if time.monotonic() >= deadline:
                    print(f"{prog}: 見張り pid {guard} に SIGTERM を送ったが {timeout:.0f} 秒以内に終わらない"
                          "（停止中の可能性）。解除はまだ完了していない。シグナルは保留されているので、見張りが動けば解除される。"
                          "cos status で確認する", file=sys.stderr)
                    return 1
                sleep(0.1)
            except OSError as exc:
                print(f"{prog}: could not take the scope lock ({exc})", file=sys.stderr)
                return 1
    except OSError as exc:
        print(f"{prog}: could not take the scope lock ({exc})", file=sys.stderr)
        return 1
    try:
        closed = 0
        for path, _ in list(_records(home, scope, project)):
            state.finish(path, result=state.RELEASED, note="released by cos start --release",
                         ended_at=clock().isoformat())
            closed += 1
    except (OSError, ValueError) as exc:
        print(f"{prog}: launch records could not be updated ({exc})", file=sys.stderr)
        return 1
    finally:
        lock.__exit__(None, None, None)
    print(f"{label} の登録を解除した（エージェントは止めていない）" if closed or signalled else f"{label} に登録は無い")
    return 0


if __name__ == "__main__":
    sys.exit(guard_main(sys.argv[1:]))
