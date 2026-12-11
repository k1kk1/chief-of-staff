"""`cos task clean`, interrupted sessions and reopening a finished task with `cos task resume`."""
from __future__ import annotations

import json
import subprocess

from cos_command import state, task
from .test_cos_project_task import Base, git, snapshot


class Clean(Base):
    def setUp(self):
        super().setUp()
        self.directory = self.make_project("alpha")
        self.source = self.directory / "repos" / "alpha"
        self.task_dir = self.directory / "tasks" / "t1"
        self.tree = self.task_dir / "worktrees" / "alpha"
        self.json_call(task, ["new", "t1", "--project", "alpha"])
        self.set_status("done")

    def record(self) -> dict:
        return json.loads((self.task_dir / "task.json").read_text())

    def write(self, data: dict) -> None:
        (self.task_dir / "task.json").write_text(json.dumps(data))

    def set_status(self, status: str) -> None:
        self.write({**self.record(), "status": status})

    def clean(self, *argv, expect=0):
        return self.json_call(task, ["clean", "t1", "--project", "alpha", *argv], expect=expect)

    def branch_exists(self, name="task/t1") -> bool:
        return bool(git("branch", "--list", name, cwd=self.source))

    def commit(self) -> None:
        (self.tree / "new.txt").write_text("work\n")
        git("add", "new.txt", cwd=self.tree)
        git("commit", "-q", "-m", "work", cwd=self.tree)

    def refused(self, kinds, *argv, code):
        """--yes refuses for exactly these reasons and changes nothing."""
        plan = self.clean(*argv)
        self.assertEqual([entry["kind"] for entry in plan["blocked_by"]], kinds)
        self.assertEqual({item["action"] for item in plan["worktrees"] + plan["branches"]}, {"keep"})
        before = snapshot(self.directory)
        error = self.clean("--yes", *argv, expect=4)
        self.assertEqual(error["error"]["code"], code)
        self.assertEqual(error["plan"]["blocked_by"], plan["blocked_by"])
        self.assertEqual(snapshot(self.directory), before)
        self.assertTrue(self.branch_exists())


