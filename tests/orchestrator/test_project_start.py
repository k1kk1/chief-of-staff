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
from . import fake_codex, fake_orca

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
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.cos = self.tmp / "cos"
        (self.cos / "projects").mkdir(parents=True)
        (self.cos / "config.toml").write_text('[default]\nagent = "pi"\n', encoding="utf-8")
        self.memory = self.tmp / "memory"
        self.orca = fake_orca.install(self.tmp / "bin")
        fake_codex.install(self.tmp / "bin")
        fake_orca.finish_setup(self.cos, self.memory)
        self.env = {**os.environ, "HOME": str(self.home), "PYTHONPATH": str(ROOT / "src"),
                    "PATH": f"{self.tmp / 'bin'}:{os.environ['PATH']}", "COS_HOME": str(self.cos), "COS_MEMORY_HOME": str(self.memory),
                    "CHIEF_OF_STAFF_WORKSPACE_ROOT": str(self.tmp / "ws"),
                    "ORCA_LAUNCH_COUNT": str(self.tmp / "count.txt"),
                    "COS_FAKE_CODEX_CALLS": str(self.tmp / "codex-calls.txt"),
                    "GIT_AUTHOR_NAME": "Synthetic", "GIT_AUTHOR_EMAIL": "synthetic@example.invalid",
                    "GIT_COMMITTER_NAME": "Synthetic", "GIT_COMMITTER_EMAIL": "synthetic@example.invalid"}
        self.repo = self.register("alpha", "Alpha App")
        (self.memory / "config.toml").write_text(
            f'[[projects]]\nid = "alpha"\npaths = ["{self.repo}"]\nscope = "project"\n', encoding="utf-8")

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

    def test_relative_cos_home_uses_absolute_rule_paths_in_both_prompts(self):
        self.env["COS_HOME"] = os.path.relpath(self.cos, ROOT)
        for args in (("--print",), ("--project", "alpha", "--print")):
            with self.subTest(args=args):
                result = subprocess.run([sys.executable, "-m", "cos_orchestrator", "start", *args],
                                        cwd=ROOT, env=self.env, text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(str(self.cos / "AGENTS.cos.md"), result.stdout)
                scope_file = "AGENTS.project.md" if "--project" in args else "AGENTS.global.md"
                self.assertIn(str(self.cos / scope_file), result.stdout)

    # start --project
    def test_project_prompt_has_scope_rule_and_unknown_entry_and_tab_is_named(self):
        result = self.run_cli("--project", "alpha")
        self.assertEqual(result.returncode, 0, result.stderr)
        prompt, argv = self.prompt()
        for unsupported in ("-e", "--settings", "--mcp-config"):
            self.assertNotIn(unsupported, argv)
        self.assertFalse((self.tmp / ".pi" / "agent" / "settings.json").exists())
        self.assertFalse((self.tmp / ".claude" / "settings.json").exists())
        workdir = self.cos / "projects" / "alpha"
        self.assertEqual(argv[argv.index("--worktree") + 1], f"path:{workdir.resolve()}")
        self.assertIn("担当範囲:", prompt)
        self.assertIn(f"- ルート: {self.repo}", prompt)
        self.assertIn(f"  - {self.repo.resolve()}", prompt)  # git worktree list of the root
        self.assertIn(str(self.cos / "AGENTS.cos.md"), prompt)
        self.assertIn(str(self.cos / "AGENTS.project.md"), prompt)
        self.assertIn(str(self.repo / "AGENTS.cos.md"), prompt)
        extension_paths = [self.cos / "RECOMMENDED.md", self.cos / "AGENTS.local.md",
                           self.cos / "AGENTS.cos.md", self.repo / "AGENTS.cos.md"]
        self.assertEqual(sorted(map(str, extension_paths), key=prompt.index), list(map(str, extension_paths)))
        self.assertFalse((self.repo / "AGENTS.cos.md").exists())
        self.assertNotIn("⚠ 担当範囲の外の作業です", prompt)
        self.assertIn("Pi project extension", prompt)
        self.assertIn("project `alpha` と自セッションの会話", prompt)
        self.assertIn("初回はこのCOS作業folderを信頼", prompt)
        self.assertNotIn("index.md", prompt)
        workdir = self.cos / "projects" / "alpha"
        pi_settings = json.loads((workdir / ".pi" / "settings.json").read_text())
        self.assertTrue(any(item.endswith("/cos-memory.ts") for item in pi_settings["extensions"]))
        pi_mcp = json.loads((workdir / ".pi" / "mcp.json").read_text())
        self.assertEqual(pi_mcp["mcpServers"]["cos-memory"]["args"],
                         ["-m", "cos_memory.chat.scope_mcp", "--scope", "project", "--project", "alpha"])
        self.assertFalse((workdir / ".mcp.json").exists())
        self.assertEqual(self.renames(), [["chat", "rename", "--session", "synthetic-pi",
                                           "--name", "COS Orchestrator | alpha", "--json"]])
        rules = (workdir / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn(str(self.cos / "AGENTS.md"), rules)
        self.assertIn(str(self.cos / "AGENTS.cos.md"), rules)
        self.assertIn(str(self.cos / "AGENTS.project.md"), rules)
        self.assertIn(str(self.repo / "AGENTS.cos.md"), rules)
        self.assertEqual(sorted(map(str, extension_paths), key=rules.index), list(map(str, extension_paths)))
        self.assertIn(str(self.cos / "projects" / "alpha.md"), rules)
        self.assertEqual((workdir / "CLAUDE.md").read_text(encoding="utf-8"), "@AGENTS.md\n")
        self.assertEqual(os.readlink(workdir / ".hermes.md"), "AGENTS.md")
        self.assertEqual(self.calls("repo", "add"), [["repo", "add", "--path", str(workdir.resolve()),
                                                      "--kind", "folder", "--json"]])

    def test_codex_untrusted_project_keeps_legacy_index_and_shows_approval_guidance(self):
        (self.cos / "config.toml").write_text('[default]\nagent = "codex"\n', encoding="utf-8")
        index = self.memory / "conversation" / "projects" / "alpha" / "index.md"
        index.parent.mkdir(parents=True)
        index.write_text("- 会話: alpha-main\n本文\n", encoding="utf-8")
        (self.cos / "projects" / "alpha").mkdir()
        self.env["ORCA_WORKTREES"] = json.dumps([{"path": str((self.cos / "projects" / "alpha").resolve())}])
        result = self.run_cli("--project", "alpha")
        self.assertEqual(result.returncode, 0, result.stderr)
        prompt, _ = self.prompt()
        self.assertIn("ファイル入口・MCPの利用可否は確認不能", prompt)
        self.assertNotIn("本文", prompt)
        self.assertIn("project file entry is unconfirmed", result.stderr)
        self.assertIn("/hooks", result.stderr)
        workdir = self.cos / "projects" / "alpha"
        codex_hooks = json.loads((workdir / ".codex" / "hooks.json").read_text())
        self.assertEqual(set(codex_hooks["hooks"]), {"SessionStart", "UserPromptSubmit"})
        self.assertTrue((workdir / ".codex" / "config.toml").is_file())
        self.assertFalse((self.cos / ".codex").exists())
        self.assertFalse((self.home / ".codex").exists())
        self.assertEqual(self.calls("repo", "add"), [])
        self.assertTrue((self.tmp / "codex-calls.txt").is_file())

    def test_codex_switches_to_managed_entry_only_after_all_hooks_are_trusted(self):
        (self.cos / "config.toml").write_text('[default]\nagent = "codex"\n', encoding="utf-8")
        self.env["COS_FAKE_CODEX_PROJECT_TRUST"] = "true"
        self.env["COS_FAKE_CODEX_HOOK_TRUST"] = "trusted"
        self.assertEqual(self.run_cli("--project", "alpha").returncode, 0)
        prompt, _ = self.prompt()
        self.assertIn("Codex project hooks", prompt)
        self.assertNotIn("index.md", prompt)

    def test_codex_managed_hooks_are_accepted_but_probe_errors_fail_closed(self):
        (self.cos / "config.toml").write_text('[default]\nagent = "codex"\n', encoding="utf-8")
        self.env["COS_FAKE_CODEX_PROJECT_TRUST"] = "true"
        self.env["COS_FAKE_CODEX_HOOK_TRUST"] = "managed"
        self.assertEqual(self.run_cli("--project", "alpha").returncode, 0)
        self.assertIn("Codex project hooks", self.prompt()[0])

        self.env["ORCA_LAUNCH_COUNT"] = str(self.tmp / "second-count.txt")
        self.env["COS_FAKE_CODEX_DISABLED"] = "true"
        result = self.run_cli("--project", "alpha", "--new")
        self.assertEqual(result.returncode, 0, result.stderr)
        prompt = self.calls("agent", "launch")[-1]
        self.assertIn("ファイル入口・MCPの利用可否は確認不能", prompt[prompt.index("--prompt") + 1])

        self.env["COS_FAKE_CODEX_DISABLED"] = "false"
        self.env["COS_FAKE_CODEX_ERRORS"] = "true"
        result = self.run_cli("--project", "alpha", "--new")
        self.assertEqual(result.returncode, 0, result.stderr)
        launches = self.calls("agent", "launch")
        argv = launches[-1]
        self.assertIn("ファイル入口・MCPの利用可否は確認不能", argv[argv.index("--prompt") + 1])
        self.assertIn("/hooks", result.stderr)

    def test_codex_modified_hook_hash_keeps_legacy_entry(self):
        (self.cos / "config.toml").write_text('[default]\nagent = "codex"\n', encoding="utf-8")
        self.env["COS_FAKE_CODEX_PROJECT_TRUST"] = "true"
        self.env["COS_FAKE_CODEX_HOOK_TRUST"] = "modified"
        result = self.run_cli("--project", "alpha")
        self.assertEqual(result.returncode, 0, result.stderr)
        prompt, _ = self.prompt()
        self.assertIn("ファイル入口・MCPの利用可否は確認不能", prompt)
        self.assertIn("/hooks", result.stderr)

    def test_codex_mcp_collision_keeps_legacy_entry_without_partial_hook_install(self):
        (self.cos / "config.toml").write_text('[default]\nagent = "codex"\n', encoding="utf-8")
        workdir = self.cos / "projects" / "alpha"
        (workdir / ".codex").mkdir(parents=True)
        config_path = workdir / ".codex" / "config.toml"
        original = '[mcp_servers."cos-memory"]\ncommand = "user-owned"\nargs = []\n'
        config_path.write_text(original, encoding="utf-8")
        index = self.memory / "conversation" / "projects" / "alpha" / "index.md"
        index.parent.mkdir(parents=True)
        index.write_text("- 会話: fallback\n", encoding="utf-8")
        result = self.run_cli("--project", "alpha")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("scope が一致しない", result.stderr)
        self.assertEqual(config_path.read_text(encoding="utf-8"), original)
        self.assertFalse((workdir / ".codex" / "hooks.json").exists())
        self.assertEqual(self.calls("agent", "launch"), [])

    def test_codex_print_does_not_run_trust_probe_or_install_settings(self):
        (self.cos / "config.toml").write_text('[default]\nagent = "codex"\n', encoding="utf-8")
        result = self.run_cli("--project", "alpha", "--print")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.cos / "projects" / "alpha" / ".codex").exists())
        self.assertFalse((self.tmp / "codex-calls.txt").exists())
        prompt = json.loads(result.stdout)["argv"]
        prompt = prompt[prompt.index("--prompt") + 1]
        self.assertIn("ファイル入口・MCPの利用可否は確認不能", prompt)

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
        self.assertIn(str(self.cos / "AGENTS.cos.md"), prompt)
        self.assertIn(str(self.cos / "AGENTS.global.md"), prompt)
        self.assertLess(prompt.index(str(self.cos / "RECOMMENDED.md")), prompt.index(str(self.cos / "AGENTS.local.md")))
        self.assertLess(prompt.index(str(self.cos / "AGENTS.local.md")), prompt.index(str(self.cos / "AGENTS.cos.md")))
        self.assertIn("Pi project extension", prompt)
        self.assertNotIn("index.md", prompt)
        self.assertEqual(json.loads((self.cos / ".pi" / "mcp.json").read_text())
                         ["mcpServers"]["cos-memory"]["args"],
                         ["-m", "cos_memory.chat.scope_mcp", "--scope", "full"])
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

    def test_memory_project_id_is_resolved_from_the_registered_root(self):
        (self.memory / "config.toml").write_text(
            f'[[projects]]\nid = "memory-alpha"\npaths = [{json.dumps(str(self.repo))}]\nscope = "project"\n',
            encoding="utf-8")
        result = self.run_cli("--project", "alpha")
        self.assertEqual(result.returncode, 0, result.stderr)
        config = json.loads((self.cos / "projects" / "alpha" / ".pi" / "mcp.json").read_text())
        args = config["mcpServers"]["cos-memory"]["args"]
        self.assertEqual(args[args.index("--project") + 1], "memory-alpha")

    def test_print_is_side_effect_free_before_project_settings_install(self):
        workdir = self.cos / "projects" / "alpha"
        result = self.run_cli("--project", "alpha", "--print")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(workdir.exists())
        self.assertEqual(self.calls("agent", "launch"), [])
        printed = json.loads(result.stdout)["argv"]
        prompt = printed[printed.index("--prompt") + 1]
        self.assertNotIn("Pi project extension", prompt)

    def test_claude_project_settings_merge_and_legacy_index_waits_for_complete_install(self):
        (self.cos / "config.toml").write_text('[default]\nagent = "claude"\n', encoding="utf-8")
        result = self.run_cli("--project", "alpha")
        self.assertEqual(result.returncode, 0, result.stderr)
        prompt, _ = self.prompt()
        self.assertIn("Claude project hook", prompt)
        self.assertNotIn("index.md", prompt)
        workdir = self.cos / "projects" / "alpha"
        settings = json.loads((workdir / ".claude" / "settings.local.json").read_text())
        self.assertEqual(set(settings["hooks"]), {"SessionStart", "UserPromptSubmit", "PreCompact"})
        command = settings["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"]
        self.assertIn("--memory-scope project --memory-project alpha", command)
        mcp = json.loads((workdir / ".mcp.json").read_text())
        self.assertEqual(mcp["mcpServers"]["cos-memory"]["args"],
                         ["-m", "cos_memory.chat.scope_mcp", "--scope", "project", "--project", "alpha"])
        self.assertFalse((self.cos / ".claude" / "settings.json").exists())
        self.assertFalse((self.tmp / ".claude" / "settings.json").exists())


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
