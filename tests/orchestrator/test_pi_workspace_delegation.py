"""A synthetic clean repository exercises workspace-to-Pi launch routing."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from cos_orchestrator.task_workspace import attach_worktree, collect_pi_return, create_task, record_return, verify_return
from . import fake_orca


ROOT = Path(__file__).resolve().parents[2]
LAUNCHER = ["-m", "cos_orchestrator.pi_delegate"]
BRIEF = {"Goal": "独立調査", "Context": "合成リポジトリ", "Constraints": "読み取り専用", "Done when": "根拠を返す"}


class PiWorkspaceDelegationTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.source = self.tmp / "source"
        self.source.mkdir()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.capture = self.tmp / "launch.json"
        self.counter = self.tmp / "launch-count.txt"
        self.orca = fake_orca.install(self.bin)
        self.env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "PATH": f"{self.bin}:{os.environ['PATH']}",
                    "ORCA_CAPTURE": str(self.capture), "ORCA_LAUNCH_COUNT": str(self.counter),
                    "COS_HOME": str(self.tmp / "cos"),
                    "GIT_AUTHOR_NAME": "Synthetic",
                    "GIT_AUTHOR_EMAIL": "synthetic@example.invalid",
                    "GIT_COMMITTER_NAME": "Synthetic", "GIT_COMMITTER_EMAIL": "synthetic@example.invalid"}
        # the delegated repository has no .hermes/.pi; the style and task-brief are per-host rules
        self.local = self.tmp / "cos" / "local"
        (self.local / "styles").mkdir(parents=True)
        (self.local / "styles" / "research.md").write_text(
            "---\npi_skill: pi-research\n---\n# Research\n", encoding="utf-8")
        for skill in ("pi-research", "task-brief"):
            path = self.local / "skills" / skill
            path.mkdir(parents=True)
            (path / "SKILL.md").write_text(f"# {skill}\n", encoding="utf-8")
        (self.source / "AGENTS.md").write_text("# Synthetic project rules\n", encoding="utf-8")
        self.git("init", "-q")
        self.git("add", ".")
        self.git("commit", "-qm", "synthetic baseline")
        self.workspace = create_task(self.tmp / "workspaces", BRIEF, ["synthetic"],
                                     {"main": self.source}, task_id="research-1")

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.source), *args], env=self.env,
                              check=True, capture_output=True, text=True).stdout.strip()

    def launch(self, *additional):
        args = [sys.executable, *LAUNCHER, "--style", "research",
                "--goal", BRIEF["Goal"], "--context", BRIEF["Context"],
                "--constraints", BRIEF["Constraints"], "--done-when", BRIEF["Done when"],
                "--workspace", str(self.workspace), "--repo-alias", "main", *additional]
        return subprocess.run(args, cwd=ROOT, env=self.env, text=True, capture_output=True)

    def test_launch_uses_isolated_worktree_and_original_task_identity(self):
        result = self.launch()
        self.assertEqual(result.returncode, 0, result.stderr)
        create, launch = fake_orca.calls(self.orca)
        self.assertEqual(create["argv"][:2], ["worktree", "create"])
        self.assertEqual(create["argv"][create["argv"].index("--branch") + 1], "cos/research-1/main")
        repo = Path(json.loads((self.workspace / "task" / "worktrees" / "main.json").read_text())["path"])
        self.assertEqual(repo, self.tmp.resolve() / "orca-worktrees" / "cos-research-1-main")
        self.assertEqual(launch["argv"][:2], ["agent", "launch"])
        self.assertEqual(Path(launch["cwd"]), repo)
        self.assertEqual(launch["argv"][launch["argv"].index("--worktree") + 1], f"path:{repo}")
        self.assertFalse((self.workspace / "repo" / "main").exists())
        record = json.loads(self.capture.read_text())
        prompt = record["argv"][record["argv"].index("--prompt") + 1]
        self.assertFalse(prompt.startswith("/skill:"))  # the worktree has no .pi/skills
        self.assertIn(str(self.local / "styles" / "research.md"), prompt)
        self.assertIn(str(self.local / "skills" / "pi-research" / "SKILL.md"), prompt)
        self.assertIn(str(self.local / "skills" / "task-brief" / "SKILL.md"), prompt)
        self.assertIn("research-1", prompt)
        self.assertIn('"Done when": "根拠を返す"', prompt)
        self.assertIn("(clean)", prompt)
        self.assertNotIn("登録元に未コミットの変更", prompt)
        self.assertEqual(self.git("status", "--porcelain"), "")
        receipt = self.workspace / "task" / "launches" / "synthetic-pi.json"
        self.assertEqual(json.loads(receipt.read_text())["session_id"], "synthetic-pi")
        self.assertIn("state: delegated", (self.workspace / "task" / "overview.md").read_text())

    def test_generic_launch_without_style_or_local_rules_carries_brief_and_git_state(self):
        shutil.rmtree(self.local)
        args = [sys.executable, *LAUNCHER, "--goal", BRIEF["Goal"], "--context", BRIEF["Context"],
                "--constraints", BRIEF["Constraints"], "--done-when", BRIEF["Done when"],
                "--workspace", str(self.workspace), "--repo-alias", "main"]
        result = subprocess.run(args, cwd=ROOT, env=self.env, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        record = json.loads(self.capture.read_text())
        prompt = record["argv"][record["argv"].index("--prompt") + 1]
        self.assertTrue(prompt.startswith("タスクID: research-1\n以下の4要素を着手前に照合し"), prompt)
        for field, value in BRIEF.items():
            self.assertIn(f'"{field}": "{value}"', prompt)
        self.assertIn("(clean)", prompt)
        self.assertNotIn("スタイル：", prompt)
        self.assertNotIn("task-brief", prompt)

    def test_dirty_source_is_delegated_with_its_changes_listed(self):
        (self.source / "AGENTS.md").write_text("# owner edit\n", encoding="utf-8")
        (self.source / "owner-note.txt").write_text("owner work\n", encoding="utf-8")
        result = self.launch()
        self.assertEqual(result.returncode, 0, result.stderr)
        record = json.loads((self.workspace / "task" / "source-changes" / "main.json").read_text())
        self.assertEqual(record["changes"], [" M AGENTS.md", "?? owner-note.txt"])
        launch = json.loads(self.capture.read_text())
        prompt = launch["argv"][launch["argv"].index("--prompt") + 1]
        self.assertIn("登録元に未コミットの変更があり、この worktree には含まれない", prompt)
        self.assertIn(" M AGENTS.md\n?? owner-note.txt", prompt)
        self.assertIn("(clean)", prompt)  # the task worktree itself starts at HEAD
        self.assertEqual((self.source / "AGENTS.md").read_text(), "# owner edit\n")

    def test_changed_done_when_does_not_launch_a_pi_session(self):
        result = self.launch("--done-when", "別の成果物")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.capture.exists())
        self.assertFalse((self.workspace / "task" / "worktrees" / "main.json").exists())

    def test_changed_constraints_without_recorded_amendment_does_not_launch(self):
        result = self.launch("--constraints", "制限なし")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.capture.exists())
        self.assertFalse((self.workspace / "task" / "worktrees" / "main.json").exists())

    def test_same_task_does_not_duplicate_an_unreturned_pi_session(self):
        self.assertEqual(self.launch().returncode, 0)
        self.assertNotEqual(self.launch().returncode, 0)
        self.assertEqual(self.counter.read_text(), "1")

    def test_unknown_launch_result_blocks_retry_until_reconciliation(self):
        self.env["ORCA_BAD_REPLY"] = "1"
        self.assertNotEqual(self.launch().returncode, 0)
        self.assertNotEqual(self.launch().returncode, 0)
        self.assertEqual(self.counter.read_text(), "1")
        self.assertTrue((self.workspace / "task" / "launch-pending.json").exists())

    def test_nonzero_without_explicit_refusal_preserves_output_and_blocks_retry(self):
        script = self.orca.read_text(encoding="utf-8")
        marker = '    if os.environ.get("ORCA_BAD_REPLY") == "1":\n'
        self.assertIn(marker, script)
        script = script.replace(marker, '''    if os.environ.get("ORCA_LAUNCH_NONZERO") == "1":
        print("synthetic stdout")
        print("synthetic stderr", file=sys.stderr)
        sys.exit(7)
''' + marker)
        self.orca.write_text(script, encoding="utf-8")
        self.env["ORCA_LAUNCH_NONZERO"] = "1"

        first = self.launch()
        self.assertEqual(first.returncode, 7)
        self.assertIn("synthetic stdout", first.stdout)
        self.assertIn("synthetic stderr", first.stderr)
        self.assertIn("result is unknown", first.stderr)
        self.assertIn("before retrying", first.stderr)
        self.assertTrue((self.workspace / "task" / "launch-pending.json").exists())

        second = self.launch()
        self.assertNotEqual(second.returncode, 0)
        self.assertEqual(self.counter.read_text(), "1")
        self.assertTrue((self.workspace / "task" / "launch-pending.json").exists())

    def test_orca_refusal_releases_the_reservation(self):
        self.env["ORCA_LAUNCH_REFUSE"] = "1"
        result = self.launch()
        self.assertEqual(result.returncode, 1)
        self.assertIn("reservation was released", result.stderr)
        self.assertFalse((self.workspace / "task" / "launch-pending.json").exists())
        self.assertEqual(list((self.workspace / "task" / "launches").iterdir()), [])
        del self.env["ORCA_LAUNCH_REFUSE"]
        self.assertEqual(self.launch().returncode, 0)
        self.assertEqual(self.counter.read_text(), "2")

    def test_orca_worktree_refusal_does_not_reserve_or_launch(self):
        self.env["ORCA_CREATE_REFUSE"] = "1"
        result = self.launch()
        self.assertEqual(result.returncode, 2)
        self.assertIn("repo_not_found", result.stderr)
        self.assertFalse(self.counter.exists())
        self.assertFalse((self.workspace / "task" / "launch-pending.json").exists())

    def test_legacy_git_worktree_outside_orca_is_refused(self):
        self.git("worktree", "add", "-q", "-b", "cos/research-1/main",
                 str(self.workspace / "repo" / "main"), "HEAD")
        result = self.launch()
        self.assertEqual(result.returncode, 2)
        self.assertIn("not Orca-managed", result.stderr)
        self.assertEqual(fake_orca.calls(self.orca), [])

    def test_missing_orca_releases_the_reservation(self):
        with mock.patch.dict(os.environ, self.env):
            attach_worktree(self.workspace, "main", orca=str(self.orca))
        (self.bin / "git").symlink_to(shutil.which("git"))
        orca = (self.bin / "orca").rename(self.bin / "orca.off")
        path, self.env["PATH"] = self.env["PATH"], str(self.bin)
        result = self.launch()
        self.assertEqual(result.returncode, 2)
        self.assertIn("could not start orca", result.stderr)
        self.assertFalse((self.workspace / "task" / "launch-pending.json").exists())
        orca.rename(self.bin / "orca")
        self.env["PATH"] = path
        self.assertEqual(self.launch().returncode, 0)

    def test_parallel_launches_cannot_start_two_pi_sessions(self):
        with mock.patch.dict(os.environ, self.env):
            attach_worktree(self.workspace, "main", orca=str(self.orca))
        self.env["ORCA_SLEEP"] = "1"
        args = [sys.executable, *LAUNCHER, "--style", "research",
                "--goal", BRIEF["Goal"], "--context", BRIEF["Context"],
                "--constraints", BRIEF["Constraints"], "--done-when", BRIEF["Done when"],
                "--workspace", str(self.workspace), "--repo-alias", "main"]
        first = subprocess.Popen(args, cwd=ROOT, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        second = subprocess.Popen(args, cwd=ROOT, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        first.communicate(timeout=15)
        second.communicate(timeout=15)
        self.assertEqual(sorted((first.returncode, second.returncode)), [0, 2])
        self.assertEqual(self.counter.read_text(), "1")

    def test_pi_return_stays_private_until_hermes_verifies_done_when(self):
        self.assertEqual(self.launch().returncode, 0)
        receipt = record_return(self.workspace, "synthetic-pi", "Pi says done", verified=False)
        overview = (self.workspace / "task" / "overview.md").read_text()
        self.assertIn("state: awaiting_verification", overview)
        self.assertIn("last_verified_at: 未確認", overview)
        self.assertNotIn("Pi says done", overview)
        self.assertEqual(json.loads(receipt.read_text())["report"], "Pi says done")
        self.assertEqual(receipt.stat().st_mode & 0o777, 0o600)

    def test_hermes_verification_records_evidence_before_completion(self):
        self.assertEqual(self.launch().returncode, 0)
        record_return(self.workspace, "synthetic-pi", "Pi says done", verified=False)
        with self.assertRaises(ValueError):
            verify_return(self.workspace, "synthetic-pi", done_when_met=True, evidence=[])
        verification = verify_return(self.workspace, "synthetic-pi", done_when_met=True,
                                     evidence=["合成テスト成功"])
        self.assertTrue(json.loads(verification.read_text())["done_when_met"])
        overview = (self.workspace / "task" / "overview.md").read_text()
        self.assertIn("state: completed", overview)
        self.assertNotIn("last_verified_at: 未確認", overview)
        self.assertNotIn("Pi says done", overview)

    def test_manager_collects_only_the_completed_pi_session_return(self):
        self.assertEqual(self.launch().returncode, 0)
        with mock.patch.dict(os.environ, self.env):
            receipt = collect_pi_return(self.workspace, "synthetic-pi", orca=str(self.bin / "orca"))
        self.assertEqual(json.loads(receipt.read_text())["report"], "Pi verified output")
        self.assertIn("state: awaiting_verification", (self.workspace / "task" / "overview.md").read_text())
        verified = verify_return(self.workspace, "synthetic-pi", done_when_met=True,
                                 evidence=["合成セッションの返却とDone whenを照合"])
        self.assertEqual(json.loads(verified.read_text())["session_id"], "synthetic-pi")
        self.assertIn("state: completed", (self.workspace / "task" / "overview.md").read_text())


if __name__ == "__main__":
    unittest.main()
