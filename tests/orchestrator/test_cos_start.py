"""cos start/restart with a temp COS_HOME, a fake adapter, a fake sync and a fake clock: no host, DB or model."""
from __future__ import annotations

import contextlib
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from cos_command import start, state
from cos_command.hosts import KNOWN, UNKNOWN, HostError, LaunchFailed, Receipt

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)


class FakeAdapter:
    def __init__(self, receipt=None, error=None, rename_error=None):
        self.receipt = receipt or Receipt("orca", "pi", KNOWN, "chat", "s1", stdout="out\n")
        self.error, self.rename_error = error, rename_error
        self.started, self.renamed = [], []

    def launch_argv(self, request):
        return ["fake", request.agent]

    def start(self, request):
        self.started.append(request)
        if self.error:
            raise self.error
        return self.receipt

    def rename(self, receipt, label):
        self.renamed.append(label)
        if self.rename_error:
            raise self.rename_error


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "cos"
        self.home.mkdir()
        (self.home / "config.toml").write_text('[default]\nagent = "pi"\n', encoding="utf-8")
        self.env = {"HOME": str(self.root), "COS_HOME": str(self.home), "COS_MEMORY_HOME": str(self.root / "mem"),
                    "CHIEF_OF_STAFF_WORKSPACE_ROOT": str(self.root / "ws")}
        (self.root / "mem" / "conversation").mkdir(parents=True)
        (self.root / "mem" / "conversation" / "index.md").write_text("- 会話: 3\nbody\n", encoding="utf-8")

    def run_cos(self, argv=(), *, restart=False, adapter=None, sync=None, clock=lambda: NOW, **kw):
        adapter = adapter or FakeAdapter()
        kw.setdefault("sessions", lambda: {})
        kw.setdefault("orca_folder", lambda path: None)
        kw.setdefault("cwd", self.home)  # COS-008: the directory picks the orchestrator; ~/.cos is 全体
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = start.main(list(argv), restart=restart, sync=sync, env=self.env, clock=clock,
                              adapter_for=lambda host: adapter, **kw)
        return code, out.getvalue(), err.getvalue(), adapter

    def workspace(self, name, *, launches=(), returns=(), verified=(), pending=False):
        task = self.root / "ws" / name / "task"
        for part in ("launches", "returns"):
            (task / part).mkdir(parents=True)
        for session in launches:
            (task / "launches" / f"{session}.json").write_text("{}", encoding="utf-8")
        for session in returns:
            (task / "returns" / f"{session}.json").write_text("{}", encoding="utf-8")
        for session in verified:
            (task / "returns" / f"{session}-verification.json").write_text("{}", encoding="utf-8")
        if pending:
            (task / "launch-pending.json").write_text("{}", encoding="utf-8")


class ScopeMatrixTest(Base):
    def test_all_agents_start_and_restart_with_scope_paths(self):
        from cos_orchestrator import projects
        root = self.root / 'project'
        root.mkdir()
        (root / 'AGENTS.md').write_text('project owner')
        projects.register(self.home, root, 'alpha')
        (self.root / 'mem' / 'config.toml').write_text(
            f'[[projects]]\nid = "alpha"\npaths = ["{root}"]\nscope = "project"\n')
        with mock.patch('cos_orchestrator.start.managed_memory_config', return_value=start.MemoryEntryStatus()), \
                mock.patch('cos_orchestrator.start.verify_project_memory'), \
                mock.patch('cos_orchestrator.projects.worktrees', return_value=[]), \
                mock.patch('cos_orchestrator.projects.automation_runs', return_value=[]):
            for agent in ('codex', 'claude', 'pi', 'hermes'):
                for scope in ('global', 'project'):
                    for restart in (False, True):
                        with self.subTest(agent=agent, scope=scope, restart=restart):
                            args = ['--agent', agent] + (['--global'] if scope == 'global' else ['--project', 'alpha'])
                            code, _, err, adapter = self.run_cos(args, restart=restart, sync=lambda: 0)
                            self.assertEqual(code, 0, err)
                            request = adapter.started[0]
                            workdir = self.home if scope == 'global' else self.home / 'projects/alpha'
                            self.assertEqual(request.agent, agent)
                            self.assertEqual(request.cwd, workdir)
                            self.assertIn(str(workdir / 'AGENTS.md'), request.prompt)
                            self.assertIn(str(self.home / 'AGENTS.cos.md'), request.prompt)
                            if scope == 'project':
                                self.assertIn(str(root / 'AGENTS.cos.md'), request.prompt)
                                self.assertIn(str(root / '.cos/project.toml'), request.prompt)
                            self.assertEqual((workdir / 'AGENTS.md').read_bytes(),
                                             (projects.HOME_TEMPLATE / f'AGENTS.{scope}.md').read_bytes())
        self.assertEqual((root / 'AGENTS.md').read_text(), 'project owner')


