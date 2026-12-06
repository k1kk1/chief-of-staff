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


def proc(pid=4242, *, comm="claude", cwd=None, uid=UID, start_us=111, argv=None, ppid=1, path=None):
    return procinfo.ProcInfo(pid=pid, ppid=ppid, uid=uid, comm=comm, start_us=start_us,
                             cwd=None if cwd is None else str(cwd), argv=argv, path=path)


class FakeGuard:
    """Stands in for the detached guard: a thread that holds dups of the inherited fds (the caller closes its
    copies of the guard-side pipe ends) and speaks the real handshake: armed -> commit -> attached + watching.

    answer: "ready" (normal), "fail gone" / "fail X" (fails to arm), None (never answers),
    "exit-after-armed" (dies before reading the commit), "exit-before-watching" (reads the commit and dies
    without confirming), "spawn-error"."""

    def __init__(self, answer="ready"):
        self.answer, self.calls, self.killed, self.got_commit = answer, [], False, None
        self.fds: dict[str, int] = {}
        self.thread = None

    def __call__(self, **kw):
        import threading
        self.calls.append(kw)
        if self.answer == "spawn-error":
            raise OSError("spawn refused")
        self.fds = {name: os.dup(kw[name]) for name in ("lock_fd", "ready_fd", "commit_fd")}
        self.record = kw["record"]
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()
        return self

    def send(self, line):
        try:
            os.write(self.fds["ready_fd"], (line + "\n").encode())
        except (OSError, KeyError):
            pass

    def run(self):
        if self.answer is None:
            return
        if self.answer.startswith("fail"):
            self.send(self.answer)
            return self.die()
        self.send("armed 555 99")
        if self.answer == "exit-after-armed":
            return self.die()
        self.got_commit = attach.LineReader(self.fds["commit_fd"]).line(5)
        if self.answer == "exit-before-watching" or self.got_commit != "commit":
            return self.die()
        state.finish(self.record, result=state.ATTACHED, guard_pid=555, guard_started_us=99)
        self.send("watching")

    def committed(self) -> bytes:
        if self.thread:
            self.thread.join(5)
        return (self.got_commit + "\n").encode() if self.got_commit else b""

    # Popen-like surface used on failure
    def poll(self):
        return None if "lock_fd" in self.fds else 0

    def kill(self):
        self.killed = True
        self.die()

    def wait(self, timeout=None):
        return 0

    def die(self):
        for name in list(self.fds):
            try:
                os.close(self.fds.pop(name))
            except (OSError, KeyError):
                pass


