"""Synthetic task workspaces stay isolated and resume only by explicit identity."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from cos_orchestrator import task_workspace
from cos_orchestrator.task_workspace import (attach_worktree, create_task, default_root, record_launch,
                                    record_return, reserve_launch, resume_task, verify_return)
from . import fake_orca


BRIEF = {
    "Goal": "ルール変更の確認",
    "Context": "Chief of Staff のルール",
    "Constraints": "既存差分を保全",
    "Done when": "変更と確認結果を返す",
}


class TaskWorkspaceTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "workspaces"
        self.repo = Path(temp.name) / "project"
        self.repo.mkdir()
        self.orca = fake_orca.install(Path(temp.name) / "bin")

    def create(self, **kwargs):
        return create_task(self.root, BRIEF, ["chief-of-staff"], {"main": self.repo}, **kwargs)

    def git(self, path, *args):
        env = {**os.environ, "GIT_AUTHOR_NAME": "Synthetic", "GIT_AUTHOR_EMAIL": "synthetic@example.invalid",
               "GIT_COMMITTER_NAME": "Synthetic", "GIT_COMMITTER_EMAIL": "synthetic@example.invalid"}
        return subprocess.run(["git", "-C", str(path), *args], check=True,
                              capture_output=True, text=True, env=env).stdout.strip()

    def init_repo(self):
        self.git(self.repo, "init", "-q")
        (self.repo / "README.md").write_text("original\n")
        self.git(self.repo, "add", "README.md")
        self.git(self.repo, "commit", "-qm", "synthetic baseline")

    def test_creates_private_workspace_with_immutable_initial_brief(self):
        first = self.create(task_id="rules-1")
        index = json.loads((first / "task" / "index.yaml").read_text(encoding="utf-8"))
        self.assertEqual(first, (self.root / "rules-1").resolve())
        self.assertEqual(index["brief"], BRIEF)
        self.assertEqual(index["project_ids"], ["chief-of-staff"])
        self.assertEqual(index["repos"], {"main": str(self.repo.resolve())})
        self.assertEqual(index["schema_version"], 1)
        self.assertTrue((first / "task" / "overview.md").exists())
        self.assertTrue((first / "task" / "returns").is_dir())
        self.assertFalse((first / "repo" / "main").exists())  # no Git side effect yet
        self.assertEqual((first / "task" / "index.yaml").stat().st_mode & 0o777, 0o600)
        self.assertNotIn(BRIEF["Context"], (first / "task" / "overview.md").read_text())

    def test_explicit_continuation_reuses_the_same_directory_without_rewriting(self):
        first = self.create(task_id="rules-1")
        original = (first / "task" / "index.yaml").read_bytes()
        (first / "task" / "notes" / "finding.md").write_text("確認済み")
        resumed = resume_task(self.root, "rules-1", BRIEF, ["chief-of-staff"], {"main": self.repo})
        self.assertEqual(resumed, first)
        self.assertEqual((first / "task" / "index.yaml").read_bytes(), original)
        self.assertTrue((resumed / "task" / "notes" / "finding.md").exists())

    def test_similar_request_without_explicit_id_is_a_separate_workspace(self):
        first = self.create()
        second = self.create()
        self.assertNotEqual(first, second)
        self.assertTrue((first / "task" / "index.yaml").exists())
        self.assertTrue((second / "task" / "index.yaml").exists())
        self.assertEqual(len([p for p in self.root.iterdir() if p.is_dir()]), 2)

    def test_identity_mismatch_cannot_resume_or_change_brief(self):
        first = self.create(task_id="rules-1")
        before = (first / "task" / "index.yaml").read_bytes()
        changed = {**BRIEF, "Done when": "別の成果物"}
        with self.assertRaises(ValueError):
            resume_task(self.root, "rules-1", changed, ["chief-of-staff"], {"main": self.repo})
        with self.assertRaises(ValueError):
            resume_task(self.root, "rules-1", BRIEF, ["other-project"], {"main": self.repo})
        with self.assertRaises(FileExistsError):
            self.create(task_id="rules-1")
        self.assertEqual((first / "task" / "index.yaml").read_bytes(), before)

    def test_rejects_traversal_and_existing_symlink(self):
        with self.assertRaises(ValueError):
            self.create(task_id="../elsewhere")
        self.root.mkdir()
        (self.root / "trap").symlink_to(self.repo, target_is_directory=True)
        with self.assertRaises(ValueError):
            resume_task(self.root, "trap", BRIEF, ["chief-of-staff"], {"main": self.repo})
        self.assertFalse((self.repo / "task").exists())

    def test_rejects_workspace_root_inside_a_repository_before_writing_brief(self):
        hidden = self.repo / "workspaces"
        with self.assertRaises(ValueError):
            create_task(hidden, BRIEF, ["chief-of-staff"], {"main": self.repo}, task_id="unsafe")
        self.assertFalse(hidden.exists())

    def test_rejects_parent_symlink_into_another_repository(self):
        unrelated = self.root.parent / "unrelated"
        unrelated.mkdir()
        (unrelated / ".git").mkdir()
        link = self.root.parent / "link"
        link.symlink_to(unrelated, target_is_directory=True)
        with self.assertRaises(ValueError):
            create_task(link / "workspaces", BRIEF, ["chief-of-staff"],
                        {"main": self.repo}, task_id="unsafe")
        self.assertFalse((unrelated / "workspaces").exists())

    def test_rejects_root_nested_inside_unrelated_bare_repository(self):
        bare = self.root.parent / "archive.git"
        subprocess.run(["git", "init", "--bare", "-q", str(bare)], check=True)
        hidden = bare / "workspaces"
        with self.assertRaises(ValueError):
            create_task(hidden, BRIEF, ["chief-of-staff"],
                        {"main": self.repo}, task_id="unsafe")
        self.assertFalse(hidden.exists())

    def test_rejects_symlinked_task_metadata_on_resume(self):
        first = self.create(task_id="rules-1")
        (first / "task").rename(first / "saved-task")
        (first / "task").symlink_to(first / "saved-task", target_is_directory=True)
        with self.assertRaises(ValueError):
            resume_task(self.root, "rules-1", BRIEF, ["chief-of-staff"], {"main": self.repo})

    def test_multiple_repositories_are_recorded_without_materializing_worktrees(self):
        other = self.root.parent / "second-project"
        other.mkdir()
        first = create_task(self.root, BRIEF, ["chief-of-staff", "second"],
                            {"main": self.repo, "second": other}, task_id="cross-repo")
        self.assertEqual(json.loads((first / "task" / "index.yaml").read_text())["repos"],
                         {"main": str(self.repo.resolve()), "second": str(other.resolve())})
        self.assertEqual(list((first / "repo").iterdir()), [])
        with self.assertRaises(ValueError):
            resume_task(self.root, "cross-repo", BRIEF, ["chief-of-staff", "second"],
                        {"main": self.repo, "second": self.repo})
        with self.assertRaises(ValueError):
            create_task(self.root, BRIEF, ["chief-of-staff", "second"],
                        {"main": self.repo, "second": self.repo}, task_id="duplicate-repo")

    def test_corrupt_index_does_not_resume_or_overwrite_a_task(self):
        first = self.create(task_id="rules-1")
        index = first / "task" / "index.yaml"
        index.write_text("{bad metadata", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "invalid task metadata"):
            resume_task(self.root, "rules-1", BRIEF, ["chief-of-staff"], {"main": self.repo})
        with self.assertRaises(FileExistsError):
            self.create(task_id="rules-1")
        self.assertEqual(index.read_text(), "{bad metadata")

    def test_default_root_is_outside_the_repository_and_override_is_absolute(self):
        home = self.root.parent / "home"
        self.assertEqual(default_root({"HOME": str(home)}),
                         (home / ".local" / "share" / "chief-of-staff" / "workspaces").resolve())
        self.assertEqual(default_root({"HOME": str(home), "CHIEF_OF_STAFF_WORKSPACE_ROOT": str(self.root)}),
                         self.root.resolve())
        with self.assertRaises(ValueError):
            default_root({"HOME": str(home), "CHIEF_OF_STAFF_WORKSPACE_ROOT": "relative/path"})

    def test_launch_reservation_rechecks_if_another_launch_finishes_between_checks(self):
        first = self.create(task_id="rules-1")
        original_check = task_workspace.ensure_task_idle

        def competing_launch(workspace):
            original_check(workspace)
            (first / "task" / "launches" / "other-pi.json").write_text('{"session_id":"other-pi"}')

        with mock.patch.object(task_workspace, "ensure_task_idle", side_effect=competing_launch):
            with self.assertRaises(ValueError):
                reserve_launch(first)
        self.assertFalse((first / "task" / "launch-pending.json").exists())

    def test_clean_synthetic_repo_is_attached_to_isolated_task_worktree(self):
        self.init_repo()
        first = self.create(task_id="first-task")
        second = self.create(task_id="second-task")
        first_repo = attach_worktree(first, "main", orca=str(self.orca))
        second_repo = attach_worktree(second, "main", orca=str(self.orca))
        self.assertNotEqual(first_repo, second_repo)
        self.assertEqual(first_repo, attach_worktree(first, "main", orca=str(self.orca)))
        self.assertEqual(self.git(first_repo, "rev-parse", "--abbrev-ref", "HEAD"), "cos/first-task/main")
        self.assertEqual(self.git(second_repo, "rev-parse", "--abbrev-ref", "HEAD"), "cos/second-task/main")
        (first_repo / "README.md").write_text("first task\n")
        self.assertEqual((second_repo / "README.md").read_text(), "original\n")
        self.assertEqual((self.repo / "README.md").read_text(), "original\n")

    def test_dirty_source_is_attached_at_head_and_changes_are_recorded(self):
        self.init_repo()
        first = self.create(task_id="dirty-task")
        (self.repo / "untracked.txt").write_text("owner work\n")
        (self.repo / "README.md").write_text("owner edit\n")
        target = attach_worktree(first, "main", orca=str(self.orca))
        self.assertEqual((target / "README.md").read_text(), "original\n")
        self.assertFalse((target / "untracked.txt").exists())
        self.assertEqual((self.repo / "README.md").read_text(), "owner edit\n")
        self.assertEqual(task_workspace.source_changes(first, "main"), [" M README.md", "?? untracked.txt"])
        (self.repo / "untracked.txt").unlink()
        self.assertEqual(attach_worktree(first, "main", orca=str(self.orca)), target)
        self.assertEqual(task_workspace.source_changes(first, "main"), [" M README.md"])  # refreshed on reuse

    def _launched_task(self, task_id="collect-test"):
        workspace = self.create(task_id=task_id)
        reserve_launch(workspace)
        record_launch(workspace, "synthetic-pi")
        return workspace

    def test_collect_pi_return_selects_last_assistant_report_and_records_unverified_return(self):
        workspace = self._launched_task()
        response = {"result": {"orcaSessionId": "synthetic-pi", "state": "done", "entries": [
            {"kind": "message", "role": "assistant", "text": "initial report"},
            {"kind": "message", "role": "user", "text": "not the report"},
            {"kind": "message", "role": "assistant", "text": "   "},
            {"kind": "message", "role": "assistant", "text": "final report"},
            {"kind": "tool", "role": "assistant", "text": "not a message"},
        ]}}
        with mock.patch.object(task_workspace.subprocess, "run", return_value=SimpleNamespace(
                returncode=0, stdout=json.dumps(response), stderr="")) as run:
            receipt = task_workspace.collect_pi_return(workspace, "synthetic-pi", orca="mock-orca")
        run.assert_called_once_with(["mock-orca", "agent", "read", "synthetic-pi", "--limit", "10", "--json"],
                                    text=True, capture_output=True)
        saved = json.loads(receipt.read_text(encoding="utf-8"))
        self.assertEqual(saved, {"session_id": "synthetic-pi", "report": "final report", "verified": False})
        self.assertIn("state: awaiting_verification", (workspace / "task" / "overview.md").read_text())
        self.assertFalse((workspace / "task" / "returns" / "synthetic-pi-verification.json").exists())

    def test_collect_pi_return_rejects_incomplete_or_mismatched_session_without_record(self):
        scenarios = (("running", "synthetic-pi"), ("done", "different-session"))
        for index, (state, returned_id) in enumerate(scenarios):
            with self.subTest(state=state, returned_id=returned_id):
                workspace = self._launched_task(f"collect-failure-{index}")
                response = {"result": {"orcaSessionId": returned_id, "state": state,
                                        "entries": [{"kind": "message", "role": "assistant",
                                                     "text": "must not be recorded"}]}}
                with mock.patch.object(task_workspace.subprocess, "run", return_value=SimpleNamespace(
                        returncode=0, stdout=json.dumps(response), stderr="")):
                    with self.assertRaisesRegex(ValueError, "not complete or identity differs"):
                        task_workspace.collect_pi_return(workspace, "synthetic-pi", orca="mock-orca")
                returns = workspace / "task" / "returns"
                self.assertEqual(list(returns.iterdir()), [])
                self.assertIn("state: delegated", (workspace / "task" / "overview.md").read_text())

    def test_verification_receipt_cannot_masquerade_as_another_session_return(self):
        workspace = self.create(task_id="receipt-collision")
        reserve_launch(workspace)
        record_launch(workspace, "synthetic-pi")
        record_return(workspace, "synthetic-pi", "report", verified=False)
        verify_return(workspace, "synthetic-pi", done_when_met=False, evidence=["not met"])
        with self.assertRaises(ValueError):
            verify_return(workspace, "synthetic-pi-verification", done_when_met=True,
                          evidence=["not a return"])
        self.assertIn("state: blocked", (workspace / "task" / "overview.md").read_text())


if __name__ == "__main__":
    unittest.main()
