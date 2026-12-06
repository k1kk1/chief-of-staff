"""Tests for `cos start --attach` / `--release`: registering a resumed orchestrator session under the scope lock."""
from __future__ import annotations

import contextlib
import dataclasses
import io
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from cos_command import attach, procinfo, start, state
from cos_orchestrator import status

from .test_cos_start import NOW, Base, FakeRun

UID = os.getuid()


def proc(pid=4242, *, comm="claude", cwd=None, uid=UID, start_us=111, argv=None, ppid=1):
    return procinfo.ProcInfo(pid=pid, ppid=ppid, uid=uid, comm=comm, start_us=start_us,
                             cwd=None if cwd is None else str(cwd), argv=argv)


class FakeGuard:
    """Stands in for the detached guard: keeps the shared lock through a dup and answers on the ready pipe."""

    def __init__(self, answer="ready"):
        self.answer, self.calls, self.lock_fd, self.killed = answer, [], None, False

    def __call__(self, **kw):
        self.calls.append(kw)
        if self.answer == "spawn-error":
            raise OSError("spawn refused")
        self.lock_fd = os.dup(kw["lock_fd"])  # same open file description, like an inherited fd
        if self.answer is not None:
            os.write(kw["ready_fd"], (self.answer + "\n").encode())
            if self.answer != "ready":
                os.close(self.lock_fd)
                self.lock_fd = None
        return self

    # Popen-like surface used on failure
    def poll(self):
        return None if self.lock_fd is not None else 0

    def kill(self):
        self.killed = True
        self.die()

    def wait(self):
        return 0

    def die(self):
        if self.lock_fd is not None:
            os.close(self.lock_fd)
            self.lock_fd = None


class AttachBase(Base):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(procinfo, "SUPPORTED", True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.register("alpha")
        self.proj_dir = self.workspace / "projects" / "alpha"

    def attach(self, *, info=None, project="alpha", agent=None, alive=lambda *a, **k: True, guard=None,
               timeout=1.0):
        info = info or proc(cwd=self.proj_dir)
        guard = guard or FakeGuard()
        self.addCleanup(guard.die)
        err, out = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
            code = attach.attach(home=self.home, workspace=self.workspace, pid=info.pid, project=project,
                                 agent=agent, inspect=lambda pid: info, alive=alive, spawn=guard,
                                 clock=lambda: NOW, ready_timeout=timeout)
        return code, out.getvalue(), err.getvalue(), guard

    def records(self):
        directory = state.launches_dir(self.home)
        return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(directory.glob("*.json"))] \
            if directory.is_dir() else []

    def write_record(self, *, result=state.ATTACHED, scope="project", project="alpha", pid=4242, start_us=111):
        path = state.begin(self.home, agent="claude", command=[], now=NOW, scope=scope, project=project,
                           mode=state.ATTACH_MODE, result=result,
                           extra={"agent_pid": pid, "agent_started_us": start_us})
        return path


class AgentKindTest(unittest.TestCase):
    def test_supported_agent_processes(self):
        cases = [(proc(comm="claude"), "claude"), (proc(comm="codex"), "codex"),
                 (proc(comm="codex-aarch64-a"), "codex"), (proc(comm="pi"), "pi"),
                 (proc(comm="node", argv=("pi", "", "")), "pi"),  # Pi sets process.title
                 (proc(comm="node", argv=("node", "/x/bin/pi", "--continue")), "pi"),
                 (proc(comm="node", argv=("node", "/x/@anthropic-ai/claude-code/cli.js")), "claude"),
                 (proc(comm="node", argv=("node", "/x/bin/codex.js")), "codex"),
                 (proc(comm="node", argv=None), None), (proc(comm="node", argv=("node", "/x/server.js")), None),
                 (proc(comm="zsh"), None), (proc(comm="python3"), None)]
        for info, kind in cases:
            with self.subTest(info=info):
                self.assertEqual(attach.agent_kind(info), kind)