class AttachBase(Base):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(procinfo, "SUPPORTED", True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.register("alpha")
        self.proj_dir = self.workspace / "projects" / "alpha"

    def attach(self, *, info=None, project="alpha", agent=None, alive=lambda *a, **k: True, guard=None,
               timeout=1.0, sessions=attach.no_sessions):
        info = info or proc(cwd=self.proj_dir)
        guard = guard or FakeGuard()
        self.addCleanup(guard.die)
        err, out = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
            code = attach.attach(home=self.home, workspace=self.workspace, pid=info.pid, project=project,
                                 agent=agent, inspect=lambda pid: info, alive=alive, spawn=guard,
                                 sessions=sessions, clock=lambda: NOW, ready_timeout=timeout)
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
                 (proc(comm="codex-code-mode"), None),  # helper sharing codex's cwd, not its lifetime
                 (proc(comm="codex-aarch64-a"), None), (proc(comm="pi"), "pi"),
                 (proc(comm="2.1.332", path="/Users/u/.local/share/claude/versions/2.1.332"), "claude"),
                 (proc(comm="2.1.332", path="/opt/other/versions/2.1.332"), None),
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
        self.assertEqual((record["mode"], record["result"], record["agent_pid"], record["agent_started_us"],
                          record["guard_pid"], record["guard_started_us"]), ("attach", "attached", 4242, 111, 555, 99))
        self.assertEqual(guard.committed(), b"commit\n")  # confirmed only after the record says attached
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
        with mock.patch.object(attach.LineReader, "line", side_effect=KeyboardInterrupt), \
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


class UnaccountedSessionTest(AttachBase):
    """Agents in the scope's workspace that no lock accounts for: reported, never blocking (a worker agent in the
    same folder looks the same, and a session without a process right now is invisible)."""

    def test_cos_start_warns_but_still_starts(self):
        resumed = proc(pid=900, cwd=self.proj_dir)
        elsewhere = proc(pid=901, cwd=self.workspace)  # the 全体 workspace is another scope
        code, _, err, run = self.run_cos(["--project", "alpha"], sessions=lambda: [resumed, elsewhere])
        self.assertEqual(code, 0, err)
        self.assertEqual(len(run.started), 1)
        self.assertIn("pid=900 agent=claude", err)
        self.assertNotIn("901", err)
        self.assertIn("Worker", err)
        self.assertIn("cos start --attach --print", err)
        self.assertNotIn("--attach --pid 900", err)  # never points the user at a pid that may be a worker
        code, _, err, _ = self.run_cos(["--project", "alpha"], sessions=lambda: [elsewhere])
        self.assertNotIn("注意", err)

    def test_children_of_one_session_are_reported_once(self):
        parent = proc(pid=900, cwd=self.proj_dir)
        child = proc(pid=950, ppid=900, cwd=self.proj_dir)
        no_inspect = lambda pid: self.fail(pid)
        seen = attach.unaccounted(lambda: [parent, child], self.workspace, "alpha", inspect=no_inspect)
        self.assertEqual([info.pid for info in seen.found], [900])
        self.assertFalse(attach.unaccounted(lambda: [parent, child], self.workspace, "alpha", exclude={900},
                                            inspect=no_inspect))

    def test_attach_skips_its_target_its_children_and_its_wrapper(self):
        wrapper = proc(pid=4200, comm="node", argv=("node", "/x/bin/codex.js"), cwd=self.proj_dir)
        target = proc(pid=4242, ppid=4200, comm="codex", cwd=self.proj_dir)
        helper = proc(pid=4300, ppid=4242, cwd=self.proj_dir)
        table = {4200: wrapper, 4242: target, 4300: helper}
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            code = attach.attach(home=self.home, workspace=self.workspace, pid=4242, project="alpha", agent=None,
                                 inspect=table.__getitem__, alive=lambda *a, **k: True, spawn=FakeGuard(),
                                 sessions=lambda: list(table.values()))
        self.assertEqual(code, 0, err.getvalue())
        self.assertNotIn("エージェントが稼働中", err.getvalue())

    def test_another_agent_in_the_workspace_is_reported_not_blocking(self):
        target = proc(pid=4242, cwd=self.proj_dir)
        worker = proc(pid=7000, cwd=self.proj_dir)
        code, _, err, guard = self.attach(info=target, sessions=lambda: [target, worker])
        self.assertEqual(code, 0, err)
        self.assertIn("pid=7000", err)

    def test_scan_problems_are_reported_not_hidden(self):
        def broken():
            raise procinfo.Unverifiable("proc_listallpids failed")
        code, _, err, run = self.run_cos(["--project", "alpha"], sessions=broken)
        self.assertEqual((code, len(run.started)), (0, 1))
        self.assertIn("確認できなかった", err)
        unreadable = proc(pid=905, cwd=None)
        code, _, err, _ = self.run_cos(["--project", "alpha"], sessions=lambda: [unreadable])
        self.assertIn("pid=905", err)
        self.assertIn("判定していない", err)

    def test_running_agents_keeps_only_own_agent_processes(self):
        table = {1: procinfo.Unverifiable("root"), 2: proc(pid=2, comm="zsh"), 3: proc(pid=3),
                 4: proc(pid=4, uid=UID + 1), 5: procinfo.ProcessGone(5), 6: proc(pid=6, comm="codex-code-mode")}

        def inspect(pid):
            value = table[pid]
            if isinstance(value, Exception):
                raise value
            return value
        found = attach.running_agents(list_pids=lambda: list(table), inspect=inspect)
        self.assertEqual([info.pid for info in found], [3])


class HandshakeTest(AttachBase):
    """Success is reported only after the guard confirms it is watching (fake guard speaking the protocol)."""

    def test_guard_that_dies_before_confirming_is_never_reported_as_registered(self):
        for answer in ("exit-after-armed", "exit-before-watching"):
            with self.subTest(answer=answer):
                code, out, err, guard = self.attach(guard=FakeGuard(answer), timeout=2)
                self.assertEqual((code, out), (1, ""), err)
                self.assertIsNone(state.active_lock(self.home, scope="project", project="alpha"))
                self.assertEqual(self.records()[-1]["result"], "failed")
                self.assertIsNone(attach.live_attachment(self.home, scope="project", project="alpha",
                                                         alive=lambda *a, **k: True))


class ReleaseHonestyTest(AttachBase):
    def held(self, info):
        lock = state.ScopeLock(self.home, scope="project", project="alpha", agent="claude", mode="attach")
        lock.__enter__()
        state.write_lock_info(lock.fd, info)
        self.addCleanup(lock.__exit__, None, None, None)
        return lock

    def release(self, **kw):
        err, out = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
            code = attach.release(home=self.home, workspace=self.workspace, project="alpha", clock=lambda: NOW,
                                  sleep=lambda s: None, **kw)
        return code, out.getvalue(), err.getvalue()

    def test_stopped_guard_is_reported_as_not_yet_released(self):
        self.held({"mode": "attach", "pid": 555, "guard_started_us": 99})
        code, out, err = self.release(start_time=lambda pid: (UID, 99), kill=lambda *a: None, timeout=0)
        self.assertEqual((code, out), (1, ""))
        self.assertIn("解除はまだ完了していない", err)

    def test_scope_taken_by_someone_else_after_the_guard_is_reported(self):
        lock = self.held({"mode": "attach", "pid": 555, "guard_started_us": 99})

        def kill(pid, sig):  # the guard ends and a cos start takes the scope at once
            state.write_lock_info(lock.fd, {"mode": "start", "pid": 777, "agent": "pi"})
        code, out, err = self.release(start_time=lambda pid: (UID, 99), kill=kill, timeout=5)
        self.assertEqual((code, out), (3, ""))
        self.assertIn("別の起動・登録", err)

    def test_unknown_or_unconfirmed_holder_sends_nothing(self):
        for info, expected, message in (({}, 1, "確認できない"),
                                        ({"mode": "attach", "pid": 555}, 3, "登録処理の途中")):
            with self.subTest(info=info):
                lock = self.held(info)
                if not info:
                    os.ftruncate(lock.fd, 0)
                sent = []
                code, _, err = self.release(kill=lambda *a: sent.append(a), timeout=0)
                self.assertEqual((code, sent), (expected, []))
                self.assertIn(message, err)
                lock.__exit__(None, None, None)

    def test_lock_info_rewrite_never_reads_empty(self):
        lock = self.held({"mode": "attach", "pid": 1, "agent": "x" * 300})
        state.write_lock_info(lock.fd, {"mode": "attach", "pid": 2})
        text = lock.path.read_text(encoding="utf-8")
        self.assertEqual(json.loads(text)["pid"], 2)
        self.assertNotIn("xxx", text)


class StatusAttachTest(AttachBase):
    def status_text(self, alive, sessions=lambda: []):
        before = {p: p.read_bytes() for p in self.home.rglob("*") if p.is_file()}
        out = io.StringIO()
        probes = status.Probes(memory=lambda path, env: {}, schedule=lambda env: [], which=lambda c: "/bin/x",
                               exists=lambda p: True, port_open=lambda h, p: True, cwd=self.root,
                               memory_projects=lambda env: [], alive=alive, sessions=sessions)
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
        self.assertEqual(self.records()[0]["result"], "attached")  # status never closes records


class StatusUnaccountedTest(StatusAttachTest):
    def test_unaccounted_session_is_shown_as_a_note(self):
        text = self.status_block(sessions=lambda: [proc(pid=900, cwd=self.proj_dir)])
        self.assertIn("pid=900 agent=claude", text)
        self.assertIn("Worker", text)
        self.assertNotIn("拒否", text)

    def test_lock_holders_agent_is_not_reported(self):
        with state.ScopeLock(self.home, scope="project", project="alpha", agent="pi"):
            child = proc(pid=900, ppid=os.getpid(), cwd=self.proj_dir)  # launched by that cos start
            text = self.status_block(sessions=lambda: [child])
        self.assertIn("稼働中（pid=", text)
        self.assertNotIn("注意", text)

    def test_scan_failure_is_reported(self):
        def broken():
            raise procinfo.Unverifiable("x")
        self.assertIn("確認できなかった", self.status_block(sessions=broken, row="  全体  前回"))

    def status_block(self, sessions, row="  alpha "):
        out = io.StringIO()
        probes = status.Probes(memory=lambda path, env: {}, schedule=lambda env: [], which=lambda c: "/bin/x",
                               exists=lambda p: True, port_open=lambda h, p: True, cwd=self.root,
                               memory_projects=lambda env: [], alive=lambda *a, **k: False, sessions=sessions)
        with contextlib.redirect_stdout(out):
            status.main([], env=self.env, probes=probes)
        lines = out.getvalue().splitlines()
        start = next(i for i, line in enumerate(lines) if line.startswith(row))
        return "\n".join([lines[start]] + [line for line in lines[start + 1:start + 2] if line.startswith("      ")])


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

    def guard_with_dead_caller(self, *, before_armed: bool):
        """Spawn the real guard as attach() would, then behave like a caller that died (no commit)."""
        target = self.spawn_target(self.proj_dir)
        lock = state.ScopeLock(self.home, scope="project", project="alpha", agent="claude", mode="attach")
        lock.__enter__()
        record = state.begin(self.home, agent="claude", command=[], scope="project", project="alpha",
                             mode=state.ATTACH_MODE, result=state.ATTACHING,
                             extra={"agent_pid": target.pid, "agent_started_us": procinfo.start_time(target.pid)[1]})
        ready_r, ready_w = os.pipe()
        commit_r, commit_w = os.pipe()
        if before_armed:
            os.close(ready_r)  # the caller is gone: the guard's "armed" write fails with EPIPE
        guard = attach.spawn_guard(home=self.home, record=record, scope="project", project="alpha",
                                   agent="claude", pid=target.pid, start_us=procinfo.start_time(target.pid)[1],
                                   lock_fd=lock.fd, ready_fd=ready_w, commit_fd=commit_r)
        if not before_armed:
            self.assertTrue(attach.LineReader(ready_r).line(5).startswith("armed "))
            os.close(ready_r)
        for fd in (ready_w, commit_r, commit_w):
            os.close(fd)  # the caller's end of the commit pipe closes without "commit"
        lock.handoff()  # a dying caller closes its fd without unlocking
        self.assertEqual(guard.wait(timeout=10), 1)
        self.wait_free()
        self.assertIsNone(target.poll())
        return self.records()[0]

    def test_caller_death_before_or_after_armed_leaves_no_registration(self):
        for before in (True, False):
            with self.subTest(before_armed=before):
                record = self.guard_with_dead_caller(before_armed=before)
                self.assertEqual(record["result"], "failed")
                self.assertIn("confirm", record["note"])
                # nothing is left that would make cos start fail closed
                self.assertEqual(self.run_cos(["--project", "alpha"])[0], 0)
                for path in state.launches_dir(self.home).glob("*.json"):
                    path.unlink()

    def stalled_attach(self, target, during_stall):
        """Real attach() with the real guard, stalled between "armed" and the commit (as a stopped caller)."""
        real_block = signal.pthread_sigmask

        def stall(how, mask):
            result = real_block(how, mask)
            if how == signal.SIG_BLOCK:
                during_stall()
            return result
        spawn = lambda **kw: attach.spawn_guard(**kw, commit_timeout=0.3)
        with mock.patch.object(attach.signal, "pthread_sigmask", side_effect=stall), \
                contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            code = attach.attach(home=self.home, workspace=self.workspace, pid=target.pid, project="alpha",
                                 agent=None, inspect=self.as_claude, spawn=spawn, sessions=attach.no_sessions)
        return code, out.getvalue(), err.getvalue()

    def assert_nothing_registered(self, target):
        self.wait_free()
        self.assertEqual(self.records()[-1]["result"], "failed")
        self.assertIsNone(attach.live_attachment(self.home, scope="project", project="alpha"))
        self.assertIsNone(target.poll())
        self.assertEqual(self.run_cos(["--project", "alpha"])[0], 0)

    def test_guard_timing_out_before_the_commit_is_not_reported_as_registered(self):
        target = self.spawn_target(self.proj_dir)
        code, out, err = self.stalled_attach(target, lambda: time.sleep(0.8))  # past the guard's 0.3 s wait
        self.assertEqual((code, out), (1, ""), err)
        self.assert_nothing_registered(target)

    def test_release_arriving_before_the_commit_is_not_reported_as_registered(self):
        target = self.spawn_target(self.proj_dir)

        def release_now():
            guard = state.active_lock(self.home, scope="project", project="alpha")["pid"]
            os.kill(guard, signal.SIGTERM)  # what --release sends after verifying the guard
            time.sleep(0.5)
        code, out, err = self.stalled_attach(target, release_now)
        self.assertEqual((code, out), (1, ""), err)
        self.assert_nothing_registered(target)

    def test_real_process_scan_finds_an_agent_in_the_workspace(self):
        target = self.spawn_target(self.proj_dir)
        inspect = lambda pid: self.as_claude(pid) if pid == target.pid else procinfo.inspect(pid)
        agents = attach.running_agents(inspect=inspect)  # the real proc_listallpids over every process
        self.assertIn(target.pid, [info.pid for info in agents])
        seen = attach.unaccounted(lambda: agents, self.workspace, "alpha", inspect=inspect)
        self.assertEqual([info.pid for info in seen.found], [target.pid])
        self.assertIsNone(procinfo.inspect(target.pid).argv)  # argv/env are not read for non-node processes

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