class StateTest(Base):
    def test_record_roundtrip_and_describe(self):
        path = state.begin(self.home, agent="pi", host="orca", command=["orca", "pi"], now=NOW)
        self.assertEqual(state.last(self.home)["result"], state.STARTING)
        state.finish(path, result=state.STARTED, session="s1")
        record = state.last(self.home)
        line = state.describe(record, NOW + timedelta(hours=2))
        self.assertIn("orca/pi", line)
        self.assertIn("session s1", line)
        self.assertIn("2.0 時間前", line)
        self.assertNotIn("結果不明", line)
        self.assertEqual(list(path.parent.glob(".tmp-*")), [])

    def test_unfinished_record_reads_as_unknown(self):
        state.begin(self.home, agent="pi", host="orca", command=[], now=NOW)
        self.assertIn("結果不明", state.describe(state.last(self.home), NOW))

    def test_last_is_newest_and_skips_corrupt_files(self):
        state.finish(state.begin(self.home, agent="a", host="orca", command=[], now=NOW), result=state.STARTED)
        newer = state.begin(self.home, agent="b", host="orca", command=[], now=NOW + timedelta(seconds=1))
        self.assertEqual(state.last(self.home)["agent"], "b")
        newer.write_text("{broken", encoding="utf-8")
        self.assertEqual(state.last(self.home)["agent"], "a")

    def test_no_history_gives_none(self):
        self.assertIsNone(state.last(self.home))


class PendingTest(Base):
    def test_lists_only_unverified_delegations(self):
        self.workspace("t-done", launches=["a"], returns=["a"], verified=["a"])
        self.workspace("t-wait", launches=["b"])
        self.workspace("t-verify", launches=["c"], returns=["c"])
        self.workspace("t-unknown", pending=True)
        found = "\n".join(start.pending_delegations(self.env))
        self.assertNotIn("t-done", found)
        self.assertIn("t-wait: session b 返却待ち", found)
        self.assertIn("t-verify: session c 返却済み・検証待ち", found)
        self.assertIn("t-unknown: 委任の起動結果が不明", found)

    def test_missing_root_is_empty(self):
        self.assertEqual(start.pending_delegations(self.env), [])