class ArgumentTest(Base):
    def test_attach_and_release_need_explicit_target_and_scope(self):
        bad = [["--attach", "--pid", "1"], ["--attach", "--global"], ["--attach", "--release", "--global"],
               ["--pid", "1", "--global"], ["--release"], ["--release", "--global", "--agent", "pi"],
               ["--release", "--global", "--print"], ["--attach", "--pid", "1", "--global", "--model", "m"]]
        for argv in bad:
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as caught:
                    start.parse_arguments(argv)
                self.assertEqual(caught.exception.code, 2)
        for argv in (["--attach", "--pid", "1", "--global"], ["--attach", "--pid", "1", "--project", "a"],
                     ["--attach", "--print"], ["--release", "--project", "a"]):
            start.parse_arguments(argv)

    def test_attach_needs_no_config_and_leaves_no_trace_when_the_target_is_wrong(self):
        (self.home / "config.toml").unlink()
        with mock.patch.object(procinfo, "SUPPORTED", True), \
                mock.patch.object(procinfo, "inspect", side_effect=procinfo.ProcessGone(9)):
            code, _, err, run = self.run_cos(["--attach", "--pid", "9", "--global"])
        self.assertEqual((code, run.started), (2, []))
        self.assertIn("存在しない", err)
        self.assertFalse((self.home / "state").exists())


