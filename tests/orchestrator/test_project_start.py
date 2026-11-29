"""start --project (per-project orchestrator) and plain start (global) with a fake orca: no agent is started."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from cos_orchestrator import projects
from . import fake_orca

ROOT = Path(__file__).resolve().parents[2]
LEDGER = """# 台帳

## 次の一手

- AIDD-9 を統合する

## キュー

- AIDD-10：READY

## IN_PROGRESS

- AIDD-9：実装中

## BLOCKED

- なし

## BACKLOG

- AIDD-11
- AIDD-12

## 完了

- AIDD-1
"""


class ProjectStartTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.cos = self.tmp / "cos"
        (self.cos / "projects").mkdir(parents=True)
        (self.cos / "config.toml").write_text('[default]\nagent = "pi"\n', encoding="utf-8")
        self.memory = self.tmp / "memory"
        self.orca = fake_orca.install(self.tmp / "bin")
        fake_orca.finish_setup(self.cos, self.memory)
        self.env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "PATH": f"{self.tmp / 'bin'}:{os.environ['PATH']}",
                    "COS_HOME": str(self.cos), "COS_MEMORY_HOME": str(self.memory),
                    "CHIEF_OF_STAFF_WORKSPACE_ROOT": str(self.tmp / "ws"),
                    "ORCA_LAUNCH_COUNT": str(self.tmp / "count.txt"),
                    "GIT_AUTHOR_NAME": "Synthetic", "GIT_AUTHOR_EMAIL": "synthetic@example.invalid",
                    "GIT_COMMITTER_NAME": "Synthetic", "GIT_COMMITTER_EMAIL": "synthetic@example.invalid"}
        self.repo = self.register("alpha", "Alpha App")

    def register(self, slug, name, *, ledger=None):
        repo = self.tmp / "src" / slug
        repo.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        if ledger:
            (repo / ".aidd").mkdir()
            (repo / ".aidd" / "README.md").write_text(ledger, encoding="utf-8")
        (self.cos / "projects" / f"{slug}.md").write_text(f"# {name}\n- ルート: {repo}\n- 委任先: 任意\n",
                                                         encoding="utf-8")
        return repo

    def run_cli(self, *args):
        return subprocess.run([sys.executable, "-m", "cos_orchestrator", "start", *args], cwd=ROOT, env=self.env,
                              text=True, capture_output=True)

    def calls(self, *prefix):
        return [call["argv"] for call in fake_orca.calls(self.orca) if call["argv"][:len(prefix)] == list(prefix)]

    def prompt(self):
        [argv] = self.calls("agent", "launch")
        return argv[argv.index("--prompt") + 1], argv

    def renames(self):
        return [argv for argv in self.calls() if argv[1:2] == ["rename"]]

    # start --project
    def test_project_prompt_has_scope_rule_and_unknown_entry_and_tab_is_named(self):
        result = self.run_cli("--project", "alpha")
        self.assertEqual(result.returncode, 0, result.stderr)
        prompt, argv = self.prompt()
        workdir = self.cos / "projects" / "alpha"
        self.assertEqual(argv[argv.index("--worktree") + 1], f"path:{workdir.resolve()}")
        self.assertIn("担当範囲:", prompt)
        self.assertIn(f"- ルート: {self.repo}", prompt)
        self.assertIn(f"  - {self.repo.resolve()}", prompt)  # git worktree list of the root
        self.assertIn("⚠ 担当範囲の外の作業です", prompt)
        self.assertIn(f"- このセッション：alpha（{self.repo}）", prompt)
        self.assertIn("読むだけ（参照・調査）は確認しない", prompt)
        self.assertIn(f"- 会話木の入口: {self.memory / 'conversation' / 'projects' / 'alpha' / 'index.md'}", prompt)
        self.assertIn("- 会話木の状態: 確認不能", prompt)
        self.assertEqual(self.renames(), [["chat", "rename", "--session", "synthetic-pi",
                                           "--name", "COS Orchestrator | alpha", "--json"]])
        rules = (workdir / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn(str(self.cos / "AGENTS.md"), rules)
        self.assertIn(str(self.cos / "projects" / "alpha.md"), rules)
        self.assertEqual((workdir / "CLAUDE.md").read_text(encoding="utf-8"), "@AGENTS.md\n")
        self.assertEqual(os.readlink(workdir / ".hermes.md"), "AGENTS.md")
        self.assertEqual(self.calls("repo", "add"), [["repo", "add", "--path", str(workdir.resolve()),
                                                      "--kind", "folder", "--json"]])

    def test_project_entry_is_read_and_registered_folder_is_not_added_again(self):
        index = self.memory / "conversation" / "projects" / "alpha" / "index.md"
        index.parent.mkdir(parents=True)
        index.write_text("- 会話: alpha-main\n本文\n", encoding="utf-8")
        (self.cos / "projects" / "alpha").mkdir()
        self.env["ORCA_WORKTREES"] = json.dumps([{"path": str((self.cos / "projects" / "alpha").resolve())}])
        self.assertEqual(self.run_cli("--project", "alpha").returncode, 0)
        prompt, _ = self.prompt()
        self.assertIn("- 会話木の状態: 会話 alpha-main", prompt)
        self.assertIn("本文", prompt)
        self.assertEqual(self.calls("repo", "add"), [])

    def test_open_session_with_the_same_title_is_reused_not_relaunched(self):
        self.env["ORCA_AGENTS"] = json.dumps([{"orcaSessionId": "s-open", "title": "COS Orchestrator | alpha",
                                               "state": "waiting", "workspace": "alpha"}])
        result = self.run_cli("--project", "alpha")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("already open (orca_session_id:s-open", result.stderr)
        self.assertEqual((self.calls("agent", "launch"), self.renames()), ([], []))

    def test_unlisted_sessions_stop_unless_new(self):
        self.env["ORCA_LIST_FAIL"] = "1"
        result = self.run_cli("--project", "alpha")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.calls("agent", "launch"), [])
        self.assertEqual(self.run_cli("--project", "alpha", "--new").returncode, 0)
        self.assertEqual(len(self.calls("agent", "launch")), 1)

    def test_unregistered_project_stops_before_any_launch(self):
        result = self.run_cli("--project", "nowhere")
        self.assertEqual(result.returncode, 2)
        self.assertIn("registered: alpha", result.stderr)
        self.assertEqual(self.calls("agent", "launch"), [])

    # start (global)
    def test_global_prompt_lists_projects_with_status_and_unknowns(self):
        beta = self.register("beta", "Beta", ledger=LEDGER)
        self.env["ORCA_AGENTS"] = json.dumps([{"orcaSessionId": "s-b", "title": "COS Orchestrator | beta",
                                               "state": "working"}])
        self.env["ORCA_RUNS"] = json.dumps([{"name": "nightly", "status": "succeeded", "cwd": str(beta)}])
        result = self.run_cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        prompt, argv = self.prompt()
        self.assertEqual(argv[argv.index("--worktree") + 1], f"path:{self.cos.resolve()}")
        self.assertIn("登録済みプロジェクト（2 件", prompt)
        alpha, beta_part = prompt.split("## Alpha App（alpha）")[1].split("## Beta（beta）")
        self.assertIn("- プロジェクト用セッション: 未起動", alpha)
        self.assertIn("- 台帳のキュー: 確認不能", alpha)
        self.assertIn("- 最新の定期実行: 記録なし", alpha)
        self.assertIn("- プロジェクト用セッション: COS Orchestrator | beta 起動中（working）", beta_part)
        self.assertIn("- 最新の定期実行: name=nightly status=succeeded", beta_part)
        for item in ("次の一手: AIDD-9 を統合する", "キュー: AIDD-10：READY", "IN_PROGRESS: AIDD-9：実装中",
                     "BACKLOG: 2 件"):
            self.assertIn(item, beta_part)
        self.assertNotIn("AIDD-1\n", beta_part)
        self.assertEqual(self.renames(), [["chat", "rename", "--session", "synthetic-pi",
                                           "--name", "COS Orchestrator | 全体", "--json"]])

    def test_global_status_unknown_when_orca_runs_fail_and_open_global_is_reused(self):
        self.env["ORCA_RUNS_FAIL"] = "1"
        self.assertEqual(self.run_cli().returncode, 0)
        prompt, _ = self.prompt()
        self.assertIn("- 最新の定期実行: 確認不能", prompt)
        self.env["ORCA_AGENTS"] = json.dumps([{"orcaSessionId": "g", "title": "COS Orchestrator | 全体"}])
        result = self.run_cli()
        self.assertEqual(result.returncode, 0)
        self.assertIn("already open", result.stderr)
        self.assertEqual(len(self.calls("agent", "launch")), 1)

    def test_global_without_registrations_says_none(self):
        (self.cos / "projects" / "alpha.md").unlink()
        self.assertEqual(self.run_cli().returncode, 0)
        self.assertIn("登録済みプロジェクト: なし", self.prompt()[0])


class CosCommandTest(ProjectStartTest):
    """The same launches through the unified `bin/cos` entry (cos start / cos start --project)."""

    def run_cli(self, *args):
        # run in ~/.cos, which opens 全体 when no --project is given (COS-008)
        return subprocess.run([sys.executable, str(ROOT / "bin" / "cos"), "start", *args], cwd=self.cos,
                              env={k: v for k, v in self.env.items() if k != "PYTHONPATH"},
                              text=True, capture_output=True)


class ProjectsUnitTest(unittest.TestCase):
    def test_registration_needs_an_absolute_root_and_a_safe_slug(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / "projects").mkdir()
            (home / "projects" / "bad.md").write_text("# Bad\n- ルート: relative\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                projects.load(home, "bad")
            with self.assertRaises(ValueError):
                projects.load(home, "../escape")
            self.assertEqual(projects.registered(home), [])


if __name__ == "__main__":
    unittest.main()
