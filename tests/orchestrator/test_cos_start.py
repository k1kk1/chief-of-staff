"""Tests for `cos start`: COS_HOME vs COS_WORKSPACE, routing, single-spec rule placement, stale tabs, and state."""
from __future__ import annotations

import contextlib
from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from cos_command import start, state
from cos_command.hosts import KNOWN, UNKNOWN, HostError, LaunchFailed, Receipt
from cos_command.hosts.orca import OrcaAdapter
from cos_orchestrator import projects, start as orch_start
try:
    from . import fake_orca
except ImportError:
    import fake_orca

ROOT = Path(__file__).resolve().parents[2]
COS = ROOT / "bin" / "cos"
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
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "cos"
        self.workspace = self.root / "workspace"
        self.home.mkdir()
        self.workspace.mkdir()
        (self.home / "config.toml").write_text('[default]\nagent = "pi"\n', encoding="utf-8")
        self.env = {
            **os.environ,
            "HOME": str(self.root),
            "COS_HOME": str(self.home),
            "COS_WORKSPACE": str(self.workspace),
            "COS_MEMORY_HOME": str(self.home),
            "GIT_AUTHOR_NAME": "Synthetic",
            "GIT_AUTHOR_EMAIL": "synthetic@example.invalid",
            "GIT_COMMITTER_NAME": "Synthetic",
            "GIT_COMMITTER_EMAIL": "synthetic@example.invalid",
        }
        self.env.pop("PYTHONPATH", None)

    def register(self, slug: str = "alpha", name: str = "Alpha") -> Path:
        repo = self.root / "src" / slug
        repo.mkdir(parents=True)
        subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True, env=self.env, capture_output=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-q", "--allow-empty", "-m", "init"],
                       check=True, env=self.env, capture_output=True)
        proj_dir = self.workspace / "projects" / slug
        proj_dir.mkdir(parents=True, exist_ok=True)
        (proj_dir / "project.md").write_text(f"# {name}\n- ルート: {repo}\n", encoding="utf-8")
        (self.home / "memory.toml").write_text(
            f'[[projects]]\nid = "{slug}"\npaths = ["{repo}"]\nscope = "project"\n',
            encoding="utf-8",
        )
        return repo

    def run_cos(self, argv=(), *, adapter=None, clock=lambda: NOW, **kw):
        adapter = adapter or FakeAdapter()
        kw.setdefault("sessions", lambda: {})
        kw.setdefault("orca_folder", lambda path: None)
        kw.setdefault("cwd", self.workspace)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = start.main(list(argv), env=self.env, clock=clock,
                              adapter_for=lambda host: adapter, **kw)
        return code, out.getvalue(), err.getvalue(), adapter

    def assert_cos_home_pure(self):
        for forbidden in ("AGENTS.md", "AGENTS.cos.md", "projects", "tasks", "local"):
            self.assertFalse((self.home / forbidden).exists(), f"COS_HOME must not contain {forbidden}")