class AttachTest(AttachBase):
    def test_registers_and_hands_the_lock_to_the_guard(self):
        code, out, err, guard = self.attach()
        self.assertEqual(code, 0, err)
        self.assertIn("登録した", out)
        self.assertIn("再登録が必要", out)
        self.assertEqual(guard.calls[0]["pid"], 4242)
        self.assertEqual(guard.calls[0]["start_us"], 111)
        self.assertEqual(guard.calls[0]["agent"], "claude")
        # attach returned, yet the scope stays locked through the guard's shared descriptor
        held = state.active_lock(self.home, scope="project", project="alpha")
        self.assertEqual(held["mode"], state.ATTACH_MODE)
        [record] = self.records()
        self.assertEqual((record["mode"], record["result"], record["agent_pid"], record["agent_started_us"]),
                         ("attach", "attaching", 4242, 111))  # the real guard writes attached
        code, _, err, run = self.run_cos(["--project", "alpha"], alive=lambda *a, **k: True)
        self.assertEqual((code, run.started), (3, []), err)
        guard.die()
        self.assertIsNone(state.active_lock(self.home, scope="project", project="alpha"))

    def test_target_checks_exit_2_without_lock_or_record(self):
        other = self.workspace / "projects" / "beta"
        other.mkdir()
        cases = [
            (proc(cwd=self.proj_dir, uid=UID + 1), "alpha", None, "別ユーザー"),
            (proc(cwd=self.proj_dir, comm="zsh"), "alpha", None, "対応エージェント"),
            (proc(cwd=self.proj_dir), "alpha", "codex", "不一致"),
            (proc(cwd=None), "alpha", None, "作業フォルダを確認できない"),
            (proc(cwd=self.workspace), "alpha", None, "作業場所"),          # global dir is not project alpha
            (proc(cwd=self.proj_dir), None, None, "作業場所"),              # project dir is not 全体
            (proc(cwd=self.root / "src" / "alpha"), "alpha", None, "作業場所"),  # the repository itself
            (proc(cwd=self.proj_dir / "repos"), "alpha", None, "作業場所"),
            (proc(cwd=other), "beta", None, "not registered"),
        ]
        (self.proj_dir / "repos").mkdir()
        for info, project, agent, message in cases:
            with self.subTest(message=message, cwd=info.cwd, project=project):
                code, _, err, guard = self.attach(info=info, project=project, agent=agent)
                self.assertEqual(code, 2)
                self.assertIn(message, err)
                self.assertEqual(guard.calls, [])
                self.assertFalse(state.launches_dir(self.home).exists())

    def test_unverifiable_or_gone_target_exits_2(self):
        for error in (procinfo.ProcessGone(4242), procinfo.Unverifiable("pid 4242 belongs to another user")):
            with self.subTest(error=type(error).__name__):
                def inspect(pid, error=error):
                    raise error
                with contextlib.redirect_stderr(io.StringIO()):
                    code = attach.attach(home=self.home, workspace=self.workspace, pid=4242, project="alpha",
                                         agent=None, inspect=inspect, spawn=FakeGuard())
                self.assertEqual(code, 2)
                self.assertFalse(state.launches_dir(self.home).exists())

    def test_running_cos_start_or_registration_blocks_attach_with_3(self):
        for mode in ("start", state.ATTACH_MODE):
            with self.subTest(mode=mode), state.ScopeLock(self.home, scope="project", project="alpha",
                                                          agent="pi", mode=mode):
                code, _, err, guard = self.attach()
                self.assertEqual(code, 3)
                self.assertIn("二重起動", err)
                self.assertEqual(guard.calls, [])
                self.assertEqual(self.records(), [])
                self.assertEqual(json.loads(state.lock_path(self.home, scope="project", project="alpha")
                                            .read_text())["mode"], mode)

    def test_guard_lost_registration_fails_closed_until_the_agent_ends(self):
        self.write_record(pid=777, start_us=5)
        for verdict in (True, None):  # alive, or cannot be checked: both refuse
            with self.subTest(alive=verdict):
                code, _, err, guard = self.attach(alive=lambda *a, v=verdict, **k: v)
                self.assertEqual(code, 3)
                self.assertIn("cos start --release --project alpha", err)
                self.assertEqual(guard.calls, [])
                code, _, err, run = self.run_cos(["--project", "alpha"], alive=lambda *a, v=verdict, **k: v)
                self.assertEqual((code, run.started), (3, []))
                self.assertFalse((self.proj_dir / "AGENTS.md").exists())
                self.assertEqual(len(self.records()), 1)
        # the agent ended (or its pid now names a newer process): closed as guard_lost, start proceeds
        code, _, err, run = self.run_cos(["--project", "alpha"], alive=lambda *a, **k: False)
        self.assertEqual(code, 0, err)
        ended = [r for r in self.records() if r.get("mode") == "attach"]
        self.assertEqual((ended[0]["result"], ended[0]["note"][:10]), ("ended", "guard_lost"))

    def test_alive_is_called_with_the_recorded_identity(self):
        self.write_record(pid=777, start_us=5)
        seen = []
        self.run_cos(["--project", "alpha"], alive=lambda pid, start_us, uid=None: seen.append((pid, start_us, uid)))
        self.assertEqual(seen, [(777, 5, UID)])

    def test_other_scope_and_finished_records_do_not_block(self):
        self.write_record(result=state.ENDED)
        self.write_record(result=state.RELEASED)
        self.write_record(result=state.FAILED)
        self.write_record(scope="global", project=None)
        code, _, err, _ = self.attach()
        self.assertEqual(code, 0, err)

    def test_guard_failures_leave_the_scope_free_and_the_record_failed(self):
        for answer, code_expected in (("fail gone", 2), ("fail OSError", 1), (None, 1), ("spawn-error", 1)):
            with self.subTest(answer=answer):
                code, out, err, guard = self.attach(guard=FakeGuard(answer), timeout=0.2)
                self.assertEqual(code, code_expected, err)
                self.assertEqual(out, "")
                self.assertIsNone(state.active_lock(self.home, scope="project", project="alpha"))
                self.assertEqual(self.records()[-1]["result"], "failed")
                if answer is None:
                    self.assertTrue(guard.killed)  # timed out: our own child is killed

    def test_interrupt_before_hand_off_stops_the_guard_then_unlocks(self):
        guard = FakeGuard(answer=None)
        self.addCleanup(guard.die)
        with mock.patch.object(attach, "_wait_ready", side_effect=KeyboardInterrupt), \
                self.assertRaises(KeyboardInterrupt):
            attach.attach(home=self.home, workspace=self.workspace, pid=4242, project="alpha", agent=None,
                          inspect=lambda pid: proc(cwd=self.proj_dir), alive=lambda *a, **k: True, spawn=guard)
        self.assertTrue(guard.killed)
        self.assertIsNone(state.active_lock(self.home, scope="project", project="alpha"))
        self.assertEqual(self.records()[0]["result"], "failed")

    def test_memory_settings_are_not_touched(self):
        (self.proj_dir / ".mcp.json").write_text('{"x": 1}', encoding="utf-8")
        before = {p: p.read_bytes() for p in self.workspace.rglob("*") if p.is_file()}
        memory_before = (self.home / "memory.toml").read_bytes()
        with mock.patch.object(start, "managed_memory_config") as managed, \
                mock.patch.object(start.orch_start, "verify_project_memory") as verify:
            code, _, err, _ = self.attach()
        self.assertEqual(code, 0, err)
        managed.assert_not_called()
        verify.assert_not_called()
        self.assertEqual(before, {p: p.read_bytes() for p in self.workspace.rglob("*") if p.is_file()})
        self.assertEqual(memory_before, (self.home / "memory.toml").read_bytes())
        self.assertFalse((self.home / "cos.sqlite3").exists())

    def test_unsupported_os_refuses_attach_and_release_but_start_still_works(self):
        with mock.patch.object(procinfo, "SUPPORTED", False):
            code, _, err, guard = self.attach()
            self.assertEqual(code, 2)
            self.assertIn("macOS のみ", err)
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(attach.release(home=self.home, workspace=self.workspace, project="alpha"), 2)
            code, _, err, run = self.run_cos(["--project", "alpha"])
            self.assertEqual(code, 0, err)
            self.assertEqual(len(run.started), 1)