class CleanTests(Clean):
    def test_plan_changes_nothing_then_yes_removes_worktree_and_merged_branch_only(self):
        (self.task_dir / "brief.md").write_text("brief\n")
        (self.task_dir / "report.md").write_text("report\n")
        self.commit()
        git("merge", "-q", "--ff-only", "task/t1", cwd=self.source)
        before = snapshot(self.root)
        plan = self.clean()
        self.assertEqual(snapshot(self.root), before)
        self.assertEqual((plan["schema"], plan["executed"], plan["blocked_by"]), ("cos.clean-plan/1", False, []))
        self.assertEqual(plan["worktrees"], [{"repo": "alpha", "path": "tasks/t1/worktrees/alpha", "branch": "task/t1",
                                              "dirty": False, "unmerged_commits": 0, "content_merged": False,
                                              "action": "remove"}])
        self.assertEqual(plan["branches"], [{"repo": "alpha", "branch": "task/t1", "action": "delete"}])

        head = git("rev-parse", "HEAD", cwd=self.source)
        result = self.clean("--yes")
        self.assertEqual((result["executed"], result["status"]), (True, "cleaned"))
        self.assertFalse(self.tree.exists())
        self.assertFalse(self.branch_exists())
        self.assertEqual((git("rev-parse", "HEAD", cwd=self.source), git("branch", "--show-current", cwd=self.source),
                          git("status", "--porcelain", cwd=self.source)), (head, "main", ""))
        self.assertEqual(((self.task_dir / "brief.md").read_text(), (self.task_dir / "report.md").read_text()),
                         ("brief\n", "report\n"))
        record = self.record()
        self.assertEqual((record["status"], record["worktrees"][0]["state"]), ("cleaned", "removed"))
        again = self.clean("--yes")
        self.assertEqual((again["executed"], again["worktrees"][0]["action"]), (False, "already_removed"))
        self.assertEqual(self.record(), record)

    def test_unfinished_dirty_and_unmerged_are_refused(self):
        for status in ("planned", "active", "waiting", "abandoned"):
            with self.subTest(status=status):
                self.set_status(status)
                self.refused(["status"], code="conflict")
                self.refused(["status"], "--force", code="conflict")
        self.set_status("done")
        (self.tree / "untracked.txt").write_text("x\n")
        self.refused(["dirty"], code="dirty")
        (self.tree / "untracked.txt").unlink()
        self.commit()
        self.refused(["unmerged"], code="dirty")

    def test_a_running_lead_or_worker_is_refused_even_with_force(self):
        data = self.record()
        data["sessions"] = [{"id": "s1", "role": "lead", "ended_at": None}, {"id": "s2", "role": "impl", "ended_at": None}]
        self.write(data)
        for scope, session in (("task", None), ("session", "s2")):
            with self.subTest(scope=scope), state.ScopeLock(self.home, scope=scope, project="alpha", task="t1",
                                                           session=session, agent="claude"):
                self.refused(["running"], code="conflict")
                self.refused(["running"], "--force", code="conflict")

    def test_force_removes_the_worktree_but_never_an_unmerged_branch_or_uncommitted_changes(self):
        self.commit()
        (self.tree / "untracked.txt").write_text("x\n")
        self.refused(["dirty"], "--force", code="dirty")
        self.assertEqual((self.tree / "untracked.txt").read_text(), "x\n")
        (self.tree / "untracked.txt").unlink()
        tip = git("rev-parse", "task/t1", cwd=self.source)
        result = self.clean("--yes", "--force")
        self.assertEqual((result["worktrees"][0]["dirty"], result["worktrees"][0]["unmerged_commits"],
                          result["worktrees"][0]["content_merged"]), (False, 1, False))
        self.assertEqual(result["branches"][0]["action"], "keep")
        self.assertFalse(self.tree.exists())
        self.assertEqual(git("rev-parse", "task/t1", cwd=self.source), tip)

    def test_a_squash_merged_task_is_cleaned_without_force_and_its_branch_is_kept(self):
        self.commit()
        (self.tree / "second.txt").write_text("more\n")
        git("add", "second.txt", cwd=self.tree)
        git("commit", "-q", "-m", "second", cwd=self.tree)
        git("merge", "-q", "--squash", "task/t1", cwd=self.source)
        git("commit", "-q", "-m", "squash", cwd=self.source)
        (self.source / "later.txt").write_text("later\n")
        git("add", "later.txt", cwd=self.source)
        git("commit", "-q", "-m", "later", cwd=self.source)
        plan = self.clean()
        self.assertEqual(plan["blocked_by"], [])
        self.assertEqual((plan["worktrees"][0]["unmerged_commits"], plan["worktrees"][0]["content_merged"]), (2, True))
        tip = git("rev-parse", "task/t1", cwd=self.source)
        result = self.clean("--yes")
        self.assertEqual((result["status"], result["branches"][0]["action"]), ("cleaned", "keep"))
        self.assertFalse(self.tree.exists())
        self.assertEqual(git("rev-parse", "task/t1", cwd=self.source), tip)

    def test_content_that_differs_from_head_is_still_unmerged(self):
        self.commit()
        git("merge", "-q", "--squash", "task/t1", cwd=self.source)
        git("commit", "-q", "-m", "squash", cwd=self.source)
        (self.tree / "new.txt").write_text("changed after the squash\n")
        git("commit", "-q", "-am", "after", cwd=self.tree)
        self.refused(["unmerged"], code="dirty")
        self.assertIs(self.clean()["worktrees"][0]["content_merged"], False)

    def test_detached_commits_count_and_keep_branch_keeps(self):
        git("checkout", "-q", "--detach", cwd=self.tree)
        self.commit()
        self.refused(["unmerged"], code="dirty")
        git("checkout", "-q", "task/t1", cwd=self.tree)
        self.assertEqual(self.clean("--yes", "--keep-branch")["branches"][0]["action"], "keep")
        self.assertTrue(self.branch_exists())

    def test_force_keeps_commits_that_only_a_detached_head_holds(self):
        git("checkout", "-q", "--detach", cwd=self.tree)
        self.commit()
        tip = git("rev-parse", "HEAD", cwd=self.tree)
        git("branch", "task/t1-detached", cwd=self.source)  # taken: the next free name is used
        result = self.clean("--yes", "--force")
        self.assertEqual([(item["branch"], item["action"]) for item in result["branches"]],
                         [("task/t1", "delete"), ("task/t1-detached-2", "create")])
        self.assertFalse(self.tree.exists())
        self.assertEqual(git("rev-parse", "task/t1-detached-2", cwd=self.source), tip)

    def test_a_branch_that_cos_did_not_make_is_kept(self):
        git("branch", "develop", cwd=self.source)
        self.json_call(task, ["new", "t2", "--project", "alpha", "--branch", "develop"])
        path = self.directory / "tasks" / "t2" / "task.json"
        path.write_text(json.dumps({**json.loads(path.read_text()), "status": "done"}))
        result = self.json_call(task, ["clean", "t2", "--project", "alpha", "--yes"])
        self.assertEqual((result["status"], result["branches"][0]["action"]), ("cleaned", "keep"))
        self.assertTrue(self.branch_exists("develop"))

    def test_a_worktree_recorded_or_linked_outside_its_place_is_never_deleted(self):
        outside = self.root / "outside"
        git("worktree", "add", "-q", "-b", "other", str(outside), cwd=self.source)
        original = self.record()
        for path in (str(outside), "../../../outside", "repos/alpha", "tasks/t1"):
            with self.subTest(path=path):
                self.write({**original, "worktrees": [{**original["worktrees"][0], "path": path}]})
                before = snapshot(self.root)
                for argv in ([], ["--yes"], ["--yes", "--force"]):
                    self.assertEqual(self.clean(*argv, expect=4)["error"]["code"], "conflict")
                kept = snapshot(self.root)
                self.assertEqual({k: v for k, v in kept.items() if "/locks" not in k and not k.endswith("/cos/state")},
                                 {k: v for k, v in before.items() if "/locks" not in k and not k.endswith("/cos/state")})
        self.write(original)
        for link in (self.tree, self.tree.parent):
            with self.subTest(link=link.name):
                moved = self.root / "moved"
                link.rename(moved)
                link.symlink_to(outside if link == self.tree else moved)
                self.assertEqual(self.clean("--yes", "--force", expect=4)["error"]["code"], "conflict")
                link.unlink()
                moved.rename(link)
        self.assertTrue((outside / "README.md").exists() and (self.tree / "README.md").exists())


