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
READY_TIMEOUT = 10.0
RELEASE_TIMEOUT = 5.0
AGENTS = ("claude", "codex", "pi")


class TargetError(ValueError):
    """The named process cannot be registered for this scope (exit 2)."""


def agent_kind(info: procinfo.ProcInfo) -> str | None:
    """claude / codex / pi from the process name, or None when it is not one of the supported agent CLIs."""
    comm = info.comm
    if comm in ("claude", "codex", "pi"):
        return comm
    if comm.startswith("codex-"):  # native binary shipped as codex-<target>
        return "codex"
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


# --- records -----------------------------------------------------------------------------------------------


def _records(home: Path, scope: str, project: str | None):
    """(path, record) of attach registrations still marked attaching/attached for this scope, newest first."""
    directory = state.launches_dir(home)
    if not directory.is_dir():
        return
    for path in sorted(directory.glob("*.json"), reverse=True):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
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


def _on_term(signum, frame):
    raise _Released()


def guard_main(argv: list[str]) -> int:
    """Detached guard: holds the inherited lock fd until the agent process exits (or --release sends SIGTERM)."""
    import argparse
    parser = argparse.ArgumentParser(prog="cos-attach-guard")
    for name in ("--record", "--home", "--scope", "--project", "--agent"):
        parser.add_argument(name)
    for name in ("--pid", "--start-us", "--lock-fd", "--ready-fd"):
        parser.add_argument(name, type=int, required=True)
    args = parser.parse_args(argv)
    for sig in (signal.SIGHUP, signal.SIGINT, signal.SIGPIPE):
        signal.signal(sig, signal.SIG_IGN)
    signal.signal(signal.SIGTERM, _on_term)
    record = Path(args.record)
    ready = os.fdopen(args.ready_fd, "w", encoding="utf-8")

    def fail(reason: str) -> int:
        try:
            ready.write(f"fail {reason}\n")
            ready.flush()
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
        now = datetime.now(timezone.utc)
        state.write_lock_info(args.lock_fd, {
            "mode": state.ATTACH_MODE, "pid": me, "guard_started_us": my_start, "scope": args.scope,
            "project": args.project or None, "agent": args.agent, "agent_pid": args.pid,
            "agent_started_us": args.start_us, "started_at": now.isoformat(), "record": record.name})
        state.finish(record, result=state.ATTACHED, guard_pid=me, guard_started_us=my_start)
        ready.write("ready\n")
        ready.flush()
        ready.close()
    except _Released:
        return fail("released")
    except (OSError, ValueError, procinfo.Unverifiable, procinfo.ProcessGone) as exc:
        return fail(type(exc).__name__)

    result, note = state.ENDED, "agent process exited"
    try:
        while True:
            events = queue.control(None, 4, None)
            if any(event.fflags & select.KQ_NOTE_EXIT for event in events):
                break
    except _Released:
        result, note = state.RELEASED, "released by cos start --release"
    except OSError as exc:
        result, note = state.ENDED, f"guard stopped watching ({exc})"
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    try:
        state.finish(record, result=result, note=note, ended_at=datetime.now(timezone.utc).isoformat())
    except (OSError, ValueError):
        pass  # the record stays attached; the next start sees the agent gone and closes it as guard_lost
    return 0  # exiting closes the lock fd, which releases the scope


def spawn_guard(*, home: Path, record: Path, scope: str, project: str | None, agent: str, pid: int,
                start_us: int, lock_fd: int, ready_fd: int) -> subprocess.Popen:
    package_root = str(Path(__file__).resolve().parents[1])
    env = dict(os.environ)
    env["PYTHONPATH"] = package_root + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    argv = [sys.executable, "-m", "cos_command.attach", "--record", str(record), "--home", str(home),
            "--scope", scope, "--project", project or "", "--agent", agent, "--pid", str(pid),
            "--start-us", str(start_us), "--lock-fd", str(lock_fd), "--ready-fd", str(ready_fd)]
    # Own session (setsid): no terminal signals; stdio on /dev/null so the caller's shell tool never waits on it.
    return subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            pass_fds=(lock_fd, ready_fd), start_new_session=True, cwd="/", env=env)


def _wait_ready(read_fd: int, timeout: float) -> str:
    deadline = time.monotonic() + timeout
    data = b""
    while b"\n" not in data:
        left = deadline - time.monotonic()
        if left <= 0:
            return "timeout"
        ready, _, _ = select.select([read_fd], [], [], left)
        if not ready:
            return "timeout"
        chunk = os.read(read_fd, 256)
        if not chunk:
            return "eof"
        data += chunk
    return data.split(b"\n", 1)[0].decode("utf-8", "replace")


# --- commands ----------------------------------------------------------------------------------------------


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
        try:
            record = state.begin(home, agent=kind, command=[], now=clock(), scope=scope, project=project,
                                 mode=state.ATTACH_MODE, result=state.ATTACHING,
                                 extra={"agent_pid": info.pid, "agent_started_us": info.start_us})
        except OSError as exc:
            print(f"{prog}: could not save the launch record ({exc}); nothing was registered", file=sys.stderr)
            return 1
        read_fd, write_fd = os.pipe()
        guard = None
        outcome = "interrupted"
        try:
            try:
                guard = spawn(home=home, record=record, scope=scope, project=project, agent=kind, pid=info.pid,
                              start_us=info.start_us, lock_fd=lock.fd, ready_fd=write_fd)
            except OSError as exc:
                outcome = f"spawn {exc}"
            else:
                os.close(write_fd)
                write_fd = -1
                outcome = _wait_ready(read_fd, ready_timeout)
        except BaseException:
            # Interrupted (e.g. Ctrl-C) before the hand-off: stop the guard first, because unlocking our fd
            # would also unlock the guard's shared one and leave it watching without the lock.
            _stop_guard(guard)
            _mark_failed(record, "interrupted")
            raise
        finally:
            if write_fd >= 0:
                os.close(write_fd)
            os.close(read_fd)
        if outcome == "ready":
            lock.handoff()  # the guard keeps the shared lock; closing our fd must not unlock it
            handed_off = True
            rules = scope_dir(workspace, project) / "AGENTS.md"
            print(f"{label} のオーケストレーターとして pid {info.pid}（{kind}）を登録した。"
                  f"このプロセスの終了で登録も終わる（再生成・再開したら再登録が必要）。解除: cos start --release "
                  f"{'--project ' + project if project else '--global'}")
            if not rules.is_file():
                print(f"{prog}: 注意: 製品ルール {rules} が無い（cos start で配置される）", file=sys.stderr)
            return 0
        _stop_guard(guard)
        _mark_failed(record, f"guard not ready: {outcome}")
        if outcome == "fail gone":
            print(f"{prog}: pid {pid} は登録前に終了した; nothing was registered", file=sys.stderr)
            return 2
        print(f"{prog}: 見張りを開始できない（{outcome}）; nothing was registered", file=sys.stderr)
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
        if info.get("mode") != state.ATTACH_MODE:
            print(f"{prog}: {label} は cos start が実行中（pid={info.get('pid', '?')}）。登録ではないので解除できない。"
                  "そのエージェントを終了する", file=sys.stderr)
            return 2
        guard, guard_start = info.get("pid"), info.get("guard_started_us")
        if not (isinstance(guard, int) and isinstance(guard_start, int)):
            print(f"{prog}: 見張りを特定できない（ロック情報が不完全）; 何も送っていない", file=sys.stderr)
            return 1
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
            except state.ScopeLocked:
                if time.monotonic() >= deadline:
                    print(f"{prog}: {timeout:.0f} 秒待っても見張りが終わらない", file=sys.stderr)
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