class StartTest(Base):
    def test_prompt_has_previous_launch_and_pending_and_launch_is_recorded(self):
        state.finish(state.begin(self.home, agent="pi", host="orca", command=[], now=NOW - timedelta(hours=3)),
                     result=state.STARTED, session="old")
        self.workspace("t1", launches=["s9"])
        code, out, err, adapter = self.run_cos()
        self.assertEqual(code, 0)
        self.assertIn("前回起動:", out)
        self.assertIn("session old", out)
        prompt = adapter.started[0].prompt
        self.assertIn("前回起動:", prompt)
        self.assertIn("t1: session s9 返却待ち", prompt)
        self.assertIn("Pi project extension", prompt)
        self.assertNotIn("index.md", prompt)
        record = state.last(self.home)
        self.assertEqual((record["result"], record["session"], record["host"]), (state.STARTED, "s1", "orca"))
        self.assertEqual(adapter.renamed, ["COS Orchestrator | 全体"])
        self.assertIn("登録済みプロジェクト: なし", prompt)

    def test_no_history_omits_line_and_no_pending_says_none(self):
        code, out, _, adapter = self.run_cos()
        self.assertEqual(code, 0)
        self.assertNotIn("前回起動", out)
        self.assertIn("未照合の委任: なし", adapter.started[0].prompt)

    def test_plain_start_does_not_sync(self):
        sync = mock.Mock(return_value=0)
        self.assertFalse(start.SYNC_ON_START)
        self.run_cos(sync=sync)
        sync.assert_not_called()
        self.assertNotIn("sync", state.last(self.home))

    def test_failed_launch_is_recorded_and_returns_host_exit(self):
        adapter = FakeAdapter(error=LaunchFailed("bad", 3, "", "boom"))
        code, _, err, _ = self.run_cos(adapter=adapter)
        self.assertEqual(code, 3)
        self.assertEqual(state.last(self.home)["result"], state.FAILED)

    def test_unknown_receipt_is_nonzero_recorded_and_not_relaunched(self):
        adapter = FakeAdapter(receipt=Receipt("orca", "pi", UNKNOWN))
        code, _, err, _ = self.run_cos(adapter=adapter)
        self.assertEqual(code, 1)
        self.assertEqual(len(adapter.started), 1)
        self.assertEqual(adapter.renamed, [])
        self.assertEqual(state.last(self.home)["result"], state.UNKNOWN)
        self.assertIn("Do not start again", err)

    def test_unexpected_exception_after_launch_is_unknown_not_retried(self):
        adapter = FakeAdapter(error=RuntimeError("lost"))
        code, _, err, _ = self.run_cos(adapter=adapter)
        self.assertEqual((code, len(adapter.started)), (1, 1))
        self.assertEqual(state.last(self.home)["result"], state.UNKNOWN)

    def test_next_start_shows_unknown_warning_but_still_starts(self):
        self.run_cos(adapter=FakeAdapter(receipt=Receipt("orca", "pi", UNKNOWN)))
        code, out, _, adapter = self.run_cos(clock=lambda: NOW + timedelta(hours=1))
        self.assertEqual(code, 0)
        self.assertIn("結果不明", out)
        self.assertEqual(len(adapter.started), 1)

    def test_rename_failure_is_reported_but_launch_stays_recorded(self):
        adapter = FakeAdapter(rename_error=HostError("no tab"))
        code, _, err, _ = self.run_cos(adapter=adapter)
        self.assertEqual(code, 1)
        self.assertIn("not named", err)
        self.assertEqual(state.last(self.home)["result"], state.STARTED)

    def test_record_failure_before_launch_stops(self):
        with mock.patch("cos_command.state.begin", side_effect=OSError("disk")):
            code, _, err, adapter = self.run_cos()
        self.assertEqual((code, adapter.started), (1, []))
        self.assertIn("nothing was started", err)

    def test_bad_host_config_stops_before_any_side_effect(self):
        (self.home / "config.toml").write_text('[start]\nhost = "nowhere"\n', encoding="utf-8")
        adapter = FakeAdapter()
        with self.assertRaises(SystemExit) as caught, contextlib.redirect_stderr(io.StringIO()):
            self.run_cos(adapter=adapter, restart=True, sync=mock.Mock())
        self.assertEqual(caught.exception.code, 2)
        self.assertEqual(adapter.started, [])
        self.assertFalse((self.home / "state").exists())

    def test_print_has_no_side_effect(self):
        sync = mock.Mock()
        code, out, _, adapter = self.run_cos(["--print"], restart=True, sync=sync)
        self.assertEqual(code, 0)
        sync.assert_not_called()
        self.assertEqual(adapter.started, [])
        self.assertFalse((self.home / "state").exists())
        self.assertIn("argv", out)