class ReleaseTest(AttachBase):
    def release(self, **kw):
        err, out = io.StringIO(), io.StringIO()
        kw.setdefault("timeout", 0.3)
        kw.setdefault("sleep", lambda s: None)
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
            code = attach.release(home=self.home, workspace=self.workspace, project="alpha", clock=lambda: NOW, **kw)
        return code, out.getvalue(), err.getvalue()

    def hold_as_guard(self, guard_pid=555, guard_us=99):
        lock = state.ScopeLock(self.home, scope="project", project="alpha", agent="claude", mode="attach")
        lock.__enter__()
        state.write_lock_info(lock.fd, {"mode": "attach", "pid": guard_pid, "guard_started_us": guard_us,
                                        "agent": "claude", "agent_pid": 4242})
        self.addCleanup(lock.__exit__, None, None, None)
        return lock

    def test_live_guard_is_verified_then_sent_sigterm(self):
        record = self.write_record()
        lock = self.hold_as_guard()
        sent = []

        def kill(pid, sig):
            sent.append((pid, sig))
            state.finish(record, result=state.RELEASED, note="by guard")
            lock.__exit__(None, None, None)

        code, out, err = self.release(start_time=lambda pid: (UID, 99), kill=kill)
        self.assertEqual(code, 0, err)
        self.assertEqual(sent, [(555, signal.SIGTERM)])
        self.assertIn("解除した", out)
        self.assertEqual(self.records()[0]["result"], "released")

    def test_guard_identity_mismatch_or_unknown_sends_nothing(self):
        self.hold_as_guard()
        for start_time in (lambda pid: (UID, 98), lambda pid: (UID + 1, 99)):
            sent = []
            code, _, err = self.release(start_time=start_time, kill=lambda *a: sent.append(a))
            self.assertEqual((code, sent), (1, []))
            self.assertIn("一致しない", err)

        def unverifiable(pid):
            raise procinfo.Unverifiable("x")
        sent = []
        code, _, _ = self.release(start_time=unverifiable, kill=lambda *a: sent.append(a))
        self.assertEqual((code, sent), (1, []))

    def test_cos_start_holder_is_not_released(self):
        with state.ScopeLock(self.home, scope="project", project="alpha", agent="pi"):
            sent = []
            code, _, err = self.release(kill=lambda *a: sent.append(a))
        self.assertEqual((code, sent), (2, []))
        self.assertIn("cos start が実行中", err)

    def test_guard_lost_registration_is_released_without_signals(self):
        self.write_record()
        code, out, _ = self.release(kill=lambda *a: self.fail("no signal expected"))
        self.assertEqual(code, 0)
        self.assertEqual(self.records()[0]["result"], "released")
        code, out, _ = self.release()
        self.assertEqual((code, out.strip()), (0, "project alpha に登録は無い"))
        self.assertEqual(self.run_cos(["--project", "alpha"], alive=lambda *a, **k: True)[0], 0)


class StatusAttachTest(AttachBase):
    def status_text(self, alive):
        before = {p: p.read_bytes() for p in self.home.rglob("*") if p.is_file()}
        out = io.StringIO()
        probes = status.Probes(memory=lambda path, env: {}, schedule=lambda env: [], which=lambda c: "/bin/x",
                               exists=lambda p: True, port_open=lambda h, p: True, cwd=self.root,
                               memory_projects=lambda env: [], alive=alive)
        with contextlib.redirect_stdout(out):
            status.main([], env=self.env, probes=probes)
        self.assertEqual(before, {p: p.read_bytes() for p in self.home.rglob("*") if p.is_file()})
        return next(line for line in out.getvalue().splitlines() if line.startswith("  alpha "))

    def test_registered_and_guard_lost_are_shown_read_only(self):
        code, _, err, guard = self.attach()
        self.assertEqual(code, 0, err)
        self.assertIn("稼働中（登録 agent=claude agent_pid=4242", self.status_text(lambda *a, **k: True))
        guard.die()
        line = self.status_text(lambda *a, **k: True)
        self.assertIn("要確認", line)
        self.assertIn("cos start --release --project alpha", line)
        self.assertIn("要確認", self.status_text(lambda *a, **k: None))
        self.assertNotIn("要確認", self.status_text(lambda *a, **k: False))
        self.assertEqual(self.records()[0]["result"], "attaching")  # status never closes records