class SingleSpecRulePlacementTest(Base):
    def test_global_places_agents_and_preserves_existing_cos_md(self):
        placed = projects.place_rules(self.workspace)
        self.assertEqual(placed, ["AGENTS.md", "AGENTS.cos.md"])
        self.assertEqual((self.workspace / "AGENTS.md").read_bytes(),
                         (projects.HOME_TEMPLATE / "AGENTS.global.md").read_bytes())
        personal = self.workspace / "AGENTS.cos.md"
        personal.write_text("# owner custom\n", encoding="utf-8")
        # Updating AGENTS.md never overwrites AGENTS.cos.md.
        (self.workspace / "AGENTS.md").write_text("tampered", encoding="utf-8")
        placed_again = projects.place_rules(self.workspace)
        self.assertEqual(placed_again, ["AGENTS.md"])
        self.assertEqual(personal.read_text(encoding="utf-8"), "# owner custom\n")
        self.assert_cos_home_pure()

    def test_project_first_launch_places_same_root_and_common_cos_md_without_overwriting(self):
        repo = self.register("alpha")
        proj = projects.load(self.workspace, "alpha")
        proj_dir = projects.workspace_dir(self.workspace, "alpha")
        self.assertFalse((self.workspace / "AGENTS.cos.md").exists())
        self.assertFalse((proj_dir / "AGENTS.cos.md").exists())

        prepared = projects.prepare_workspace(self.workspace, proj)
        self.assertEqual(prepared, proj_dir)
        self.assertEqual((proj_dir / "AGENTS.md").read_bytes(),
                         (projects.HOME_TEMPLATE / "AGENTS.project.md").read_bytes())
        proj_cos = proj_dir / "AGENTS.cos.md"
        self.assertTrue(proj_cos.is_file())
        self.assertEqual(proj_cos.read_bytes(), (projects.HOME_TEMPLATE / "AGENTS.cos.md").read_bytes())
        common = self.workspace / "AGENTS.cos.md"
        self.assertTrue(common.is_file())
        self.assertEqual(common.read_bytes(), (projects.HOME_TEMPLATE / "AGENTS.cos.md").read_bytes())
        self.assertFalse((repo / "AGENTS.cos.md").exists())

        common.write_text("# user customized common\n", encoding="utf-8")
        proj_cos.write_text("# user customized project\n", encoding="utf-8")
        (proj_dir / "AGENTS.md").write_text("tampered", encoding="utf-8")
        self.assertEqual(projects.place_scope_rules(proj_dir, "project"), ["AGENTS.md"])
        projects.prepare_workspace(self.workspace, proj)
        self.assertEqual((proj_dir / "AGENTS.md").read_bytes(),
                         (projects.HOME_TEMPLATE / "AGENTS.project.md").read_bytes())
        self.assertEqual(common.read_text(encoding="utf-8"), "# user customized common\n")
        self.assertEqual(proj_cos.read_text(encoding="utf-8"), "# user customized project\n")
        self.assertFalse((repo / "AGENTS.cos.md").exists())
        self.assert_cos_home_pure()

    def test_symlinked_cos_md_is_never_overwritten(self):
        outside = self.root / "outside-cos.md"
        outside.write_text("# linked cos\n", encoding="utf-8")
        self.register("alpha")
        proj_dir = projects.workspace_dir(self.workspace, "alpha")
        (self.workspace / "AGENTS.cos.md").symlink_to(outside)
        (proj_dir / "AGENTS.cos.md").symlink_to(self.root / "dangling-cos.md")

        self.assertEqual(projects.place_scope_rules(self.workspace, "global"), ["AGENTS.md"])
        self.assertEqual(projects.place_scope_rules(proj_dir, "project"), ["AGENTS.md"])
        self.assertEqual(outside.read_text(encoding="utf-8"), "# linked cos\n")
        self.assertTrue((proj_dir / "AGENTS.cos.md").is_symlink())
        self.assertFalse((self.root / "dangling-cos.md").exists())

    def test_symlink_agents_md_is_refused_in_global_and_project(self):
        target = self.root / "outside.md"
        target.write_text("do not touch", encoding="utf-8")
        (self.workspace / "AGENTS.md").symlink_to(target)
        with self.assertRaisesRegex(ValueError, "symlink"):
            projects.place_rules(self.workspace)
        self.assertEqual(target.read_text(encoding="utf-8"), "do not touch")

        repo = self.register("alpha")
        (repo / "AGENTS.md").write_text("owner repo rules", encoding="utf-8")
        proj_dir = self.workspace / "projects" / "alpha"
        (proj_dir / "AGENTS.md").symlink_to(target)
        code, _, err, adapter = self.run_cos(["--project", "alpha"])
        self.assertEqual(code, 1)
        self.assertIn("symlink", err)
        self.assertEqual(adapter.started, [])
        self.assertEqual(target.read_text(encoding="utf-8"), "do not touch")
        self.assertEqual((repo / "AGENTS.md").read_text(encoding="utf-8"), "owner repo rules")


