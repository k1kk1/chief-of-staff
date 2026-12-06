"""Persistent scope registration regression tests."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from cos_command import attach, state, start
from cos_orchestrator import status
from datetime import datetime, timezone
from .test_cos_start import Base

NOW = lambda: datetime.now(timezone.utc)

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

    def test_registration_does_not_touch_memory_or_workspace(self):
        self.ws.mkdir()
        marker = self.ws / "marker"
        marker.write_text("unchanged")
        self.home.mkdir()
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
            code, _, _, run = self.run_cos(["--global"])
            self.assertEqual(code, 3)
            self.assertFalse(run.started)
        attach.registration_path(self.home, "global", None).write_text("{", encoding="utf-8")
        code, _, _, run = self.run_cos(["--global"])
        self.assertEqual(code, 1)
        self.assertFalse(run.started)