class ProjectStartTest(Base):
    def register(self):
        (self.home / "projects").mkdir()
        (self.home / "projects" / "alpha.md").write_text(f"# Alpha\n- ルート: {self.root / 'alpha'}\n",
                                                        encoding="utf-8")
        (self.root / 'mem' / 'config.toml').write_text(
            f'[[projects]]\nid = "alpha"\npaths = ["{self.root / "alpha"}"]\nscope = "project"\n', encoding='utf-8')

    def test_project_start_names_the_tab_and_runs_in_its_workspace(self):
        self.register()
        folders = []
        code, _, err, adapter = self.run_cos(["--project", "alpha"], orca_folder=folders.append)
        self.assertEqual(code, 0, err)
        request = adapter.started[0]
        workdir = self.home / "projects" / "alpha"
        self.assertEqual((request.worktree, request.cwd, folders), (f"path:{workdir.resolve()}", workdir, [workdir]))
        self.assertIn("担当範囲:", request.prompt)
        self.assertIn("AGENTS.cos.md", request.prompt)
        self.assertIn(str(workdir / "AGENTS.md"), request.prompt)
        from cos_orchestrator import projects
        self.assertEqual((workdir / "AGENTS.md").read_bytes(),
                         (projects.HOME_TEMPLATE / "AGENTS.project.md").read_bytes())
        self.assertIn("Pi project extension", request.prompt)
        self.assertNotIn("index.md", request.prompt)
        self.assertTrue((self.home / "projects" / "alpha" / ".pi" / "settings.json").is_file())
        self.assertEqual(adapter.renamed, ["COS Orchestrator | alpha"])

    def test_open_tab_is_reused_before_sync_and_record(self):
        self.register()
        sync = mock.Mock(return_value=0)
        code, _, err, adapter = self.run_cos(["--project", "alpha"], restart=True, sync=sync,
                                             sessions=lambda: {"COS Orchestrator | alpha": {"orcaSessionId": "s"}})
        self.assertEqual((code, adapter.started), (0, []))
        sync.assert_not_called()
        self.assertIsNone(state.last(self.home))
        self.assertIn("already open", err)

    def test_unlisted_tabs_stop_unless_new(self):
        code, _, _, adapter = self.run_cos(sessions=lambda: None)
        self.assertEqual((code, adapter.started), (1, []))
        code, _, _, adapter = self.run_cos(["--new"], sessions=lambda: None)
        self.assertEqual((code, len(adapter.started)), (0, 1))

    def test_unregistered_project_is_a_usage_error(self):
        with self.assertRaises(SystemExit) as caught, contextlib.redirect_stderr(io.StringIO()):
            self.run_cos(["--project", "nowhere"])
        self.assertEqual(caught.exception.code, 2)


class RestartTest(Base):
    def test_sync_runs_before_launch_and_its_measurement_is_recorded(self):
        order = []
        adapter = FakeAdapter()
        orig = adapter.start
        adapter.start = lambda request: (order.append("start"), orig(request))[1]
        ticks = iter([10.0, 12.5])
        code, *_ = self.run_cos(restart=True, adapter=adapter, monotonic=lambda: next(ticks),
                                sync=lambda: order.append("sync") or 0)
        self.assertEqual((code, order), (0, ["sync", "start"]))
        self.assertEqual(state.last(self.home)["sync"], {"seconds": 2.5, "code": 0})

    def test_sync_failure_suppresses_launch_and_record(self):
        code, _, err, adapter = self.run_cos(restart=True, sync=lambda: 3)
        self.assertEqual((code, adapter.started), (3, []))
        self.assertIn("nothing was started", err)
        self.assertIsNone(state.last(self.home))

    def test_sync_exception_suppresses_launch(self):
        def boom():
            raise RuntimeError("db locked")
        code, _, err, adapter = self.run_cos(restart=True, sync=boom)
        self.assertEqual((code, adapter.started), (1, []))

    def test_default_sync_calls_memory_ct_sync_only(self):
        with mock.patch("cos_memory.cli.main", return_value=0) as memory:
            self.assertEqual(start.run_sync(), 0)
        memory.assert_called_once_with(["ct", "sync"])


if __name__ == "__main__":
    unittest.main()
