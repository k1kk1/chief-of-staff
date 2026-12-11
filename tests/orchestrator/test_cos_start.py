"""Tests for `cos start`: COS_HOME vs COS_WORKSPACE, routing, single-spec rule placement, terminal launch, and state."""
from __future__ import annotations

import contextlib
from datetime import datetime, timedelta, timezone
import fcntl
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from cos_command import agents, start, state
from cos_orchestrator import projects, start as orch_start

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)


class FakeRun:
    """Stands in for subprocess.run: records the agent CLI argv and cwd instead of starting it."""

    def __init__(self, returncode=0, error=None):
        self.returncode, self.error = returncode, error
        self.started = []

    def __call__(self, command, cwd=None):
        self.started.append((command, cwd))
        if self.error:
            raise self.error
        return subprocess.CompletedProcess(command, self.returncode)


def local_minute(moment: datetime) -> str:
    return moment.astimezone().strftime("%Y-%m-%d %H:%M")


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "cos"
        self.workspace = self.root / "workspace"
        self.home.mkdir(mode=0o700)
        self.workspace.mkdir()
        (self.home / "config.toml").write_text('[default]\nagent = "pi"\n', encoding="utf-8")
        self.env = {
            **os.environ,
            "HOME": str(self.root),
            "COS_HOME": str(self.home),
            "COS_WORKSPACE": str(self.workspace),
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

    def run_cos(self, argv=(), *, run=None, clock=lambda: NOW, **kw):
        run = run or FakeRun()
        kw.setdefault("cwd", self.workspace)
        kw.setdefault("sessions", lambda: [])  # no live agent processes unless a test says so
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = start.main(list(argv), env=self.env, clock=clock, run=run, **kw)
        return code, out.getvalue(), err.getvalue(), run

    def assert_cos_home_pure(self):
        for forbidden in ("AGENTS.md", "projects", "tasks", "local"):
            self.assertFalse((self.home / forbidden).exists(), f"COS_HOME must not contain {forbidden}")


def seeded(scope: str) -> bytes:
    """The user rule seed with the scope's product reference line under its heading."""
    lines = (projects.HOME_TEMPLATE / "AGENTS.md").read_text(encoding="utf-8").splitlines()
    lines.insert(1, projects._reference_line(scope))
    return ("\n".join(lines) + "\n").encode()


class SingleSpecRulePlacementTest(Base):
    def test_global_places_product_symlink_and_user_rules(self):
        self.assertEqual(projects.place_rules(self.workspace, self.home), [])
        product = self.workspace / "AGENTS.global.md"
        self.assertTrue(product.is_symlink())
        self.assertEqual(product.resolve(), (self.home / "AGENTS.global.md").resolve())
        self.assertEqual(product.read_bytes(), (projects.HOME_TEMPLATE / "AGENTS.global.md").read_bytes())
        self.assertTrue((self.home / "AGENTS.project.md").is_file())
        self.assertTrue((self.home / "AGENTS.common.md").is_file())
        common = self.workspace / "AGENTS.common.md"  # the rules common to both orchestrators
        self.assertTrue(common.is_symlink())
        self.assertEqual(common.resolve(), (self.home / "AGENTS.common.md").resolve())
        user_file = self.workspace / "AGENTS.md"
        self.assertEqual(user_file.read_bytes(), seeded("global"))
        # Nothing changes on a second run, and user edits survive; a missing
        # product reference is added once, without touching the rest.
        self.assertEqual(projects.place_rules(self.workspace, self.home), [])
        user_file.write_text("# owner custom\n", encoding="utf-8")
        projects.place_rules(self.workspace, self.home)
        updated = user_file.read_text(encoding="utf-8")
        self.assertTrue(updated.startswith("# owner custom\n"))
        self.assertIn("`./AGENTS.global.md`", updated)
        projects.place_rules(self.workspace, self.home)
        self.assertEqual(user_file.read_text(encoding="utf-8"), updated)
        # A file that only names the product rules (an earlier seed) still gets the line that leads to them.
        earlier = ("# COS オーケストレーター — 個別ルール（編集可）\n\n"
                   "製品ルール（`AGENTS.global.md`／`AGENTS.project.md`）から参照される個別ルール。\n")
        user_file.write_text(earlier, encoding="utf-8")
        projects.place_rules(self.workspace, self.home)
        lines = user_file.read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[1], projects._reference_line("global"))
        self.assertEqual(lines[:1] + lines[2:], earlier.splitlines())
        self.assert_cos_home_pure()

    def test_project_first_launch_places_product_symlink_and_user_rules(self):
        repo = self.register("alpha")
        proj = projects.load(self.workspace, "alpha")
        proj_dir = projects.workspace_dir(self.workspace, "alpha")
        self.assertFalse((proj_dir / "AGENTS.project.md").exists())
        self.assertFalse((proj_dir / "AGENTS.md").exists())

        self.assertEqual(projects.prepare_workspace(self.workspace, proj, self.home), [])
        self.assertTrue((self.workspace / "AGENTS.global.md").is_symlink())
        product = proj_dir / "AGENTS.project.md"
        self.assertTrue(product.is_symlink())
        self.assertEqual(product.resolve(), (self.home / "AGENTS.project.md").resolve())
        self.assertEqual(product.read_bytes(), (projects.HOME_TEMPLATE / "AGENTS.project.md").read_bytes())
        common_link = proj_dir / "AGENTS.common.md"
        self.assertTrue(common_link.is_symlink())
        self.assertEqual(common_link.resolve(), (self.home / "AGENTS.common.md").resolve())
        self.assertEqual((proj_dir / "AGENTS.md").read_bytes(), seeded("project"))
        self.assertEqual((self.workspace / "AGENTS.md").read_bytes(), seeded("global"))
        self.assertFalse((repo / "AGENTS.project.md").exists())
        self.assertFalse((repo / "AGENTS.global.md").exists())
        self.assertFalse((repo / "AGENTS.md").exists())

        (proj_dir / "AGENTS.md").write_text("# user customized project\n", encoding="utf-8")
        (self.workspace / "AGENTS.md").write_text("# user customized common\n", encoding="utf-8")
        product.unlink()
        product.write_text("tampered", encoding="utf-8")
        self.assertEqual(projects.place_scope_rules(proj_dir, "project", self.home), [proj_dir / "AGENTS.project.md.bak"])
        self.assertTrue(product.is_symlink())
        self.assertIn("AGENTS.project.md", (proj_dir / "AGENTS.md").read_text(encoding="utf-8"))
        projects.prepare_workspace(self.workspace, proj, self.home)
        self.assertIn("AGENTS.global.md", (self.workspace / "AGENTS.md").read_text(encoding="utf-8"))
        self.assertFalse((repo / "AGENTS.md").exists())
        self.assert_cos_home_pure()

    def test_symlinked_user_agents_md_is_never_touched(self):
        outside = self.root / "outside-agents.md"
        outside.write_text("# linked user rules\n", encoding="utf-8")
        self.register("alpha")
        proj_dir = projects.workspace_dir(self.workspace, "alpha")
        (self.workspace / "AGENTS.md").symlink_to(outside)
        (proj_dir / "AGENTS.md").symlink_to(self.root / "dangling-agents.md")

        projects.prepare_workspace(self.workspace, projects.load(self.workspace, "alpha"), self.home)
        self.assertEqual(outside.read_text(encoding="utf-8"), "# linked user rules\n")
        self.assertTrue((proj_dir / "AGENTS.md").is_symlink())
        self.assertFalse((self.root / "dangling-agents.md").exists())

    def test_symlinked_user_agents_md_does_not_block_start(self):
        target = self.root / "outside.md"
        target.write_text("do not touch", encoding="utf-8")
        (self.workspace / "AGENTS.md").symlink_to(target)
        repo = self.register("alpha")
        (repo / "AGENTS.md").write_text("owner repo rules", encoding="utf-8")
        proj_dir = self.workspace / "projects" / "alpha"
        (proj_dir / "AGENTS.md").symlink_to(target)
        code, _, err, run = self.run_cos(["--project", "alpha"])
        self.assertEqual(code, 0, err)
        self.assertNotEqual(run.started, [])
        self.assertEqual(target.read_text(encoding="utf-8"), "do not touch")
        self.assertEqual((repo / "AGENTS.md").read_text(encoding="utf-8"), "owner repo rules")

    def test_start_links_product_rules_and_keeps_what_was_there(self):
        self.register("alpha")
        alpha = projects.workspace_dir(self.workspace, "alpha")
        (self.workspace / "AGENTS.global.md").symlink_to(self.root / "gone.md")
        (alpha / "AGENTS.common.md").write_text("# owner's file\n", encoding="utf-8")
        (alpha / "AGENTS.common.md.bak").write_text("# earlier backup\n", encoding="utf-8")
        for backups in (["AGENTS.common.md.bak", "AGENTS.common.md.bak.2"],) * 2:  # the second start changes nothing
            code, _, err, _ = self.run_cos(["--project", "alpha"])
            self.assertEqual(code, 0, err)
            for link in (self.workspace / "AGENTS.global.md", alpha / "AGENTS.project.md", alpha / "AGENTS.common.md"):
                self.assertEqual(Path(os.readlink(link)), self.home / link.name)
            self.assertEqual(sorted(path.name for path in alpha.glob("*.bak*")), backups)
        self.assertEqual((alpha / "AGENTS.common.md.bak").read_text(encoding="utf-8"), "# earlier backup\n")
        self.assertEqual((alpha / "AGENTS.common.md.bak.2").read_text(encoding="utf-8"), "# owner's file\n")
        self.assertEqual(projects.rule_problems(self.workspace, self.home), [])
        self.assert_cos_home_pure()

    def test_print_does_not_relink(self):
        self.register("alpha")
        copy = self.workspace / "AGENTS.global.md"
        copy.write_text("old copy", encoding="utf-8")
        code, _, err, _ = self.run_cos(["--global", "--print"])
        self.assertEqual(code, 0, err)
        self.assertFalse(copy.is_symlink())


    def snapshot(self):
        """Every entry under the temp root: kind, link target, content and mtime."""
        found = {}
        for path in sorted(self.root.rglob("*")):
            if path.is_symlink():
                found[path] = ("link", os.readlink(path))
            elif path.is_file():
                found[path] = ("file", path.read_bytes(), path.stat().st_mtime_ns)
            else:
                found[path] = ("dir",)
        return found

    def test_symlinked_project_workspace_is_never_written(self):
        self.register("alpha")
        outside = self.root / "outside-alpha"
        outside.mkdir()
        (outside / "project.md").write_text(f"# Beta\n- ルート: {self.root / 'src' / 'alpha'}\n", encoding="utf-8")
        (self.workspace / "projects" / "beta").symlink_to(outside)
        self.assertEqual([p.slug for p in projects.registered(self.workspace)], ["alpha", "beta"])
        code, _, err, _ = self.run_cos(["--project", "alpha"])
        self.assertEqual(code, 0, err)
        self.assertEqual(sorted(p.name for p in outside.iterdir()), ["project.md"])
        self.assertTrue(any("beta" in what and "実ディレクトリでない" in what
                            for what, _ in projects.rule_problems(self.workspace, self.home)))
        # Starting the linked project itself refuses before writing anything there.
        (self.home / "memory.toml").write_text(
            f'[[projects]]\nid = "beta"\npaths = ["{self.root / "src" / "alpha"}"]\nscope = "project"\n', encoding="utf-8")
        code, _, err, run = self.run_cos(["--project", "beta"])
        self.assertNotEqual(code, 0)
        self.assertEqual(run.started, [])
        self.assertEqual(sorted(p.name for p in outside.iterdir()), ["project.md"])

    def test_unwritable_workspace_stops_the_start(self):
        if os.geteuid() == 0:
            self.skipTest("root ignores permissions")
        self.register("alpha")
        alpha = projects.workspace_dir(self.workspace, "alpha")
        alpha.chmod(0o500)
        self.addCleanup(alpha.chmod, 0o700)
        code, _, err, run = self.run_cos(["--project", "alpha"])
        self.assertEqual((code, run.started), (1, []))
        self.assertIn("nothing was started", err)
        alpha.chmod(0o000)
        self.assertIn(f"プロジェクトの作業場所 {alpha} を読めない（権限など）",
                      dict(projects.rule_problems(self.workspace, self.home)))

    def test_print_writes_nothing_anywhere(self):
        self.register("beta", "Beta")
        self.register("alpha")
        beta = projects.workspace_dir(self.workspace, "beta")
        (beta / "AGENTS.project.md").write_text("old copy", encoding="utf-8")
        (self.workspace / "AGENTS.global.md").symlink_to(self.root / "gone.md")
        before = self.snapshot()
        for argv in (["--global", "--print"], ["--project", "alpha", "--print"]):
            code, _, err, _ = self.run_cos(argv)
            self.assertEqual(code, 0, err)
            self.assertEqual(self.snapshot(), before)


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

        for agent in ("pi", "codex", "claude", "antigravity"):
            for scope in ("global", "project"):
                with self.subTest(agent=agent, scope=scope), \
                        mock.patch("cos_command.start.managed_memory_config", return_value=start.MemoryEntryStatus()), \
                        mock.patch("cos_command.start.orch_start.verify_project_memory"), \
                        mock.patch("cos_orchestrator.start.memory_startup_fallback", return_value="SNAPSHOT"):
                    args = ["--agent", agent] + (["--global"] if scope == "global" else ["--project", "alpha"])
                    code, _, err, run = self.run_cos(args)
                    self.assertEqual(code, 0, err)
                    command, cwd = run.started[0]
                    workdir = self.workspace if scope == "global" else self.workspace / "projects" / "alpha"
                    self.assertEqual((command[0], cwd), ({"antigravity": "agy"}.get(agent, agent), workdir))
                    prompt = command[-1]
                    product = workdir / f"AGENTS.{scope}.md"
                    self.assertTrue(product.is_symlink())
                    self.assertEqual(product.read_bytes(),
                                     (projects.HOME_TEMPLATE / f"AGENTS.{scope}.md").read_bytes())
                    self.assertTrue((workdir / "AGENTS.md").is_file())
                    # Role, scope and this start's state only: no rule file to read, no fixed rules.
                    self.assertNotIn("AGENTS", prompt)
                    self.assertNotIn("読", prompt)
                    self.assertNotIn("依頼を待つ", prompt)
                    self.assertNotIn("推測して補わない", prompt)
                    self.assertNotIn("memory_view", prompt)
                    self.assertIn(orch_start.ROLE, prompt)
                    self.assertIn(f"作業場所: {workdir}", prompt)
                    self.assertIn("COS Memory 入口: 未確定", prompt)
                    if scope == "project":
                        self.assertTrue(prompt.startswith("このセッションは Alpha App（alpha）用の COS Orchestrator。"))
                        self.assertIn("担当範囲（project ID: alpha）:", prompt)
                        self.assertEqual(prompt.count(str(repo)), 2)  # its root, and its worktree list
                        self.assertIn(f"- 登録: {self.workspace / 'projects' / 'alpha' / 'project.md'}", prompt)
                        self.assertIn(f"- 管理チェックアウト: {ws_repos}", prompt)
                    else:
                        self.assertTrue(prompt.startswith("このセッションは全体用の COS Orchestrator。"))
                        self.assertIn("担当範囲: 全体", prompt)
                        self.assertIn("## Alpha App（alpha）", prompt)
                    self.assertEqual("SNAPSHOT" in prompt, agent == "codex")
                    self.assert_cos_home_pure()
        self.assertEqual((repo / "AGENTS.md").read_text(encoding="utf-8"), "target repo rules")

    def test_memory_unconfirmed_prompts_are_separated_by_cause(self):
        repo = self.register("alpha", "Alpha App")
        proj = projects.load(self.workspace, "alpha")
        env = self.env

        # 1. memory_id is None (unregistered or mismatched memory.toml)
        (self.home / "memory.toml").unlink()
        _, _, prompt_missing = orch_start.target(self.home, self.workspace, proj, env,
                                                 managed_entry=False, agent="pi")
        self.assertIn(str(self.home / "memory.toml"), prompt_missing)
        self.assertNotIn("~/.cos/memory.toml", prompt_missing)

        (self.home / "memory.toml").write_text(
            f'[[projects]]\nid = "alpha"\npaths = ["{repo}"]\nscope = "project"\n',
            encoding="utf-8",
        )

        # 2. Codex trust pending -> does not blame memory.toml, forbids recursive cos start
        _, _, prompt_codex = orch_start.target(self.home, self.workspace, proj, env,
                                               managed_entry=False, trust_pending=True, agent="codex")
        self.assertIn("COS Memory 入口: 未確定。Codex の作業フォルダ信頼・hook/MCP 承認は読み取り専用の確認で", prompt_codex)
        self.assertNotIn("cos start", prompt_codex)
        self.assertNotIn("memory.toml", prompt_codex)

        # 3. Other unmanaged (e.g. pi/claude without installed hooks) -> working folder MCP/hook unconfirmed
        _, _, prompt_other = orch_start.target(self.home, self.workspace, proj, env,
                                               managed_entry=False, agent="pi")
        self.assertIn("作業フォルダの COS Memory MCP/hook 設定を確認できない", prompt_other)
        self.assertNotIn("memory.toml", prompt_other)

        # 4. memory_startup_fallback says what failed, and that nothing was changed
        err_fallback = orch_start.memory_startup_fallback(
            "project", "alpha", env=env, run=mock.Mock(side_effect=OSError("no db")))
        self.assertIn("ローカル記憶を取得できなかった（会話・設定は変更していない）", err_fallback)

    def test_missing_or_invalid_config_exits_2_with_doc_guidance(self):
        (self.home / "config.toml").unlink()
        code, _, err, run = self.run_cos()
        self.assertEqual((code, run.started), (2, []))
        self.assertIn("config.toml", err)
        self.assertIn("docs/orchestrator/cos-orchestrator-setup.md", err)
        self.assertFalse((self.home / "state").exists())

        (self.home / "config.toml").write_text('[start]\nhost = "nowhere"\n', encoding="utf-8")
        code, _, err, run = self.run_cos()
        self.assertEqual((code, run.started), (2, []))
        self.assertIn("unknown table [start]", err)
        self.assertIn("docs/orchestrator/cos-orchestrator-setup.md", err)

    def test_invalid_config_stops_before_anything_is_placed(self):
        self.register("alpha")
        (self.home / "config.toml").write_text('[default]\nagent = "pi"\n[unknown]\nx = 1\n', encoding="utf-8")
        for argv in (["--global"], ["--project", "alpha"], ["--global", "--print"]):
            with self.subTest(argv=argv):
                code, out, err, run = self.run_cos(argv)
                self.assertEqual((code, out, run.started), (2, "", []))
                self.assertIn("unknown table [unknown]", err)
                self.assertFalse((self.workspace / "AGENTS.md").exists())
                self.assertFalse((self.workspace / "projects" / "alpha" / "AGENTS.md").exists())
                self.assertFalse((self.home / "state").exists())

    def test_antigravity_starts_like_other_agents_with_workspace_memory_plugin(self):
        self.register("alpha")
        gemini_home = self.root / ".gemini"
        plugin = Path(".agents/plugins/cos-memory")
        cases = [(["--agent", "antigravity", "--global"], None, self.workspace, "global"),
                 (["--global"], '[default]\nagent = "antigravity"\n', self.workspace, "global"),
                 (["--project", "alpha"], '[default]\nagent = "pi"\n[functions.orchestrator]\nagent = "antigravity"\n',
                  self.workspace / "projects" / "alpha", "project"),
                 (["--project", "alpha", "--model", "m", "--effort", "high"],
                  '[default]\nagent = "pi"\n[functions.default]\nagent = "antigravity"\n',
                  self.workspace / "projects" / "alpha", "project")]
        for argv, text, workdir, scope in cases:
            with self.subTest(argv=argv, config=text), \
                    mock.patch("cos_orchestrator.start.memory_startup_fallback") as fallback:
                if text:
                    (self.home / "config.toml").write_text(text, encoding="utf-8")
                code, _, err, run = self.run_cos(argv)
                self.assertEqual(code, 0, err)
                command, cwd = run.started[-1]
                self.assertEqual(cwd, workdir)
                self.assertEqual(command[0], "agy")
                self.assertEqual(command[-2], "--prompt-interactive")
                if "--model" in argv:
                    self.assertEqual(command[1:5], ["--model", "m", "--effort", "high"])
                self.assertIn("Antigravity の workspace plugin", command[-1])
                fallback.assert_not_called()
                product = workdir / f"AGENTS.{scope}.md"
                self.assertTrue(product.is_symlink())
                self.assertEqual(product.read_bytes(),
                                 (projects.HOME_TEMPLATE / f"AGENTS.{scope}.md").read_bytes())
                mcp = json.loads((workdir / plugin / "mcp_config.json").read_text(encoding="utf-8"))
                self.assertEqual(mcp["mcpServers"]["cos-memory"]["args"][3:],
                                 ["full"] if scope == "global" else ["project", "--project", "alpha"])
                hooks = json.loads((workdir / plugin / "hooks.json").read_text(encoding="utf-8"))["cos-memory-entry"]
                self.assertEqual(set(hooks), {"SessionStart", "PreInvocation"})
                self.assertIn("--agent antigravity", hooks["SessionStart"][0]["command"])
                record = state.last(self.home, scope=scope, project="alpha" if scope == "project" else None)
                self.assertEqual((record["agent"], record["result"]), ("antigravity", state.STARTED))
                self.assertNotIn(command[-1], record["command"])
                self.assertFalse(gemini_home.exists())  # the user's Antigravity settings are never touched

    def test_antigravity_print_places_nothing(self):
        self.register("alpha")
        code, out, err, run = self.run_cos(["--agent", "antigravity", "--project", "alpha", "--print"])
        self.assertEqual((code, run.started), (0, []), err)
        payload = json.loads(out)
        self.assertEqual(payload["argv"][:2], ["agy", "--prompt-interactive"])
        self.assertFalse((self.workspace / "projects" / "alpha" / ".agents").exists())
        self.assertFalse((self.home / "state").exists())

    def test_antigravity_project_refuses_wider_plugin_inherited_from_git_ancestor(self):
        self.register("alpha")
        subprocess.run(["git", "-C", str(self.workspace), "init", "-q"], check=True, env=self.env, capture_output=True)
        code, _, _, _ = self.run_cos(["--agent", "antigravity", "--global"])
        self.assertEqual(code, 0)
        code, _, err, run = self.run_cos(["--agent", "antigravity", "--project", "alpha"])
        self.assertEqual((code, run.started), (1, []))
        self.assertIn("project の範囲を保てない", err)
        self.assertFalse((self.workspace / "projects" / "alpha" / ".agents").exists())

    def test_invalid_or_missing_project_exits_2(self):
        code, _, _, run = self.run_cos(["--project", "nowhere"])
        self.assertEqual((code, run.started), (2, []))
        bad_dir = self.workspace / "projects" / "bad"
        bad_dir.mkdir(parents=True)
        (bad_dir / "project.md").write_text("# Bad\n- ルート: relative/path\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            projects.load(self.workspace, "bad")
        with self.assertRaises(ValueError):
            projects.load(self.workspace, "../escape")
        self.assertEqual(projects.registered(self.workspace), [])


class AgentArgvTest(unittest.TestCase):
    def test_native_argv_for_supported_agents_and_prompt_dash_guard(self):
        self.assertEqual(agents.interactive_argv("codex", "m", "high", "hi"),
                         ["codex", "-m", "m", "-c", 'model_reasoning_effort="high"', "hi"])
        self.assertEqual(agents.interactive_argv("claude", "m", "low", "hi"),
                         ["claude", "--model", "m", "--effort", "low", "hi"])
        self.assertEqual(agents.interactive_argv("pi", "m", "high", "-x"),
                         ["pi", "--model", "m", "--thinking", "high", "--", "-x"])
        with self.assertRaises(agents.UnsupportedAgent):
            agents.interactive_argv("codex", None, None, "-leading-dash")
        self.assertEqual(agents.interactive_argv("antigravity", "m", "high", "-x"),
                         ["agy", "--model", "m", "--effort", "high", "--prompt-interactive", "-x"])
        with self.assertRaisesRegex(agents.UnsupportedAgent, "対応: codex, claude, pi, antigravity"):
            agents.interactive_argv("unknown", None, None, "hi")
        with self.assertRaisesRegex(agents.UnsupportedAgent, r"hermes は cos start 非対応（対応: codex, claude, pi, antigravity）"):
            agents.spec("hermes")


class StateAndLaunchLifecycleTest(Base):
    def test_print_has_no_side_effect_and_no_cos_home_artifacts(self):
        self.register("alpha")
        code, out, err, run = self.run_cos(["--project", "alpha", "--print"])
        self.assertEqual(code, 0, err)
        self.assertEqual(run.started, [])
        self.assertFalse((self.home / "state").exists())
        self.assertFalse((self.workspace / "projects" / "alpha" / "AGENTS.md").exists())
        self.assert_cos_home_pure()
        payload = json.loads(out)
        self.assertEqual(payload["title"], "COS Orchestrator | alpha")
        self.assertEqual(payload["workdir"], str(self.workspace / "projects" / "alpha"))
        self.assertEqual([payload["argv"][i] for i in (0, 1, 3)], ["pi", "--session-id", "--"])
        self.assertEqual(payload["argv"][-1], payload["prompt"])
        self.assertNotIn("host", payload)

    def test_state_roundtrip_and_launch_outcomes(self):
        path = state.begin(self.home, agent="pi", command=["pi"], now=NOW)
        self.assertEqual(state.last(self.home)["result"], state.STARTING)
        self.assertNotIn("host", state.last(self.home))
        state.finish(path, result=state.STARTED)
        line = state.describe(state.last(self.home), NOW + timedelta(hours=2))
        self.assertIn("pi 結果 started", line)
        self.assertIn("2.0 時間前", line)

        # The agent ran in this terminal and exited non-zero: the outcome is unknown, never retried.
        run = FakeRun(returncode=3)
        code, _, err, _ = self.run_cos(["--global"], run=run, clock=lambda: NOW + timedelta(seconds=1))
        self.assertEqual((code, len(run.started)), (1, 1))
        self.assertIn("pi exited 3", err)
        record = state.last(self.home, scope="global")
        self.assertEqual(record["result"], state.UNKNOWN)
        self.assertEqual(record["command"], ["pi", "--session-id", record["conversation_id"], "--"])  # the prompt is not recorded
        # The next start: the terminal line says what to do; the first prompt only says what happened.
        run = FakeRun()
        code, out, err, _ = self.run_cos(["--global"], run=run, clock=lambda: NOW + timedelta(seconds=1))
        self.assertEqual(code, 0, err)
        self.assertIn("（結果不明: 前回のセッションを確認する。自動では再起動しない）", out)
        self.assertIn("結果 unknown（結果不明）", run.started[0][0][-1])
        self.assertNotIn("再起動", run.started[0][0][-1])

        code, _, _, _ = self.run_cos(["--global"], run=FakeRun(error=FileNotFoundError("pi")),
                                     clock=lambda: NOW + timedelta(seconds=2))
        self.assertEqual(code, 2)
        self.assertEqual(state.last(self.home, scope="global")["result"], state.FAILED)

        code, out, err, run = self.run_cos(["--global"], clock=lambda: NOW + timedelta(hours=1))
        self.assertEqual(code, 0)
        self.assertIn("前回起動:", out)
        self.assertIn("started COS Orchestrator | 全体", err)
        self.assertEqual(state.last(self.home, scope="global")["result"], state.STARTED)

    def test_resume_continues_the_scopes_previous_conversation(self):
        self.register("alpha")
        guide = self.root / "guide.md"
        guide.write_text("latest guide\n", encoding="utf-8")
        alpha = ["--project", "alpha"]
        at = iter(NOW + timedelta(minutes=n) for n in range(1, 100)).__next__

        def plan(*argv):
            code, out, err, _ = self.run_cos([*argv, "--print", "--json"])
            self.assertEqual(code, 0, err)
            return json.loads(out)

        first = plan(*alpha, "--resume", "--agent", "claude")  # nothing was started yet
        self.assertEqual(first["resume"], {"from": None, "conversation": False})
        self.assertEqual([w["code"] for w in first["warnings"]], ["conversation_missing"])

        self.run_cos([*alpha, "--agent", "claude"], clock=at)
        conversation = state.last(self.home, scope="project", project="alpha")["conversation_id"]
        missing = plan(*alpha, "--resume")  # claude saved nothing
        self.assertEqual((missing["resume"]["conversation"], missing["warnings"][0]["conversation_id"]),
                         (False, conversation))
        self.assertIn("--session-id", missing["argv"])

        transcript = self.root / ".claude" / "projects" / "-cwd" / f"{conversation}.jsonl"
        transcript.parent.mkdir(parents=True)
        transcript.write_text("{}\n")
        self.run_cos(["--global"], clock=at)  # another scope
        self.run_cos(alpha, run=FakeRun(error=FileNotFoundError("pi")), clock=at)  # never ran: no conversation
        code, _, err, run = self.run_cos([*alpha, "--resume", "--prompt-file", str(guide)], clock=at)
        self.assertEqual(code, 0, err)
        argv = run.started[0][0]
        self.assertEqual(argv[:3], ["claude", "--resume", conversation])
        self.assertTrue(argv[-1].startswith("cos start --resume でこの会話を再開した"))
        self.assertIn("latest guide", argv[-1])
        self.assertNotIn("依頼を待つ", argv[-1])
        self.assertNotIn("前回起動:", argv[-1])
        again = plan(*alpha, "--resume")
        self.assertEqual((again["resume"]["conversation"], again["record"]["conversation_id"], again["warnings"]),
                         (True, conversation, []))
        self.assertFalse(plan(*alpha, "--resume", "--agent", "pi")["resume"]["conversation"])
        self.assertIsNone(plan(*alpha)["resume"])
        with state.ScopeLock(self.home, scope="project", project="alpha", agent="claude"):
            code, _, _, run = self.run_cos([*alpha, "--resume"])
        self.assertEqual((code, run.started), (3, []))

    def test_codex_conversation_is_matched_after_the_session(self):
        self.env["CODEX_HOME"] = str(self.root / "codex-home")
        day = NOW.astimezone()
        logs = self.root / "codex-home" / "sessions" / f"{day:%Y}" / f"{day:%m}" / f"{day:%d}"
        logs.mkdir(parents=True)

        def run(command, cwd=None):
            meta = {"type": "session_meta", "payload": {"id": "c-1", "timestamp": NOW.isoformat(), "cwd": str(cwd)}}
            (logs / "rollout-c-1.jsonl").write_text(json.dumps(meta) + "\n")
            return subprocess.CompletedProcess(command, 0)

        with mock.patch.object(orch_start, "memory_startup_fallback", return_value=""):
            self.run_cos(["--global", "--agent", "codex"], run=run, trust_probe=lambda *a: True)
        record = state.last(self.home, scope="global")
        self.assertEqual((record["conversation_id"], record["conversation_source"]), ("c-1", "matched"))
        code, out, err, _ = self.run_cos(["--global", "--resume", "--print"])
        self.assertEqual(json.loads(out)["argv"][:3], ["codex", "resume", "c-1"], err)

    def test_state_last_is_scoped_per_global_and_project(self):
        self.register("alpha")
        self.register("beta")
        times = {name: NOW + timedelta(minutes=minutes) for name, minutes in
                 (("global", 1), ("alpha", 2), ("beta", 3), ("alpha2", 4), ("global2", 5))}

        code, out, _, run_g1 = self.run_cos(["--global"], clock=lambda: times["global"])
        self.assertEqual(code, 0)
        self.assertNotIn("前回起動:", out)
        self.assertNotIn("前回起動:", run_g1.started[0][0][-1])

        code, out, _, _ = self.run_cos(["--project", "alpha"], clock=lambda: times["alpha"])
        self.assertEqual(code, 0)
        self.assertNotIn("前回起動:", out)
        code, out, _, _ = self.run_cos(["--project", "beta"], clock=lambda: times["beta"])
        self.assertEqual(code, 0)
        self.assertNotIn("前回起動:", out)

        code, out_a2, _, run_a2 = self.run_cos(["--project", "alpha"], clock=lambda: times["alpha2"])
        self.assertEqual(code, 0)
        prompt = run_a2.started[0][0][-1]
        self.assertIn(local_minute(times["alpha"]), out_a2)
        self.assertIn(local_minute(times["alpha"]), prompt)
        self.assertNotIn(local_minute(times["global"]), prompt)
        self.assertNotIn(local_minute(times["beta"]), prompt)

        code, out_g2, _, run_g2 = self.run_cos(["--global"], clock=lambda: times["global2"])
        self.assertEqual(code, 0)
        self.assertIn(local_minute(times["global"]), out_g2)
        self.assertNotIn(local_minute(times["alpha2"]), run_g2.started[0][0][-1])
        self.assertEqual(state.last(self.home, scope="project", project="beta")["started_at"],
                         times["beta"].isoformat())


class ScopeLockTest(Base):
    def test_same_scope_second_start_exits_3_without_side_effects(self):
        self.register("alpha")
        for args, scope, slug in ((["--global"], "global", None), (["--project", "alpha"], "project", "alpha")):
            with self.subTest(scope=scope), state.ScopeLock(self.home, scope=scope, project=slug, agent="codex"):
                code, out, err, run = self.run_cos(args)
                self.assertEqual((code, run.started, out), (3, [], ""))
                self.assertIn("ロックは使用中", err)
                self.assertIn(f"pid={os.getpid()}", err)
                self.assertIn("agent=codex", err)
                self.assertFalse(state.launches_dir(self.home).exists())
                self.assertFalse((self.workspace / "AGENTS.md").exists())
                self.assertFalse((self.workspace / "projects" / "alpha" / "AGENTS.md").exists())
                self.assertFalse((self.workspace / "projects" / "alpha" / ".pi").exists())

    def test_lock_is_held_during_the_run_and_released_after(self):
        seen = []

        def run(command, cwd=None):
            seen.append(state.active_lock(self.home, scope="global"))
            return subprocess.CompletedProcess(command, 0)

        code, _, err, _ = self.run_cos(["--global"], run=run)
        self.assertEqual(code, 0, err)
        self.assertEqual((seen[0]["pid"], seen[0]["agent"]), (os.getpid(), "pi"))
        self.assertIsNone(state.active_lock(self.home, scope="global"))
        self.assertEqual(self.run_cos(["--global"])[0], 0)

    def test_other_scopes_lock_in_parallel_and_print_ignores_the_lock(self):
        self.register("alpha")
        self.register("beta")
        with state.ScopeLock(self.home, scope="global", agent="pi"), \
                state.ScopeLock(self.home, scope="project", project="alpha", agent="pi"), \
                state.ScopeLock(self.home, scope="project", project="beta", agent="pi"):
            with self.assertRaises(state.ScopeLocked):
                with state.ScopeLock(self.home, scope="project", project="alpha", agent="pi"):
                    pass
            code, out, err, run = self.run_cos(["--project", "alpha", "--print"])
            self.assertEqual((code, run.started), (0, []), err)
            json.loads(out)
        with state.ScopeLock(self.home, scope="global", agent="pi"):
            code, _, err, _ = self.run_cos(["--project", "alpha"])
            self.assertEqual(code, 0, err)

    def test_lock_fd_is_not_inherited_and_unsafe_names_are_rejected(self):
        with state.ScopeLock(self.home, scope="global", agent="pi") as lock:
            self.assertFalse(os.get_inheritable(lock.fd))
            self.assertEqual(stat_mode(lock.path), 0o600)
            self.assertEqual(stat_mode(lock.path.parent), 0o700)
            self.assertEqual(json.loads(lock.path.read_text(encoding="utf-8"))["scope"], "global")
        for scope, slug in (("project", "../x"), ("project", None), ("global", "alpha"), ("other", None)):
            with self.subTest(scope=scope, slug=slug), self.assertRaises(ValueError):
                state.ScopeLock(self.home, scope=scope, project=slug, agent="pi")

    def test_lock_held_by_another_process_and_reacquired_after_it_exits(self):
        src = Path(start.__file__).resolve().parents[1]
        holder = subprocess.Popen(
            [sys.executable, "-c",
             "import sys; from pathlib import Path; from cos_command import state\n"
             "with state.ScopeLock(Path(sys.argv[1]), scope='global', agent='claude'):\n"
             "    print('held', flush=True); sys.stdin.read()",
             str(self.home)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env={**self.env, "PYTHONPATH": str(src)})
        self.addCleanup(holder.kill)
        self.assertEqual(holder.stdout.readline().strip(), "held")
        self.assertEqual(state.active_lock(self.home, scope="global")["agent"], "claude")
        code, _, err, run = self.run_cos(["--global"])
        self.assertEqual((code, run.started), (3, []))
        self.assertIn(f"pid={holder.pid}", err)
        holder.kill()  # abnormal end: the OS releases the lock
        holder.wait()
        holder.stdin.close()
        holder.stdout.close()
        self.assertIsNone(state.active_lock(self.home, scope="global"))
        self.assertEqual(self.run_cos(["--global"])[0], 0)

    def test_broken_lock_file_is_handled(self):
        path = state.lock_path(self.home, scope="global")
        path.parent.parent.mkdir(mode=0o700)
        path.parent.mkdir(parents=True)
        path.write_bytes(b"\xff not json")
        self.assertIsNone(state.active_lock(self.home, scope="global"))
        with state.ScopeLock(self.home, scope="global", agent="pi"):
            pass
        path.write_bytes(b"[1, 2]")
        fd = os.open(path, os.O_RDWR)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX)
        self.assertEqual(state.active_lock(self.home, scope="global"), {})
        with self.assertRaises(state.ScopeLocked) as caught:
            with state.ScopeLock(self.home, scope="global", agent="pi"):
                pass
        self.assertEqual(caught.exception.info, {})


class HermesRejectedTest(Base):
    def test_hermes_by_flag_or_config_exits_2_without_side_effects(self):
        for config_text, args in (('[default]\nagent = "pi"\n', ["--agent", "hermes"]),
                                  ('[default]\nagent = "hermes"\n', []),
                                  ('[default]\nagent = "pi"\n[agents.hermes]\n', ["--agent", "hermes"])):
            with self.subTest(config=config_text, args=args):
                (self.home / "config.toml").write_text(config_text, encoding="utf-8")
                code, _, err, run = self.run_cos(["--global", *args])
                self.assertEqual((code, run.started), (2, []))
                self.assertIn("hermes は cos start 非対応（対応: codex, claude, pi, antigravity）", err)
                self.assertFalse((self.home / "state").exists())
                self.assertFalse((self.workspace / "AGENTS.md").exists())


def stat_mode(path: Path) -> int:
    return path.stat().st_mode & 0o777


if __name__ == "__main__":
    unittest.main()
