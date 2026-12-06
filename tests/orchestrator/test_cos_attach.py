"""Persistent scope registration regression tests.

The former PID guard/kqueue handshake, signalling and liveness tests covered a removed design.
The surviving process-scan, lock, CLI, status, Memory isolation and fail-closed guarantees are
covered here and in test_cos_start/test_cos_status; PID reuse is no longer an identity mechanism.
"""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock
from cos_command import attach, state, start, procinfo
from cos_orchestrator import status
from datetime import datetime, timezone
from .test_cos_start import Base

NOW = lambda: datetime.now(timezone.utc)


def proc(pid=900, *, comm="claude", cwd=None, uid=None, ppid=1, argv=None, path=None):
    return procinfo.ProcInfo(pid=pid, ppid=ppid, uid=os.getuid() if uid is None else uid, comm=comm,
                             start_us=111, cwd=str(cwd) if cwd is not None else None, argv=argv, path=path)


class CliAndScanTests(unittest.TestCase):
    def test_bad_arguments_never_reach_launch(self):
        cases = [["--global", "--source", ""], ["--global", "--session-id", ""],
                 ["--global", "--project", ""], ["--project", ""],
                 ["--attach", "--global", "--source", "orca", "--session-id", "x", "--agent", ""],
                 ["--release", "--global", "--source", "orca", "--session-id", "x", "--model", ""],
                 ["--attach", "--global"], ["--release", "--global", "--source", "orca"],
                 ["--attach", "--release", "--global", "--source", "orca", "--session-id", "x"]]
        for case in cases:
            with self.subTest(case=case), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as cm:
                    start.parse_arguments(case)
                self.assertEqual(cm.exception.code, 2)

    def test_help_describes_normal_start_and_limits(self):
        help_text = start.argument_parser().format_help()
        for word in ("ターミナル", "プロジェクト", "エージェント", "起動せず", "本人認証", "完全削除"):
            self.assertIn(word, help_text)

    def test_agent_identification(self):
        for name, expected in (("claude", "claude"), ("pi", "pi"), ("codex", "codex"),
                               ("agy", "antigravity"), ("antigravity", "antigravity"), ("codex-code-mode", None)):
            self.assertEqual(attach.agent_kind(proc(comm=name)), expected)
        self.assertEqual(attach.agent_kind(proc(comm="node", argv=("node", "/bin/codex.js"))), "codex")
        self.assertEqual(attach.agent_kind(proc(comm="1.2", path="/x/claude/versions/1.2")), "claude")

    def test_scan_filters_user_and_trees_and_reports_unknowns(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            parent = proc(pid=900, cwd=root)
            child = proc(pid=901, ppid=900, cwd=root)
            unknown = proc(pid=902)
            other = proc(pid=903, uid=os.getuid() + 1)
            table = {x.pid: x for x in (parent, child, unknown, other)}
            found = attach.running_agents(list_pids=lambda: list(table), inspect=table.__getitem__)
            self.assertEqual([x.pid for x in found], [900, 901, 902])
            seen = attach.unaccounted(lambda: found, root, None, inspect=table.__getitem__)
            self.assertEqual([x.pid for x in seen.found], [900])
            self.assertEqual([x.pid for x in seen.unchecked], [902])
            seen = attach.unaccounted(lambda: found[:2], root, None, exclude={900}, inspect=table.__getitem__)
            self.assertFalse(seen)
            def broken():
                raise procinfo.Unverifiable("scan error")
            self.assertIn("確認できなかった", attach.describe_unaccounted(attach.unaccounted(broken, root, None), "全体"))

    @unittest.skipUnless(sys.platform == "darwin", "macOS process inspection")
    def test_real_process_inspection(self):
        me = procinfo.inspect(os.getpid())
        self.assertEqual((me.uid, me.pid), (os.getuid(), os.getpid()))
        self.assertTrue(os.path.samefile(me.cwd, os.getcwd()))

    def test_lock_info_rewrite_preserves_valid_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            with state.ScopeLock(Path(tmp), scope="global", agent="x" * 300) as lock:
                state.write_lock_info(lock.fd, {"mode": "start", "pid": 2, "agent": "pi"})
                self.assertEqual(json.loads(lock.path.read_text())["pid"], 2)
                self.assertNotIn("xxx", lock.path.read_text())

    @unittest.skipUnless(sys.platform == "darwin", "macOS process listing")
    def test_real_process_list_and_scan(self):
        me = procinfo.inspect(os.getpid())
        def inspect(pid):
            if pid == me.pid:
                return proc(pid=me.pid, comm="antigravity", cwd=me.cwd)
            return procinfo.inspect(pid)
        found = attach.running_agents(inspect=inspect)
        self.assertIn(me.pid, [item.pid for item in found])

class RegistrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / "home"
        self.ws = Path(self.tmp.name) / "workspace"
        self.args = dict(home=self.home, workspace=self.ws, project=None, source="orca", session_id="abc", clock=NOW)
        self.patcher = mock.patch.object(attach.procinfo, "SUPPORTED", True)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def call(self, func, **changes):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return func(**(self.args | changes))

    def test_persistence_conflict_wrong_release_and_status(self):
        self.assertEqual(self.call(attach.register), 0)
        self.assertEqual(self.call(attach.register), 3)
        self.assertEqual(self.call(attach.release, session_id="other"), 2)
        self.assertEqual(self.call(attach.release, source="codex"), 2)
        self.assertIn("明示解除", status._last_launch(self.home, "global", None))
        record = attach.read_registration(self.home, "global", None)
        self.assertEqual(record["status"], "active")
        self.assertEqual(self.call(attach.release), 0)
        self.assertEqual(attach.read_registration(self.home, "global", None)["status"], "released")
        self.assertEqual(self.call(attach.register, source="codex"), 0)

    def test_status_does_not_claim_registered_process_is_unregistered(self):
        self.ws.mkdir()
        self.assertEqual(self.call(attach.register), 0)
        line = status._last_launch(self.home, "global", None, lambda: [proc(cwd=self.ws)], self.ws)
        self.assertIn("登録中", line)
        self.assertIn("対応は判別できない", line)
        self.assertNotIn("登録の外", line)
        self.assertNotIn("確認し で", line)

    def test_corrupt_record_fails_closed(self):
        self.assertEqual(self.call(attach.register), 0)
        path = attach.registration_path(self.home, "global", None)
        changed = json.loads(path.read_text())
        changed["status"] = "released"
        for raw in (b"{", b"\xff", b"{}", json.dumps(changed).encode()):
            path.write_bytes(raw)
            self.assertEqual(self.call(attach.register), 1)
            self.assertEqual(self.call(attach.release), 1)
            self.assertIn("要確認", status._last_launch(self.home, "global", None))

    def test_scope_lock_excludes_register_and_release(self):
        with state.ScopeLock(self.home, scope="global", agent="test"):
            self.assertEqual(self.call(attach.register), 3)
            self.assertEqual(self.call(attach.release), 3)
        self.assertIsNone(attach.read_registration(self.home, "global", None))

    def test_unsupported_os_refuses_changes(self):
        with mock.patch.object(attach.procinfo, "SUPPORTED", False):
            self.assertEqual(self.call(attach.register), 2)
            self.assertEqual(self.call(attach.release), 2)
        self.assertFalse(self.home.exists())

    def test_invalid_identity(self):
        for source, sid in (("", "x"), ("orca", "a\nb"), ("orca", ""), ("../x", "x")):
            self.assertEqual(self.call(attach.register, source=source, session_id=sid), 2)
        self.assertFalse(self.home.exists())

    def test_new_home_private_and_unsafe_home_rejected(self):
        old = os.umask(0o022)
        try:
            self.assertEqual(self.call(attach.register), 0)
        finally:
            os.umask(old)
        self.assertEqual(self.home.stat().st_mode & 0o777, 0o700)
        self.assertEqual((self.home / "state").stat().st_mode & 0o777, 0o700)
        self.home.chmod(0o755)
        self.assertEqual(self.call(attach.release), 1)
        with self.assertRaises(PermissionError):
            attach.read_registration(self.home, "global", None)
        self.home.chmod(0o700)
        self.assertEqual(attach.read_registration(self.home, "global", None)["status"], "active")

    def test_invalid_release_project_does_not_create_lock(self):
        for project in ("typo", "../bad"):
            self.assertEqual(self.call(attach.release, project=project), 2)
        self.assertFalse(self.home.exists())

    def test_empty_global_release_creates_nothing(self):
        self.assertEqual(self.call(attach.release), 0)
        self.assertFalse(self.home.exists())

    def test_private_directories_and_strict_schema(self):
        self.assertEqual(self.call(attach.register), 0)
        path = attach.registration_path(self.home, "global", None)
        original = json.loads(path.read_text())
        for changes in ({"released_at": "bad"}, {"extra": 123}):
            changed = original | changes
            changed["checksum"] = attach._checksum(changed)
            path.write_text(json.dumps(changed))
            self.assertEqual(self.call(attach.release), 1)
        path.write_text(json.dumps(original))
        for directory, mode in ((path.parent, 0o755), (path.parent.parent, 0o777)):
            directory.chmod(mode)
            self.assertEqual(self.call(attach.release), 1)
            directory.chmod(0o700)
        self.assertEqual(self.call(attach.register, clock=lambda: datetime.now()), 2)

    def test_home_and_registration_directory_symlinks_fail_closed(self):
        self.assertEqual(self.call(attach.register), 0)
        path = attach.registration_path(self.home, "global", None)
        saved = path.read_bytes()
        path.unlink()
        path.symlink_to(path.parent / "missing")
        self.assertEqual(self.call(attach.release), 1)
        path.unlink()
        path.write_bytes(saved)
        path.chmod(0o600)
        for directory in (path.parent, path.parent.parent, self.home):
            moved = directory.with_name(directory.name + "-real")
            directory.rename(moved)
            directory.symlink_to(moved, target_is_directory=True)
            try:
                self.assertEqual(self.call(attach.release), 1)
                with self.assertRaises((OSError, ValueError)):
                    attach.read_registration(self.home, "global", None)
            finally:
                directory.unlink()
                moved.rename(directory)

    def test_release_write_failure_and_sync_failure(self):
        self.assertEqual(self.call(attach.register), 0)
        with mock.patch.object(state, "_write", side_effect=OSError("disk")):
            self.assertEqual(self.call(attach.release), 1)
        self.assertEqual(attach.read_registration(self.home, "global", None)["status"], "active")
        with mock.patch.object(attach, "_sync_directory", side_effect=OSError("sync")), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(attach.release(**self.args), 1)
        self.assertIn("書込済み", err.getvalue())
        self.assertEqual(attach.read_registration(self.home, "global", None)["status"], "released")

    def test_schema_rejects_bad_version_timestamp_mode_and_fifo(self):
        self.assertEqual(self.call(attach.register), 0)
        path = attach.registration_path(self.home, "global", None)
        original = json.loads(path.read_text())
        for changes in ({"version": True}, {"registered_at": None}):
            record = original | changes
            record["checksum"] = attach._checksum(record)
            path.write_text(json.dumps(record))
            self.assertEqual(self.call(attach.release), 1)
        path.write_text(json.dumps(original))
        path.chmod(0o644)
        self.assertEqual(self.call(attach.release), 1)
        path.unlink()
        os.mkfifo(path)
        self.assertEqual(self.call(attach.release), 1)

    def test_sync_failure_reports_uncertain_committed_result(self):
        with mock.patch.object(attach, "_sync_directory", side_effect=[None, OSError("sync")]), \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(attach.register(**self.args), 1)
        self.assertIn("書込済み", err.getvalue())
        self.assertEqual(attach.read_registration(self.home, "global", None)["status"], "active")

    @unittest.skipUnless(sys.platform == "darwin", "macOS registration")
    def test_concurrent_release_is_idempotent(self):
        self.assertEqual(self.call(attach.register), 0)
        code = ("from pathlib import Path; from datetime import datetime,timezone; "
                "from cos_command import attach; import sys; "
                "sys.exit(attach.release(home=Path(sys.argv[1]),workspace=Path(sys.argv[2]),project=None,"
                "source='orca',session_id='abc',clock=lambda:datetime.now(timezone.utc)))")
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[2] / "src"))
        children = [subprocess.Popen([sys.executable, "-c", code, str(self.home), str(self.ws)],
                                     env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(8)]
        results = [p.wait(timeout=10) for p in children]
        for p in children:
            p.communicate()
        self.assertEqual(results, [0] * 8)

    def test_registration_does_not_touch_memory_or_workspace(self):
        self.ws.mkdir()
        marker = self.ws / "marker"
        marker.write_text("unchanged")
        self.home.mkdir(mode=0o700)
        memory = self.home / "memory.toml"
        memory.write_text("unchanged")
        self.assertEqual(self.call(attach.register), 0)
        self.assertEqual(self.call(attach.release), 0)
        self.assertEqual(memory.read_text(), "unchanged")
        self.assertEqual(list(self.ws.iterdir()), [marker])
        self.assertFalse((self.home / "cos.sqlite3").exists())

    def test_failed_write_never_reports_success(self):
        with mock.patch.object(state, "_write", side_effect=OSError("disk error")):
            self.assertEqual(self.call(attach.register), 1)

    @unittest.skipUnless(sys.platform == "darwin", "macOS registration")
    def test_registration_survives_process_kill(self):
        code = ("from pathlib import Path; from datetime import datetime,timezone; "
                "from cos_command import attach; import os,signal,sys; "
                "rc=attach.register(home=Path(sys.argv[1]),workspace=Path(sys.argv[2]),project=None,"
                "source='orca',session_id='abc',clock=lambda:datetime.now(timezone.utc)); "
                "assert rc == 0; os.kill(os.getpid(),signal.SIGKILL)")
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[2] / "src"))
        result = subprocess.run([sys.executable, "-c", code, str(self.home), str(self.ws)],
                                env=env, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, -9)
        self.assertEqual(attach.read_registration(self.home, "global", None)["status"], "active")
        self.assertEqual(self.call(attach.register), 3)

    def test_concurrent_processes_register_once(self):
        cmd = [sys.executable, "-c", "from pathlib import Path; from datetime import datetime,timezone; from cos_command import attach; import sys; sys.exit(attach.register(home=Path(sys.argv[1]),workspace=Path(sys.argv[2]),project=None,source=\"test\",session_id=sys.argv[3],clock=lambda:datetime.now(timezone.utc)))", str(self.home), str(self.ws)]
        with mock.patch.dict(os.environ, {"PYTHONPATH": str(Path(__file__).resolve().parents[2] / "src")}):
            children = [subprocess.Popen(cmd + [str(i)], stdout=subprocess.PIPE, stderr=subprocess.PIPE) for i in range(8)]
            results = [p.wait(timeout=10) for p in children]
            for p in children:
                p.communicate()
        if sys.platform == "darwin":
            self.assertEqual(results.count(0), 1)
            self.assertTrue(all(x in (0, 3) for x in results), results)
        else:
            self.assertEqual(results, [2] * 8)