class RoutingAndDirectorySeparationTest(Base):
    def test_find_for_path_routes_repo_worktree_and_cos_workspace_repos(self):
        repo = self.register("alpha")
        worktree = self.root / "trees" / "alpha-wt"
        subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", "-b", "wt", str(worktree)],
                       check=True, env=self.env, capture_output=True)
        ws_repo = self.workspace / "projects" / "alpha" / "repos" / "checkout"
        ws_repo.mkdir(parents=True)
        unregistered = self.root / "unregistered"
        unregistered.mkdir()

        for path in (repo, repo / "sub", worktree, self.workspace / "projects" / "alpha", ws_repo):
            with self.subTest(path=str(path)):
                kind, proj = projects.find_for_path(self.home, self.workspace, path)
                self.assertEqual(kind, "project")
                self.assertEqual(proj.slug, "alpha")

        for path in (self.home, self.workspace, unregistered):
            with self.subTest(path=str(path)):
                kind, proj = projects.find_for_path(self.home, self.workspace, path)
                self.assertEqual((kind, proj), ("global", None))

        ws_link = self.root / "ws-link"
        ws_link.symlink_to(self.workspace)
        cwd_link = self.root / "alpha-cwd-link"
        cwd_link.symlink_to(ws_repo)
        for ws_arg, cwd_arg in ((ws_link, ws_repo), (self.workspace, cwd_link), (ws_link, cwd_link)):
            with self.subTest(ws=str(ws_arg), cwd=str(cwd_arg)):
                kind, proj = projects.find_for_path(self.home, ws_arg, cwd_arg)
                self.assertEqual(kind, "project")
                self.assertEqual(proj.slug, "alpha")

    def test_global_and_project_prompts_and_cos_home_purity(self):
        repo = self.register("alpha", "Alpha App")
        (repo / "AGENTS.md").write_text("target repo rules", encoding="utf-8")
        ws_repos = self.workspace / "projects" / "alpha" / "repos"
        ws_repos.mkdir()

        for agent in ("pi", "codex", "claude", "hermes", "antigravity"):
            for scope in ("global", "project"):
                with self.subTest(agent=agent, scope=scope), \
                        mock.patch("cos_command.start.managed_memory_config", return_value=start.MemoryEntryStatus()), \
                        mock.patch("cos_command.start.orch_start.verify_project_memory"):
                    args = ["--agent", agent] + (["--global"] if scope == "global" else ["--project", "alpha"])
                    code, _, err, adapter = self.run_cos(args)
                    self.assertEqual(code, 0, err)
                    req = adapter.started[0]
                    workdir = self.workspace if scope == "global" else self.workspace / "projects" / "alpha"
                    self.assertEqual((req.agent, req.cwd), (agent, workdir))
                    self.assertEqual((workdir / "AGENTS.md").read_bytes(),
                                     (projects.HOME_TEMPLATE / f"AGENTS.{scope}.md").read_bytes())
                    self.assertIn(str(workdir / "AGENTS.md"), req.prompt)
                    self.assertIn(str(self.workspace / "AGENTS.cos.md"), req.prompt)
                    if scope == "project":
                        self.assertIn(str(self.workspace / "projects" / "alpha" / "project.md"), req.prompt)
                        self.assertIn(str(self.workspace / "projects" / "alpha" / "AGENTS.cos.md"), req.prompt)
                        self.assertIn(str(repo / "AGENTS.cos.md"), req.prompt)
                        self.assertIn(str(ws_repos), req.prompt)
                        self.assertIn(str(self.workspace / "tasks"), req.prompt)
                    self.assertNotIn("RECOMMENDED.md", req.prompt)
                    self.assertNotIn("index.md", req.prompt)
                    self.assertIn("読込と確認を終えたら、未確認の作業を勝手に開始せず、簡潔に準備完了を伝えて利用者の依頼を待つ。", req.prompt)
                    if scope == "global":
                        self.assertTrue(req.prompt.startswith("このセッションは全体用の COS Orchestrator。"))
                        self.assertIn("欠落や設定外の内容を推測して補わない。対象プロジェクトの AGENTS.md・CLAUDE.md は改変しない。", req.prompt)
                    for tool_name in ("memory_view", "memory_logs", "memory_search",
                                      "memory_zoom", "memory_date", "memory_origin"):
                        self.assertIn(tool_name, req.prompt)
                    self.assert_cos_home_pure()
        self.assertEqual((repo / "AGENTS.md").read_text(encoding="utf-8"), "target repo rules")

    def test_memory_unconfirmed_prompts_are_separated_by_cause(self):
        repo = self.register("alpha", "Alpha App")
        proj = projects.load(self.workspace, "alpha")
        custom_memory_home = self.root / "mem-home"
        env = {**self.env, "COS_MEMORY_HOME": str(custom_memory_home)}

        # 1. memory_id is None (unregistered or mismatched memory.toml)
        (self.home / "memory.toml").unlink()
        _, _, prompt_missing = orch_start.target(self.home, self.workspace, proj, {}, env,
                                                 managed_entry=False, agent="pi")
        self.assertIn(str(custom_memory_home / "memory.toml"), prompt_missing)
        self.assertNotIn("~/.cos/memory.toml", prompt_missing)

        # Restore memory.toml in custom COS_MEMORY_HOME so memory_id matches "alpha"
        custom_memory_home.mkdir(parents=True, exist_ok=True)
        (custom_memory_home / "memory.toml").write_text(
            f'[[projects]]\nid = "alpha"\npaths = ["{repo}"]\nscope = "project"\n',
            encoding="utf-8",
        )

        # 2. Codex trust pending -> does not blame memory.toml, forbids recursive cos start
        _, _, prompt_codex = orch_start.target(self.home, self.workspace, proj, {}, env,
                                               managed_entry=False, trust_pending=True, agent="codex")
        self.assertIn("Codex の作業フォルダ信頼・hook/MCP 承認が未確認のため project 設定からの記憶入口は未確定", prompt_codex)
        self.assertIn("このセッション内から `cos start` を再実行せず", prompt_codex)
        self.assertNotIn("memory.toml", prompt_codex)

        # 3. Hermes / Antigravity -> startup snapshot guidance, no memory.toml
        for agent in ("hermes", "antigravity"):
            _, _, prompt_snap = orch_start.target(self.home, self.workspace, proj, {}, env,
                                                  managed_entry=False, agent=agent)
            self.assertIn("起動時スナップショット", prompt_snap)
            self.assertNotIn("memory.toml", prompt_snap)

        # 4. Other unmanaged (e.g. pi/claude without installed hooks) -> working folder MCP/hook unconfirmed
        _, _, prompt_other = orch_start.target(self.home, self.workspace, proj, {}, env,
                                               managed_entry=False, agent="pi")
        self.assertIn("作業フォルダの COS Memory MCP/hook 設定が未確認", prompt_other)
        self.assertNotIn("memory.toml", prompt_other)

        # 5. memory_startup_fallback includes all 6 tool names even on error fallback
        err_fallback = orch_start.memory_startup_fallback(
            "project", "alpha", env=env, run=mock.Mock(side_effect=OSError("no db")))
        for tool_name in ("memory_view", "memory_logs", "memory_search",
                          "memory_zoom", "memory_date", "memory_origin"):
            self.assertIn(tool_name, err_fallback)

    def test_missing_or_invalid_config_exits_2_with_doc_guidance(self):
        (self.home / "config.toml").unlink()
        code, _, err, adapter = self.run_cos()
        self.assertEqual((code, adapter.started), (2, []))
        self.assertIn("config.toml", err)
        self.assertIn("docs/orchestrator/cos-orchestrator-setup.md", err)
        self.assertFalse((self.home / "state").exists())

        (self.home / "config.toml").write_text('[start]\nhost = "nowhere"\n', encoding="utf-8")
        code, _, err, adapter = self.run_cos()
        self.assertEqual((code, adapter.started), (2, []))
        self.assertIn("docs/orchestrator/cos-orchestrator-setup.md", err)

    def test_invalid_or_missing_project_exits_2(self):
        code, _, _, adapter = self.run_cos(["--project", "nowhere"])
        self.assertEqual((code, adapter.started), (2, []))
        bad_dir = self.workspace / "projects" / "bad"
        bad_dir.mkdir(parents=True)
        (bad_dir / "project.md").write_text("# Bad\n- ルート: relative/path\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            projects.load(self.workspace, "bad")
        with self.assertRaises(ValueError):
            projects.load(self.workspace, "../escape")
        self.assertEqual(projects.registered(self.workspace), [])


class StateAndLaunchLifecycleTest(Base):
    def test_print_has_no_side_effect_and_no_cos_home_artifacts(self):
        self.register("alpha")
        code, out, err, adapter = self.run_cos(["--project", "alpha", "--print"])
        self.assertEqual(code, 0, err)
        self.assertEqual(adapter.started, [])
        self.assertFalse((self.home / "state").exists())
        self.assertFalse((self.workspace / "projects" / "alpha" / "AGENTS.md").exists())
        self.assert_cos_home_pure()
        payload = json.loads(out)
        self.assertEqual(payload["title"], "COS Orchestrator | alpha")
        self.assertEqual(payload["workdir"], str(self.workspace / "projects" / "alpha"))

    def test_state_roundtrip_and_launch_errors(self):
        path = state.begin(self.home, agent="pi", host="orca", command=["orca", "pi"], now=NOW)
        self.assertEqual(state.last(self.home)["result"], state.STARTING)
        state.finish(path, result=state.STARTED, session="s1")
        line = state.describe(state.last(self.home), NOW + timedelta(hours=2))
        self.assertIn("session s1", line)
        self.assertIn("2.0 時間前", line)

        code, out, _, _ = self.run_cos(adapter=FakeAdapter(receipt=Receipt("orca", "pi", UNKNOWN)),
                                       clock=lambda: NOW + timedelta(seconds=1))
        self.assertEqual(code, 1)
        self.assertEqual(state.last(self.home)["result"], state.UNKNOWN)

        code, _, _, _ = self.run_cos(adapter=FakeAdapter(error=LaunchFailed("bad", 3, "", "boom")),
                                     clock=lambda: NOW + timedelta(seconds=2))
        self.assertEqual(code, 3)
        self.assertEqual(state.last(self.home)["result"], state.FAILED)

        code, out, _, _ = self.run_cos(clock=lambda: NOW + timedelta(hours=1))
        self.assertEqual(code, 0)
        self.assertIn("前回起動:", out)

        code, _, err, _ = self.run_cos(adapter=FakeAdapter(rename_error=HostError("no tab")),
                                       clock=lambda: NOW + timedelta(hours=2))
        self.assertEqual(code, 1)
        self.assertIn("not named", err)

    def test_state_last_is_scoped_and_ignores_legacy_records_when_scope_given(self):
        self.register("alpha")
        self.register("beta")
        # Legacy record without scope/project
        legacy_path = state.begin(self.home, agent="pi", host="orca", command=["orca", "pi"], now=NOW)
        state.finish(legacy_path, result=state.STARTED, session="legacy-s")

        self.assertEqual(state.last(self.home)["session"], "legacy-s")
        self.assertIsNone(state.last(self.home, scope="global", project=None))
        self.assertIsNone(state.last(self.home, scope="project", project="alpha"))

        # Global launch does not see legacy record
        code, out, _, adapter_g1 = self.run_cos(
            ["--global"], adapter=FakeAdapter(Receipt("orca", "pi", KNOWN, "chat", "s-global")),
            clock=lambda: NOW + timedelta(minutes=1),
        )
        self.assertEqual(code, 0)
        self.assertNotIn("前回起動:", out)
        self.assertNotIn("前回起動:", adapter_g1.started[0].prompt)

        # Project alpha launch does not see global launch
        code, out, _, adapter_a1 = self.run_cos(
            ["--project", "alpha"], adapter=FakeAdapter(Receipt("orca", "pi", KNOWN, "chat", "s-alpha")),
            clock=lambda: NOW + timedelta(minutes=2),
        )
        self.assertEqual(code, 0)
        self.assertNotIn("前回起動:", out)
        self.assertNotIn("s-global", adapter_a1.started[0].prompt)

        # Project beta launch does not see alpha or global
        code, out, _, adapter_b1 = self.run_cos(
            ["--project", "beta"], adapter=FakeAdapter(Receipt("orca", "pi", KNOWN, "chat", "s-beta")),
            clock=lambda: NOW + timedelta(minutes=3),
        )
        self.assertEqual(code, 0)
        self.assertNotIn("前回起動:", out)

        # Second alpha launch sees s-alpha only; second global sees s-global only
        code, out_a2, _, adapter_a2 = self.run_cos(
            ["--project", "alpha"], clock=lambda: NOW + timedelta(minutes=4),
        )
        self.assertEqual(code, 0)
        self.assertIn("s-alpha", out_a2)
        self.assertIn("s-alpha", adapter_a2.started[0].prompt)
        self.assertNotIn("s-global", adapter_a2.started[0].prompt)
        self.assertNotIn("s-beta", adapter_a2.started[0].prompt)

        code, out_g2, _, adapter_g2 = self.run_cos(
            ["--global"], clock=lambda: NOW + timedelta(minutes=5),
        )
        self.assertEqual(code, 0)
        self.assertIn("s-global", out_g2)
        self.assertIn("s-global", adapter_g2.started[0].prompt)
        self.assertNotIn("s-alpha", adapter_g2.started[0].prompt)

        self.assertEqual(state.last(self.home, scope="project", project="beta")["session"], "s-beta")

    def test_open_tab_reused_unlisted_stops_and_stale_tab_renamed_on_new(self):
        self.register("alpha")
        code, _, err, adapter = self.run_cos(
            ["--project", "alpha"],
            sessions=lambda: {"COS Orchestrator | alpha": {"orcaSessionId": "s-1", "state": "idle"}},
        )
        self.assertEqual((code, adapter.started), (0, []))
        self.assertIn("already open", err)

        code, _, _, adapter = self.run_cos(["--project", "alpha"], sessions=lambda: None)
        self.assertEqual((code, adapter.started), (1, []))
        code, _, _, adapter = self.run_cos(["--project", "alpha", "--new"], sessions=lambda: None)
        self.assertEqual((code, len(adapter.started)), (0, 1))

        # Real fake orca stale_tab rename verification.
        orca = fake_orca.install(self.root / "bin")
        old_ms = 1795399613340
        pattern = "旧 | {title} {until}まで"
        (self.home / "config.toml").write_text(f'[default]\nagent = "pi"\n[orca]\nstale_tab = "{pattern}"\n',
                                               encoding="utf-8")
        env = {**self.env, "PATH": f"{self.root / 'bin'}:{self.env['PATH']}",
               "ORCA_AGENTS": json.dumps([{"orcaSessionId": "s-old", "title": "COS Orchestrator | 全体",
                                           "state": "done", "updatedAt": old_ms}])}
        with mock.patch.dict(os.environ, env):
            proc = subprocess.run([sys.executable, str(COS), "start", "--global", "--new"],
                                  cwd=self.workspace, env=env, text=True, capture_output=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        renames = [c["argv"] for c in fake_orca.calls(orca) if c["argv"][:2] == ["chat", "rename"]]
        expected_until = datetime.fromtimestamp(old_ms / 1000, timezone.utc).astimezone().strftime("%m/%d %H:%M")
        self.assertEqual(renames, [
            ["chat", "rename", "--session", "s-old", "--name", f"旧 | COS Orchestrator | 全体 {expected_until}まで", "--json"],
            ["chat", "rename", "--session", "synthetic-pi", "--name", "COS Orchestrator | 全体", "--json"],
        ])


if __name__ == "__main__":
    unittest.main()