@unittest.skipUnless(sys.platform == "darwin", "libproc and kqueue are macOS only")
class RealProcessTest(AttachBase):
    """Real guard process, real kqueue and libproc; the target is this test's own child process."""

    def spawn_target(self, cwd: Path) -> subprocess.Popen:
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], cwd=cwd)
        self.addCleanup(lambda: (child.kill(), child.wait()))
        time.sleep(0.2)
        return child

    def as_claude(self, pid):
        return dataclasses.replace(procinfo.inspect(pid), comm="claude")

    def wait_free(self, scope="project", project="alpha", seconds=5.0):
        deadline = time.monotonic() + seconds
        while state.active_lock(self.home, scope=scope, project=project) is not None:
            if time.monotonic() > deadline:
                self.fail("scope lock was not released")
            time.sleep(0.05)

    def real_attach(self, pid):
        env = {"PYTHONPATH": str(Path(attach.__file__).resolve().parents[1])}
        with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            code = attach.attach(home=self.home, workspace=self.workspace, pid=pid, project="alpha", agent=None,
                                 inspect=self.as_claude)
        return code, err.getvalue()

    def guard_pid(self):
        return state.active_lock(self.home, scope="project", project="alpha")["pid"]

    def test_procinfo_identifies_processes_and_detects_reuse(self):
        me = procinfo.inspect(os.getpid())
        self.assertEqual((me.uid, me.pid), (UID, os.getpid()))
        self.assertTrue(os.path.samefile(me.cwd, os.getcwd()))
        self.assertTrue(procinfo.alive(os.getpid(), me.start_us))
        self.assertFalse(procinfo.alive(os.getpid(), me.start_us + 1))  # same pid, another start time
        with self.assertRaises(procinfo.Unverifiable):
            procinfo.inspect(1)  # launchd: another user's process is never inspected
        self.assertIsNone(procinfo.alive(1, 0))
        child = subprocess.Popen([sys.executable, "-c", "pass"])
        child.wait()
        with self.assertRaises(procinfo.ProcessGone):
            procinfo.inspect(child.pid)

    def test_guard_holds_until_the_agent_exits(self):
        target = self.spawn_target(self.proj_dir)
        code, err = self.real_attach(target.pid)
        self.assertEqual(code, 0, err)
        record = self.records()[0]
        self.assertEqual(record["result"], "attached")
        held = state.active_lock(self.home, scope="project", project="alpha")
        self.assertEqual((held["agent_pid"], held["pid"]), (target.pid, record["guard_pid"]))
        self.assertEqual(self.run_cos(["--project", "alpha"])[0], 3)
        target.kill()
        target.wait()
        self.wait_free()
        time.sleep(0.1)
        self.assertEqual(self.records()[0]["result"], "ended")
        self.assertEqual(self.run_cos(["--project", "alpha"])[0], 0)

    def test_killed_guard_fails_closed_and_release_frees(self):
        target = self.spawn_target(self.proj_dir)
        self.assertEqual(self.real_attach(target.pid)[0], 0)
        os.kill(self.guard_pid(), signal.SIGKILL)
        self.wait_free()
        code, _, err, run = self.run_cos(["--project", "alpha"])
        self.assertEqual((code, run.started), (3, []), err)
        self.assertEqual(self.real_attach(target.pid)[0], 3)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(attach.release(home=self.home, workspace=self.workspace, project="alpha"), 0)
        self.assertIsNone(target.poll())  # the agent itself keeps running
        self.assertEqual(self.run_cos(["--project", "alpha"])[0], 0)

    def test_release_stops_a_live_guard(self):
        target = self.spawn_target(self.proj_dir)
        self.assertEqual(self.real_attach(target.pid)[0], 0)
        guard = self.guard_pid()
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(attach.release(home=self.home, workspace=self.workspace, project="alpha"), 0)
        self.assertIsNone(state.active_lock(self.home, scope="project", project="alpha"))
        self.assertEqual(self.records()[0]["result"], "released")
        self.assertIsNone(target.poll())
        deadline = time.monotonic() + 3
        while self._exists(guard):
            if time.monotonic() > deadline:
                self.fail("guard still running")
            time.sleep(0.05)

    @staticmethod
    def _exists(pid):
        try:
            procinfo.start_time(pid)
            return True
        except (procinfo.ProcessGone, procinfo.Unverifiable):
            return False


if __name__ == "__main__":
    unittest.main()