class StartIntegrationTests(Base):
    def test_upgrade_from_84836ca_state_755(self):
        # 84836ca creates the middle directory using parents=True under umask 022.
        legacy_state = self.home / "state"
        legacy_state.mkdir(mode=0o755)
        legacy_state.chmod(0o755)
        (legacy_state / "locks").mkdir(mode=0o700)
        (legacy_state / "launches").mkdir(mode=0o700)
        self.assertEqual(self.run_cos(["--global"])[0], 0)
        self.assertNotIn("要確認", status._last_launch(self.home, "global", None))
        identity = ["--global", "--source", "orca", "--session-id", "id"]
        with mock.patch.object(attach.procinfo, "SUPPORTED", True):
            self.assertEqual(self.run_cos(["--attach", *identity])[0], 0)
            self.assertEqual(self.run_cos(["--global"])[0], 3)
            self.assertEqual(self.run_cos(["--release", *identity])[0], 0)
        self.assertEqual(legacy_state.stat().st_mode & 0o777, 0o755)

    def test_cli_attach_release_and_status(self):
        identity = ["--global", "--source", "orca", "--session-id", "session-1"]
        with mock.patch.object(attach.procinfo, "SUPPORTED", True):
            self.assertEqual(self.run_cos(["--attach", *identity])[0], 0)
            self.assertEqual(self.run_cos(["--global"])[0], 3)
            self.assertIn("session-1", status._last_launch(self.home, "global", None))
            self.assertEqual(self.run_cos(["--release", *identity])[0], 0)
            self.assertEqual(self.run_cos(["--global"])[0], 0)

    def test_antigravity_registration_blocks_before_install(self):
        args = dict(home=self.home, workspace=self.workspace, project=None, source="test", session_id="id", clock=NOW)
        with mock.patch.object(attach.procinfo, "SUPPORTED", True), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(attach.register(**args), 0)
        path = attach.registration_path(self.home, "global", None)
        for expected in (3, 1):
            code, _, _, run = self.run_cos(["--global", "--agent", "antigravity"])
            self.assertEqual(code, expected)
            self.assertFalse(run.started)
            self.assertFalse((self.workspace / ".agents").exists())
            self.assertFalse((self.workspace / "AGENTS.md").exists())
            path.write_text("{")

    def test_non_macos_unregistered_start_and_corruption(self):
        with mock.patch.object(attach.procinfo, "SUPPORTED", False):
            self.assertEqual(self.run_cos(["--global"])[0], 0)
            path = attach.registration_path(self.home, "global", None)
            path.parent.mkdir(mode=0o700)
            path.write_text("{")
            path.chmod(0o600)
            self.assertEqual(self.run_cos(["--global"])[0], 1)
            self.assertIn("要確認", status._last_launch(self.home, "global", None))

    def test_orphaned_project_release(self):
        self.register("alpha")
        args = dict(home=self.home, workspace=self.workspace, project="alpha", source="orca", session_id="id", clock=NOW)
        with mock.patch.object(attach.procinfo, "SUPPORTED", True), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(attach.register(**args), 0)
            (self.workspace / "projects" / "alpha" / "project.md").unlink()
            self.assertEqual(attach.release(**(args | {"session_id": "wrong"})), 2)
            path = attach.registration_path(self.home, "project", "alpha")
            original = path.read_bytes()
            path.write_text("{")
            self.assertEqual(attach.release(**args), 1)
            path.write_bytes(original)
            self.assertEqual(attach.release(**args), 0)

    def test_symlink_directory_and_other_scope_fail_closed(self):
        self.register("alpha")
        args = dict(home=self.home, workspace=self.workspace, project=None, source="orca", session_id="id", clock=NOW)
        with mock.patch.object(attach.procinfo, "SUPPORTED", True), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(attach.register(**args), 0)
        source = attach.registration_path(self.home, "global", None)
        target = attach.registration_path(self.home, "project", "alpha")
        target.write_bytes(source.read_bytes())
        target.chmod(0o600)
        self.assertEqual(self.run_cos(["--project", "alpha"])[0], 1)
        target.unlink()
        target.symlink_to(source)
        self.assertEqual(self.run_cos(["--project", "alpha"])[0], 1)
        target.unlink()
        target.mkdir()
        self.assertEqual(self.run_cos(["--project", "alpha"])[0], 1)

    def test_start_advisory_scan_keeps_starting(self):
        code, _, err, run = self.run_cos(["--global"], sessions=lambda: [proc(cwd=self.workspace)])
        self.assertEqual(code, 0)
        self.assertTrue(run.started)
        self.assertIn("対応は判別できない", err)

    def test_status_excludes_lock_holder_descendants(self):
        child = proc(pid=900, ppid=os.getpid(), cwd=self.workspace)
        with state.ScopeLock(self.home, scope="global", agent="pi"):
            text = status._last_launch(self.home, "global", None, lambda: [child], self.workspace)
        self.assertIn("pid=", text)
        self.assertNotIn("pid=900", text)

    def test_start_waits_for_concurrent_release(self):
        args = dict(home=self.home, workspace=self.workspace, project=None, source="orca", session_id="id", clock=NOW)
        with mock.patch.object(attach.procinfo, "SUPPORTED", True), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(attach.register(**args), 0)
        entered, proceed, contended = threading.Event(), threading.Event(), threading.Event()
        releases, starts = [], []
        real_flock = state.fcntl.flock
        def observe_flock(fd, operation):
            try:
                return real_flock(fd, operation)
            except BlockingIOError:
                if threading.current_thread().name == "waiting-start":
                    contended.set()
                raise
        def sync(_path):
            entered.set()
            self.assertTrue(proceed.wait(3))
        def run_release():
            releases.append(attach.release(**args))
        def run_start():
            starts.append(self.run_cos(["--global"])[0])
        with mock.patch.object(attach.procinfo, "SUPPORTED", True), mock.patch.object(attach, "_sync_directory", sync), \
                mock.patch.object(state.fcntl, "flock", side_effect=observe_flock):
            first = threading.Thread(target=run_release)
            first.start()
            self.assertTrue(entered.wait(3))
            second = threading.Thread(target=run_start, name="waiting-start")
            second.start()
            try:
                self.assertTrue(contended.wait(3), "start never encountered the held scope lock")
            finally:
                proceed.set()
            first.join(5)
            second.join(5)
        self.assertEqual(releases, [0])
        self.assertEqual(starts, [0])

    def test_registration_is_scoped_and_does_not_configure_memory(self):
        self.register("alpha")
        before = (self.home / "memory.toml").read_bytes()
        with mock.patch.object(attach.procinfo, "SUPPORTED", True), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(attach.register(home=self.home, workspace=self.workspace, project="alpha",
                                             source="orca", session_id="chat", clock=NOW), 0)
        self.assertEqual(self.run_cos(["--project", "alpha"])[0], 3)
        self.assertEqual(self.run_cos(["--global"])[0], 0)
        self.assertEqual((self.home / "memory.toml").read_bytes(), before)

    def test_active_and_damaged_registration_block_start_without_placement(self):
        args = dict(home=self.home, workspace=self.workspace, project=None, source="orca", session_id="abc", clock=NOW)
        with mock.patch.object(attach.procinfo, "SUPPORTED", True), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(attach.register(**args), 0)
        code, _, _, run = self.run_cos(["--global"])
        self.assertEqual(code, 3)
        self.assertFalse(run.started)
        self.assertFalse((self.workspace / "AGENTS.md").exists())
        with mock.patch.object(attach.procinfo, "SUPPORTED", False):
            code, _, err, run = self.run_cos(["--global"])
            self.assertEqual(code, 3)
            self.assertIn("この OS では解除未対応", err)
            self.assertFalse(run.started)
        attach.registration_path(self.home, "global", None).write_text("{", encoding="utf-8")
        code, _, _, run = self.run_cos(["--global"])
        self.assertEqual(code, 1)
        self.assertFalse(run.started)
