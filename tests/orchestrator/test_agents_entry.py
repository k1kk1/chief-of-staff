"""setup writes the agent config, delegate follows it, start passes the conversation-tree entry."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from cos_orchestrator import config
from cos_orchestrator.start import entry_prompt
from cos_orchestrator.task_workspace import create_task
from . import fake_orca

ROOT = Path(__file__).resolve().parents[2]
BRIEF = {"Goal": "独立調査", "Context": "合成リポジトリ", "Constraints": "読み取り専用", "Done when": "根拠を返す"}
INDEX = "# Conversation tree\n\n- 会話: main\n- 件数: 12\n- 最新 view: 3 (900 bytes)\n- 未要約: 4\n\n## 直近の発言\n12:1 user こんにちは\n"


class AgentsEntryTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.cos = self.tmp / "cos"
        self.cos.mkdir()
        self.memory = self.tmp / "memory"
        self.orca = fake_orca.install(self.tmp / "bin")
        self.env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "PATH": f"{self.tmp / 'bin'}:{os.environ['PATH']}",
                    "COS_HOME": str(self.cos), "COS_MEMORY_HOME": str(self.memory),
                    "ORCA_LAUNCH_COUNT": str(self.tmp / "count.txt"),
                    "GIT_AUTHOR_NAME": "Synthetic", "GIT_AUTHOR_EMAIL": "synthetic@example.invalid",
                    "GIT_COMMITTER_NAME": "Synthetic", "GIT_COMMITTER_EMAIL": "synthetic@example.invalid"}
        (self.cos / "config.toml").write_text('[default]\nagent = "pi"\n', encoding="utf-8")

    def run_cli(self, *args, stdin=subprocess.DEVNULL):
        return subprocess.run([sys.executable, "-m", "cos_orchestrator", *args], cwd=ROOT, env=self.env,
                              stdin=stdin, text=True, capture_output=True)

    def launches(self):
        return [call["argv"] for call in fake_orca.calls(self.orca) if call["argv"][:2] == ["agent", "launch"]]

    def option(self, argv, name):
        return argv[argv.index(name) + 1] if name in argv else None

    # setup
    def test_setup_writes_config_with_orcas_default_agent_and_no_model(self):
        (self.cos / "config.toml").unlink()
        result = self.run_cli("setup", "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        loaded = config.load(self.cos / "config.toml")
        self.assertEqual(loaded["default"]["agent"], "claude")  # fake Orca marks claude as its default
        self.assertFalse(any(loaded["agents"].values()))  # no model: the agent's own default
        self.assertIn("[agents.codex]", (self.cos / "config.toml").read_text())  # installed agents listed
        self.assertIn(["agent", "installed", "--json"], [call["argv"] for call in fake_orca.calls(self.orca)])

    def test_setup_flags_choose_another_agent_and_never_overwrite(self):
        (self.cos / "config.toml").unlink()
        result = self.run_cli("setup", "--agent", "codex", "--model", "gpt-6-astra", "--effort", "high")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(config.resolve(config.load(self.cos / "config.toml")),
                         {"agent": "codex", "model": "gpt-6-astra", "effort": "high"})
        before = (self.cos / "config.toml").read_text()
        self.assertNotEqual(self.run_cli("setup", "--yes").returncode, 0)
        self.assertEqual((self.cos / "config.toml").read_text(), before)
        self.assertEqual(self.run_cli("setup", "--yes", "--force").returncode, 0)
        self.assertEqual(config.load(self.cos / "config.toml")["default"]["agent"], "claude")

    def test_setup_without_orca_list_needs_an_agent_flag(self):
        (self.cos / "config.toml").unlink()
        self.env["ORCA_INSTALLED_FAIL"] = "1"
        result = self.run_cli("setup", "--yes")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("pass --agent", result.stderr)
        self.assertFalse((self.cos / "config.toml").exists())
        result = self.run_cli("setup", "--yes", "--agent", "pi")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("確認不能", result.stderr)
        self.assertEqual(config.load(self.cos / "config.toml")["default"]["agent"], "pi")

    # delegate
    def make_workspace(self, project="synthetic"):
        source = self.tmp / "source"
        for skill in ("pi-research", "pi-review", "pi-management-dev"):
            skill_path = source / ".pi" / "skills" / skill / "SKILL.md"
            skill_path.parent.mkdir(parents=True, exist_ok=True)
            skill_path.write_text(f"# {skill}\n", encoding="utf-8")
        (self.cos / "local" / "styles").mkdir(parents=True, exist_ok=True)
        (self.cos / "local" / "styles" / "research.md").write_text("---\npi_skill: pi-research\n---\n",
                                                                   encoding="utf-8")
        local_skill = self.cos / "local" / "skills" / "pi-research" / "SKILL.md"
        local_skill.parent.mkdir(parents=True, exist_ok=True)
        local_skill.write_text("# local pi-research\n", encoding="utf-8")
        for args in (("init", "-q"), ("add", "."), ("commit", "-qm", "base")):
            subprocess.run(["git", "-C", str(source), *args], env=self.env, check=True, capture_output=True)
        return create_task(self.tmp / "workspaces", BRIEF, [project], {"main": source}, task_id="task-1")

    def delegate(self, workspace, *extra):
        return self.run_cli("delegate", "--style", "research", "--goal", BRIEF["Goal"], "--context", BRIEF["Context"],
                            "--constraints", BRIEF["Constraints"], "--done-when", BRIEF["Done when"],
                            "--workspace", str(workspace), "--repo-alias", "main", *extra)

    def test_delegate_uses_the_configured_project_agent_and_records_it(self):
        (self.cos / "config.toml").write_text(
            '[default]\nagent = "pi"\n[agents.codex]\nmodel = "gpt-6-astra"\neffort = "high"\n'
            '[projects.synthetic]\nagent = "codex"\n', encoding="utf-8")
        workspace = self.make_workspace()
        result = self.delegate(workspace)
        self.assertEqual(result.returncode, 0, result.stderr)
        [argv] = self.launches()
        self.assertEqual(argv[2:8], ["--agent", "codex", "--model", "gpt-6-astra", "--effort", "high"])
        prompt = self.option(argv, "--prompt")
        self.assertFalse(prompt.startswith("/skill:"))
        self.assertIn(str(self.cos / "local" / "skills" / "pi-research" / "SKILL.md"), prompt)
        receipt = json.loads((workspace / "task" / "launches" / "synthetic-pi.json").read_text())
        self.assertEqual(receipt["agent"], "codex")
        self.assertIn("state: delegated", (workspace / "task" / "overview.md").read_text())
        collected = self.run_cli("collect", "--workspace", str(workspace), "--session", "synthetic-pi")
        self.assertEqual(collected.returncode, 0, collected.stderr)
        self.assertIn("state: awaiting_verification", (workspace / "task" / "overview.md").read_text())

    def test_delegate_accepts_agent_independent_style_without_front_matter(self):
        style = ROOT / "config" / "orchestrator" / "styles" / "research.md"
        local_style = self.cos / "local" / "styles" / "research.md"
        local_style.parent.mkdir(parents=True, exist_ok=True)
        workspace = self.make_workspace()
        local_style.write_text(style.read_text(encoding="utf-8"), encoding="utf-8")
        result = self.delegate(workspace)
        self.assertEqual(result.returncode, 0, result.stderr)
        [argv] = self.launches()
        prompt = self.option(argv, "--prompt")
        self.assertIn(str(local_style), prompt)
        self.assertNotIn("/skill:", prompt)
        self.assertNotIn("作業の手順", prompt)

    def test_delegate_flag_overrides_config_and_no_agent_is_an_error(self):
        workspace = self.make_workspace()
        self.assertEqual(self.delegate(workspace, "--agent", "claude").returncode, 0)
        [argv] = self.launches()
        self.assertEqual(argv[2:5], ["--agent", "claude", "--worktree"])  # no model configured for claude
        self.assertEqual(json.loads((workspace / "task" / "launches" / "synthetic-pi.json").read_text())["agent"],
                         "claude")
        result = self.run_cli("delegate", "--style", "research", "--goal", "g", "--context", "c",
                              "--constraints", "x", "--done-when", "d")
        self.assertEqual(result.returncode, 0, result.stderr)
        argv = self.launches()[-1]
        self.assertEqual(argv[2:5], ["--agent", "pi", "--worktree"])  # no model: the agent's own default
        (self.cos / "config.toml").unlink()
        result = self.run_cli("delegate", "--goal", "g", "--context", "c", "--constraints", "x", "--done-when", "d")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("cos setup", result.stderr)
        self.assertEqual(len(self.launches()), 2)

    def test_invalid_config_does_not_launch(self):
        (self.cos / "config.toml").write_text('[default]\nagent = "../x"\n', encoding="utf-8")
        workspace = self.make_workspace()
        self.assertNotEqual(self.delegate(workspace).returncode, 0)
        self.assertEqual(self.launches(), [])
        self.assertFalse((workspace / "task" / "launch-pending.json").exists())

    # start
    def write_index(self):
        path = self.memory / "conversation" / "index.md"
        path.parent.mkdir(parents=True)
        path.write_text(INDEX, encoding="utf-8")
        os.utime(path, (1_800_000_000, 1_800_000_000))
        return path

    def test_start_passes_index_time_and_state_and_names_the_tab(self):
        self.write_index()
        (self.cos / "config.toml").write_text('[default]\nagent = "codex"\n', encoding="utf-8")
        result = self.run_cli("start")
        self.assertEqual(result.returncode, 0, result.stderr)
        [argv] = self.launches()
        self.assertEqual(argv[2:4], ["--agent", "codex"])
        self.assertEqual(self.option(argv, "--worktree"), f"path:{self.cos.resolve()}")
        prompt = self.option(argv, "--prompt")
        self.assertIn(INDEX.strip(), prompt)
        stamp = datetime.fromtimestamp(1_800_000_000, timezone.utc).astimezone().isoformat(timespec="seconds")
        self.assertIn(f"- 入口の更新時刻: {stamp}", prompt)
        self.assertIn("- 会話木の状態: 会話 main・件数 12・最新 view 3 (900 bytes)・未要約 4", prompt)
        renames = [call["argv"] for call in fake_orca.calls(self.orca) if call["argv"][1:2] == ["rename"]]
        self.assertEqual(renames, [["chat", "rename", "--session", "synthetic-pi",
                                    "--name", "COS Orchestrator | 全体", "--json"]])

    def test_start_terminal_surface_and_agent_flag(self):
        self.write_index()
        self.env["ORCA_LAUNCH_KIND"] = "terminal"
        self.assertEqual(self.run_cli("start", "--agent", "hermes").returncode, 0)
        renames = [call["argv"] for call in fake_orca.calls(self.orca) if call["argv"][1:2] == ["rename"]]
        self.assertEqual(renames, [["terminal", "rename", "--terminal", "term_synthetic",
                                    "--title", "COS Orchestrator | 全体", "--json"]])

    def test_start_without_index_uses_managed_project_entry(self):
        result = self.run_cli("start")
        self.assertEqual(result.returncode, 0, result.stderr)
        [argv] = self.launches()
        self.assertEqual(argv[2:4], ["--agent", "pi"])
        prompt = self.option(argv, "--prompt")
        self.assertIn("Pi project extension", prompt)
        self.assertNotIn("index.md", prompt)
        self.assertTrue((self.cos / ".pi" / "settings.json").is_file())
        self.assertTrue((self.cos / ".pi" / "mcp.json").is_file())

    def test_index_without_state_lines_reports_unknown_state(self):
        path = self.tmp / "index.md"
        path.write_text("# empty\n", encoding="utf-8")
        prompt = entry_prompt(path)
        self.assertIn("- 会話木の状態: 確認不能", prompt)
        self.assertNotIn("- 入口の更新時刻: 確認不能", prompt)

    def test_rename_failure_is_reported_without_a_second_launch(self):
        self.env["ORCA_RENAME_FAIL"] = "1"
        result = self.run_cli("start")
        self.assertEqual(result.returncode, 1)
        self.assertIn("COS Orchestrator | 全体", result.stderr)
        self.assertEqual(len(self.launches()), 1)

    def test_print_shows_the_command_without_launching(self):
        result = self.run_cli("start", "--print")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["title"], "COS Orchestrator | 全体")
        self.assertEqual(self.launches(), [])


if __name__ == "__main__":
    unittest.main()