class ReopenTests(Clean):
    def resume(self, *argv, launch=None, expect=0, action="resume"):
        return self.json_call(task, [action, "t1", "--project", "alpha", "--agent", "claude", *argv], expect=expect,
                              launch=launch or (lambda command, **k: subprocess.CompletedProcess(command, 0)))

    def with_conversation(self) -> str:
        """One finished lead session whose conversation Claude saved, on a done task; returns its ID."""
        self.set_status("active")
        conversation = self.resume(action="start")["task"]["sessions"][0]["conversation_id"]
        saved = self.root / ".claude" / "projects" / "p" / f"{conversation}.jsonl"
        saved.parent.mkdir(parents=True)
        saved.write_text("{}\n")
        self.env.pop("CLAUDE_CONFIG_DIR", None)
        self.json_call(task, ["done", "t1", "--project", "alpha"])
        return conversation

    def test_an_interrupted_session_is_shown_and_then_recorded_by_the_next_write(self):
        self.set_status("active")
        self.resume(action="start")
        data = self.record()
        data["sessions"][0].update(ended_at=None, exit=None)  # as a closed tab leaves it
        self.write(data)
        shown = self.json_call(task, ["show", "t1", "--project", "alpha"])
        self.assertEqual((shown["lead_interrupted"], shown["task"]["sessions"][0]["interrupted"]), (True, True))
        (listed,) = self.json_call(task, ["list", "--project", "alpha"])["tasks"]
        self.assertIs(listed["lead_interrupted"], True)
        self.assertEqual(self.record(), data)

        self.json_call(task, ["update", "t1", "--project", "alpha", "--note", "n"])
        record = self.record()
        self.assertEqual((record["status"], record["sessions"][0]["interrupted"], record["sessions"][0]["exit"]),
                         ("active", True, None))
        self.assertIsNotNone(record["sessions"][0]["ended_at"])
        self.assertEqual([e["session"] for e in record["events"] if e["kind"] == "session-interrupted"], ["s1"])

    def test_resume_reopens_a_done_task_in_the_same_conversation_and_start_does_not(self):
        conversation = self.with_conversation()
        self.assertEqual(self.resume(action="start", expect=4)["error"]["code"], "conflict")
        result = self.resume()["task"]
        self.assertEqual((result["status"], result["sessions"][1]["conversation_id"]), ("active", conversation))
        self.assertIn(("done", "active"), [(e.get("from"), e.get("to")) for e in result["events"]])
        self.set_status("abandoned")
        self.resume(expect=4)

    def test_resume_after_clean_makes_the_worktree_again_at_the_same_place(self):
        conversation = self.with_conversation()
        self.clean("--yes")
        (self.source / "later.txt").write_text("later\n")
        git("add", "later.txt", cwd=self.source)
        git("commit", "-q", "-m", "later", cwd=self.source)
        before = self.record()
        plan = self.resume("--print")
        self.assertEqual((plan["cwd"], plan["resume"]["worktrees"][0]["from"]), (str(self.tree), "HEAD"))
        self.assertEqual((self.record(), self.tree.exists()), (before, False))
        # The continued conversation is told the worktree it got back, and nothing it already had.
        self.assertIn(f"片付け済みだった worktree を作り直した（alpha: {self.tree}", plan["prompt"])
        self.assertTrue(plan["prompt"].startswith("cos task resume でこの会話を再開した（前のセッション s1）。"))

        seen = {}

        def launch(command, cwd=None, env=None):
            seen.update(cwd=cwd, command=command, branch=git("branch", "--show-current", cwd=cwd))
            return subprocess.CompletedProcess(command, 0)

        result = self.resume(launch=launch)["task"]
        self.assertEqual((seen["cwd"], seen["branch"]), (self.tree, "task/t1"))
        self.assertIn(conversation, seen["command"])
        self.assertTrue((self.tree / "later.txt").exists())
        self.assertEqual((result["status"], result["worktrees"][0]["state"]), ("active", "present"))

        # A branch that clean kept is used as it is.
        self.commit()
        tip = git("rev-parse", "task/t1", cwd=self.source)
        self.json_call(task, ["done", "t1", "--project", "alpha"])
        self.clean("--yes", "--force")
        self.resume()
        self.assertEqual(git("rev-parse", "HEAD", cwd=self.tree), tip)

    def test_resume_that_cannot_make_the_worktree_changes_nothing(self):
        self.clean("--yes", "--keep-branch")
        git("worktree", "add", "-q", str(self.root / "elsewhere"), "task/t1", cwd=self.source)
        before = self.record()
        self.assertEqual(self.resume(expect=4)["error"]["code"], "conflict")
        self.assertEqual((self.record(), self.tree.exists()), (before, False))
        git("worktree", "remove", str(self.root / "elsewhere"), cwd=self.source)

        # Git makes the worktree, then the record cannot be written: the worktree is taken back.
        original, task.save = task.save, lambda *a: (_ for _ in ()).throw(task.CommandError("io", "disk full"))
        try:
            self.resume(expect=1)
        finally:
            task.save = original
        self.assertEqual((self.record(), self.tree.exists(), self.branch_exists()), (before, False, True))

    def test_resume_takes_back_a_worktree_that_git_left_half_made(self):
        self.clean("--yes")
        before = self.record()
        hook = self.source / ".git" / "hooks" / "post-checkout"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        self.assertEqual(self.resume(expect=1)["error"]["code"], "io")
        self.assertEqual((self.record(), self.tree.exists(), self.branch_exists()), (before, False, False))
        self.assertNotIn("worktrees/alpha", git("worktree", "list", cwd=self.source))
        hook.unlink()
        self.assertEqual(self.resume()["task"]["status"], "active")

    def test_done_closed_by_is_kept_in_the_event_and_shown(self):
        self.set_status("active")
        self.json_call(task, ["done", "t1", "--project", "alpha", "--closed-by", "tab"])
        self.json_call(task, ["done", "t1", "--project", "alpha"])
        (event,) = [e for e in self.record()["events"] if e["kind"] == "status"]
        self.assertEqual((event["to"], event["closed_by"]), ("done", "tab"))
        self.assertEqual(self.json_call(task, ["list", "--project", "alpha"])["tasks"][0]["closed_by"], "tab")
