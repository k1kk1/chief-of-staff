"""`cos project` / `cos task` / `cos start --print --json` in a temporary COS_HOME, COS_WORKSPACE and Git repos."""
from __future__ import annotations

import contextlib
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from cos_command import project, start, task

NOW = datetime(2026, 12, 9, 2, 0, tzinfo=timezone.utc)
GIT_ENV = {"GIT_AUTHOR_NAME": "Synthetic", "GIT_AUTHOR_EMAIL": "synthetic@example.invalid",
           "GIT_COMMITTER_NAME": "Synthetic", "GIT_COMMITTER_EMAIL": "synthetic@example.invalid"}
TASK_KEYS = {"schema", "id", "scope", "project", "title", "status", "created_at", "updated_at", "progress",
             "worktrees", "sessions", "report", "events"}
WORKTREE_KEYS = {"repo", "source", "path", "branch", "branch_created", "base", "state", "error"}
SESSION_KEYS = {"id", "role", "parent", "agent", "model", "cwd", "started_at", "ended_at", "exit", "retry_of",
                "conversation_id", "conversation_source", "report", "brief", "host_env"}


def git(*args, cwd=None) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True,
                          env={**os.environ, **GIT_ENV}).stdout.strip()


def snapshot(root: Path) -> dict:
    """Every path under root with its type, content and mtime (to show that a re-run changed nothing)."""
    found = {}
    for path in sorted(root.rglob("*")):
        info = path.lstat()
        if path.is_symlink():
            found[str(path)] = ("link", os.readlink(path))
        elif path.is_file():
            found[str(path)] = ("file", path.read_bytes(), info.st_mtime_ns)
        else:
            found[str(path)] = ("dir",)
    return found


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home, self.workspace = self.root / "cos", self.root / "workspace"
        self.home.mkdir(mode=0o700)
        self.workspace.mkdir()
        self.env = {**os.environ, "HOME": str(self.root), "COS_HOME": str(self.home),
                    "COS_WORKSPACE": str(self.workspace), "COS_MEMORY_HOME": str(self.home), **GIT_ENV}
        for key in ("HC_TERMINAL_ID", "HERDR_PANE_ID", "ORCA_AGENT_SESSION_ID"):
            self.env.pop(key, None)

    def upstream(self, name: str) -> Path:
        repo = self.root / "upstream" / name
        repo.mkdir(parents=True)
        git("init", "-q", "-b", "main", cwd=repo)
        (repo / "README.md").write_text(name + "\n", encoding="utf-8")
        git("add", "README.md", cwd=repo)
        git("commit", "-q", "-m", "init", cwd=repo)
        return repo

    def call(self, module, argv, **kw):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = module.main(list(argv), env=self.env, clock=lambda: NOW, **kw)
        return code, out.getvalue(), err.getvalue()

    def json_call(self, module, argv, expect=0, **kw):
        code, out, err = self.call(module, [*argv, "--json"], **kw)
        self.assertEqual(code, expect, out + err)
        payload = json.loads(out)
        if expect == 0:
            self.assertIs(payload["ok"], True)
        else:
            self.assertEqual(payload["schema"], "cos.error/1")
            self.assertIs(payload["ok"], False)
            self.assertEqual(set(payload["error"]), {"code", "message", "hint"})
            self.assertEqual(payload["exit"], expect)
        return payload

    def make_project(self, slug="alpha", repo_name="alpha") -> Path:
        upstream = self.upstream(repo_name)
        self.json_call(project, ["new", slug, "--clone", str(upstream)])
        return self.workspace / "projects" / slug


class ProjectTests(Base):
    def test_new_creates_workspace_and_rerun_changes_nothing(self):
        upstream = self.upstream("alpha")
        first = self.json_call(project, ["new", "alpha", "--name", "Alpha", "--clone", str(upstream)])
        self.assertEqual(first["schema"], "cos.project/1")
        self.assertIs(first["created"], True)
        info = first["project"]
        directory = self.workspace / "projects" / "alpha"
        self.assertEqual(set(info), {"slug", "name", "workspace", "root", "repos", "memory_id", "orchestrator", "tasks"})
        self.assertEqual((info["slug"], info["name"], info["workspace"]), ("alpha", "Alpha", str(directory)))
        self.assertEqual(info["root"], str(directory / "repos" / "alpha"))
        self.assertEqual(info["repos"], [{"name": "alpha", "path": str(directory / "repos" / "alpha")}])
        self.assertIsNone(info["memory_id"])
        self.assertEqual(info["orchestrator"], {"running": False, "pid": None, "agent": None, "started_at": None})
        self.assertIn('id = "alpha"', first["memory_snippet"])
        for name in ("tasks", "repos"):
            self.assertTrue((directory / name).is_dir())
        for name in ("AGENTS.project.md", "AGENTS.common.md"):
            self.assertTrue((directory / name).is_symlink())
        self.assertTrue((directory / "AGENTS.md").is_file())
        self.assertFalse((self.home / "memory.toml").exists())

        before = snapshot(self.root)
        again = self.json_call(project, ["new", "alpha", "--name", "Alpha", "--clone", str(upstream)])
        self.assertIs(again["created"], False)
        again = self.json_call(project, ["new", "alpha"])
        self.assertIs(again["created"], False)
        self.assertEqual(snapshot(self.root), before)

    def test_existing_project_md_is_never_overwritten(self):
        directory = self.workspace / "projects" / "alpha"
        directory.mkdir(parents=True)
        root = self.root / "src" / "alpha"
        root.mkdir(parents=True)
        text = f"# Owner Title\n\n- ルート: {root}\n- 説明: 利用者が書いた\n"
        (directory / "project.md").write_text(text, encoding="utf-8")
        result = self.json_call(project, ["new", "alpha", "--root", str(root), "--name", "Other"])
        self.assertIs(result["created"], False)
        self.assertEqual(result["project"]["name"], "Owner Title")
        self.assertIn("memory_snippet", result)
        conflict = self.json_call(project, ["new", "alpha", "--root", str(self.root / "elsewhere")], expect=4)
        self.assertEqual(conflict["error"]["code"], "conflict")
        self.assertEqual((directory / "project.md").read_text(encoding="utf-8"), text)

    def test_memory_appends_once_with_backup(self):
        memory = self.home / "memory.toml"
        original = '[general]\ntimezone = "Asia/Tokyo"\n\n[[projects]]\nid = "other"\npaths = ["/nowhere/other"]\n'
        memory.write_text(original, encoding="utf-8")
        os.chmod(memory, 0o600)
        upstream = self.upstream("alpha")
        self.json_call(project, ["new", "alpha", "--clone", str(upstream)])
        self.assertEqual(memory.read_text(encoding="utf-8"), original)  # without --memory nothing is written
        result = self.json_call(project, ["new", "alpha", "--memory"])
        self.assertIs(result["memory"]["appended"], True)
        self.assertEqual(result["project"]["memory_id"], "alpha")
        backup = Path(result["memory"]["backup"])
        self.assertEqual(backup.parent, self.home / "backups")
        self.assertEqual(backup.read_text(encoding="utf-8"), original)
        updated = memory.read_text(encoding="utf-8")
        self.assertTrue(updated.startswith(original))
        self.assertIn(str(self.workspace / "projects" / "alpha"), updated)
        self.assertEqual(memory.stat().st_mode & 0o777, 0o600)
        again = self.json_call(project, ["new", "alpha", "--memory"])
        self.assertEqual(again["memory"], {"appended": False, "id": "alpha", "backup": None})
        self.assertIsNone(again["memory_snippet"])
        self.assertEqual(memory.read_text(encoding="utf-8"), updated)
        self.assertEqual(len(list((self.home / "backups").iterdir())), 1)

    def test_memory_missing_file_or_path_taken_by_another_id(self):
        upstream = self.upstream("alpha")
        missing = self.json_call(project, ["new", "alpha", "--clone", str(upstream), "--memory"], expect=2)
        self.assertEqual(missing["error"]["code"], "usage")
        self.assertFalse((self.home / "memory.toml").exists())
        taken = f'[[projects]]\nid = "renamed"\npaths = ["{self.workspace / "projects" / "alpha"}"]\n'
        (self.home / "memory.toml").write_text(taken, encoding="utf-8")
        self.assertEqual(self.json_call(project, ["new", "alpha", "--memory"], expect=4)["error"]["code"], "conflict")
        self.assertEqual((self.home / "memory.toml").read_text(encoding="utf-8"), taken)
        self.assertFalse((self.home / "backups").exists())
        self.assertEqual(self.json_call(project, ["show", "alpha"])["project"]["memory_id"], "renamed")

    def test_list_show_and_errors(self):
        self.make_project("alpha")
        broken = self.workspace / "projects" / "broken"
        broken.mkdir()
        (broken / "project.md").write_text("# Broken\n", encoding="utf-8")
        (self.workspace / "projects" / "no-registration").mkdir()
        listing = self.json_call(project, ["list"])
        self.assertEqual(listing["schema"], "cos.project-list/1")
        self.assertEqual([p["slug"] for p in listing["projects"]], ["alpha"])
        self.assertEqual([p["slug"] for p in listing["problems"]], ["broken"])
        shown = self.json_call(project, ["show", "alpha"])
        self.assertEqual(shown["project"]["slug"], "alpha")
        self.assertEqual(shown["project"]["tasks"], {"planned": 0, "active": 0, "waiting": 0, "done": 0,
                                                     "abandoned": 0, "cleaned": 0, "legacy": 0})
        self.assertNotIn("created", shown)
        self.assertIsNone(shown["memory_snippet"])
        self.assertEqual(self.json_call(project, ["show", "missing"], expect=2)["error"]["code"], "not_found")
        self.assertEqual(self.json_call(project, ["new", "Bad Slug", "--root", "/x"], expect=2)["error"]["code"], "usage")
        self.assertEqual(self.json_call(project, ["new", "fresh"], expect=2)["error"]["code"], "usage")
        self.assertEqual(self.json_call(project, ["bogus"], expect=2)["error"]["code"], "usage")
        failed = self.json_call(project, ["new", "gamma", "--clone", str(self.root / "no-such-repo")], expect=1)
        self.assertEqual(failed["error"]["code"], "io")
        self.assertTrue((self.workspace / "projects" / "gamma" / "tasks").is_dir())  # kept after the failure
        self.assertFalse((self.workspace / "projects" / "gamma" / "project.md").exists())


class TaskTests(Base):
    def setUp(self):
        super().setUp()
        self.directory = self.make_project("alpha")
        self.source = self.directory / "repos" / "alpha"

    def source_state(self, source=None):
        source = source or self.source
        return (git("rev-parse", "--abbrev-ref", "HEAD", cwd=source), git("rev-parse", "HEAD", cwd=source),
                git("status", "--porcelain", cwd=source))

    def test_new_makes_worktree_and_rerun_reuses_it(self):
        before = self.source_state()
        result = self.json_call(task, ["new", "t1", "--project", "alpha", "--title", "First"])
        self.assertEqual(result["schema"], "cos.task/1")
        self.assertIs(result["created"], True)
        record = result["task"]
        self.assertEqual(set(record), TASK_KEYS)
        self.assertEqual((record["id"], record["scope"], record["project"], record["status"]), ("t1", "project", "alpha", "planned"))
        self.assertEqual((record["progress"], record["report"], record["sessions"]),
                         ({"done": None, "total": None, "note": None}, None, []))
        (tree,) = record["worktrees"]
        self.assertEqual(set(tree), WORKTREE_KEYS)
        self.assertEqual((tree["repo"], tree["source"], tree["path"], tree["branch"], tree["state"]),
                         ("alpha", "repos/alpha", "tasks/t1/worktrees/alpha", "task/t1", "present"))
        self.assertEqual(tree["base"], before[1])
        self.assertIsNone(tree["error"])
        path = self.directory / "tasks" / "t1" / "worktrees" / "alpha"
        self.assertEqual(git("rev-parse", "--abbrev-ref", "HEAD", cwd=path), "task/t1")
        self.assertEqual(Path(git("rev-parse", "--show-toplevel", cwd=path)).resolve(), path.resolve())
        self.assertEqual(json.loads((self.directory / "tasks" / "t1" / "task.json").read_text()), record)
        self.assertEqual(self.source_state(), before)  # repos/<repo> keeps its checkout and branch

        snap = snapshot(self.directory)
        again = self.json_call(task, ["new", "t1", "--project", "alpha", "--title", "First"])
        self.assertIs(again["created"], False)
        self.assertEqual(again["task"]["worktrees"], record["worktrees"])
        self.assertEqual(snapshot(self.directory), snap)

        for argv in (["--title", "Other"], ["--branch", "feature/x"], ["--no-worktree"], ["--base", "HEAD~0", "--title", "Nope"]):
            with self.subTest(argv=argv):
                self.assertEqual(self.json_call(task, ["new", "t1", "--project", "alpha", *argv], expect=4)["error"]["code"], "conflict")
        self.assertEqual(snapshot(self.directory), snap)
        self.assertEqual(self.source_state(), before)

    def test_partial_failure_keeps_created_and_records_failed(self):
        second = self.directory / "repos" / "beta"
        git("clone", "-q", str(self.upstream("beta")), str(second))
        broken = {"on": True}

        def run(command, **kw):  # git fails to add the beta worktree while broken is on
            if broken["on"] and command[:3] == ["git", "-C", str(second)] and command[3:5] == ["worktree", "add"]:
                return subprocess.CompletedProcess(command, 128, "", "fatal: synthetic failure")
            return subprocess.run(command, **kw)

        argv = ["new", "t2", "--project", "alpha", "--repo", "alpha", "--repo", "beta"]
        failed = self.json_call(task, argv, expect=1, run=run)
        self.assertEqual(failed["error"]["code"], "io")
        states = {tree["repo"]: tree["state"] for tree in failed["task"]["worktrees"]}
        self.assertEqual(states, {"alpha": "present", "beta": "failed"})
        recorded = json.loads((self.directory / "tasks" / "t2" / "task.json").read_text())
        self.assertEqual({tree["repo"]: tree["state"] for tree in recorded["worktrees"]}, states)
        alpha_tree = self.directory / "tasks" / "t2" / "worktrees" / "alpha"
        marker = (alpha_tree / ".git").stat().st_mtime_ns
        broken["on"] = False
        fixed = self.json_call(task, argv, run=run)
        self.assertIs(fixed["created"], False)
        self.assertEqual({tree["repo"]: tree["state"] for tree in fixed["task"]["worktrees"]}, {"alpha": "present", "beta": "present"})
        self.assertEqual((alpha_tree / ".git").stat().st_mtime_ns, marker)  # not re-created

    def test_existing_branch_is_used_only_at_the_base(self):
        git("branch", "task/t7", cwd=self.source)  # at HEAD = the recorded base, not checked out
        used = self.json_call(task, ["new", "t7", "--project", "alpha"])
        self.assertEqual(used["task"]["worktrees"][0]["state"], "present")
        (self.source / "more.txt").write_text("x\n")
        git("add", "more.txt", cwd=self.source)
        git("commit", "-q", "-m", "more", cwd=self.source)
        git("branch", "task/t8", cwd=self.source)
        git("reset", "-q", "--hard", "HEAD~1", cwd=self.source)  # the branch is ahead of the base
        taken = self.json_call(task, ["new", "t8", "--project", "alpha"], expect=4)
        self.assertEqual(taken["error"]["code"], "conflict")
        self.assertEqual(taken["task"]["worktrees"][0]["state"], "failed")

    def test_sources_only_from_repos_and_global_has_no_worktree(self):
        outside = self.upstream("outside")
        self.assertEqual(self.json_call(task, ["new", "t3", "--project", "alpha", "--repo", "missing"], expect=2)["error"]["code"], "usage")
        (self.directory / "repos" / "linked").symlink_to(outside)
        self.json_call(task, ["new", "t3", "--project", "alpha", "--repo", "linked"], expect=2)
        self.assertFalse((self.directory / "tasks" / "t3").exists())
        self.assertNotIn("task/t3", git("branch", "--list", cwd=outside))
        result = self.json_call(task, ["new", "g1", "--global", "--title", "Global"])
        self.assertEqual((result["task"]["scope"], result["task"]["project"], result["task"]["worktrees"]), ("global", None, []))
        self.assertTrue((self.workspace / "tasks" / "g1" / "task.json").is_file())
        self.json_call(task, ["new", "g2", "--global", "--repo", "alpha"], expect=2)
        derived = self.json_call(task, ["new", "--global", "--title", "Fix the Thing"])
        self.assertEqual(derived["task"]["id"], f"fix-the-thing-{NOW.astimezone().strftime('%Y%m%d')}")
        for bad in ("a--b", "Upper", "a.b", "-a"):
            with self.subTest(task_id=bad):
                self.assertEqual(self.json_call(task, ["new", bad, "--global"], expect=2)["error"]["code"], "usage")
        plan = self.json_call(task, ["start", "g1", "--global", "--agent", "pi", "--print"])
        self.assertEqual((plan["lock"], plan["cwd"]), ("task-_global--g1.lock", str(self.workspace / "tasks" / "g1")))

    def test_legacy_list_and_show(self):
        legacy = self.directory / "tasks" / "old-task"
        legacy.mkdir()
        (legacy / "spec.md").write_text("old\n", encoding="utf-8")
        self.json_call(task, ["new", "t4", "--project", "alpha", "--brief", str(legacy / "spec.md")])
        listing = self.json_call(task, ["list", "--project", "alpha"])
        self.assertEqual(listing["schema"], "cos.task-list/1")
        by_id = {entry["id"]: entry for entry in listing["tasks"]}
        self.assertEqual(by_id["old-task"], {"id": "old-task", "project": "alpha", "path": "tasks/old-task", "legacy": True})
        self.assertIs(by_id["t4"]["legacy"], False)
        self.assertIs(by_id["t4"]["lead_running"], False)
        self.assertTrue({"id", "scope", "project", "title", "status", "progress", "updated_at"} <= set(by_id["t4"]))
        self.assertEqual(self.json_call(task, ["list", "--status", "active"])["tasks"], [])
        self.assertEqual(self.json_call(task, ["show", "old-task", "--project", "alpha"], expect=4)["error"]["code"], "conflict")
        self.assertEqual(self.json_call(task, ["new", "old-task", "--project", "alpha"], expect=4)["error"]["code"], "conflict")
        self.assertEqual(self.json_call(task, ["show", "nope", "--project", "alpha"], expect=2)["error"]["code"], "not_found")
        shown = self.json_call(task, ["show", "t4"], cwd=self.directory)  # project taken from the folder
        self.assertEqual(shown["task"]["project"], "alpha")
        self.assertIs(shown["lead_running"], False)
        self.assertIs(shown["task"]["lead"]["running"], False)
        self.assertEqual((self.directory / "tasks" / "t4" / "brief.md").read_text(), "old\n")

    def test_start_lead_records_session_and_refuses_second_lead(self):
        self.json_call(task, ["new", "t5", "--project", "alpha", "--title", "Lead"])
        task_json = self.directory / "tasks" / "t5" / "task.json"
        recorded = task_json.read_bytes()
        plan = self.json_call(task, ["start", "t5", "--project", "alpha", "--role", "lead", "--agent", "claude", "--print"])
        self.assertEqual(plan["schema"], "cos.launch-plan/1")
        self.assertTrue({"argv", "cwd", "env", "prompt", "lock", "record"} <= set(plan))
        worktree = self.directory / "tasks" / "t5" / "worktrees" / "alpha"
        self.assertEqual((plan["cwd"], plan["argv"][0], plan["argv"][-1]), (str(worktree), "claude", plan["prompt"]))
        self.assertEqual(set(plan["record"]), SESSION_KEYS)
        self.assertEqual(plan["lock"], "task-alpha--t5.lock")
        self.assertEqual(task_json.read_bytes(), recorded)  # --print writes nothing
        self.assertFalse((self.home / "state" / "locks" / plan["lock"]).exists())

        inner = {}

        def launch(command, cwd=None, env=None):
            inner["cwd"] = cwd
            inner["during"] = json.loads(task_json.read_text())
            inner["second"] = self.call(task, ["start", "t5", "--project", "alpha", "--agent", "codex", "--json"],
                                        launch=lambda *a, **k: self.fail("second lead started"))
            return subprocess.CompletedProcess(command, 0)

        self.env["HC_TERMINAL_ID"] = "t7"
        code, out, err = self.call(task, ["start", "t5", "--project", "alpha", "--agent", "claude"], launch=launch)
        self.assertEqual(code, 0, err)
        self.assertEqual(inner["cwd"], worktree)
        second_code, second_out, _ = inner["second"]
        self.assertEqual(second_code, 3)
        self.assertEqual(json.loads(second_out)["error"]["code"], "locked")
        during = inner["during"]
        self.assertEqual(during["status"], "active")
        (session,) = during["sessions"]
        self.assertEqual(set(session), SESSION_KEYS)
        self.assertEqual((session["id"], session["role"], session["agent"], session["cwd"], session["host_env"]),
                         ("s1", "lead", "claude", "tasks/t5/worktrees/alpha", {"HC_TERMINAL_ID": "t7"}))
        self.assertIsNone(session["ended_at"])
        final = json.loads(task_json.read_text())
        self.assertEqual(len(final["sessions"]), 1)  # the refused second lead recorded nothing
        self.assertEqual(final["sessions"][0]["exit"], 0)
        self.assertIsNotNone(final["sessions"][0]["ended_at"])
        self.assertEqual([e["kind"] for e in final["events"]], ["created", "worktree", "status", "session", "session-end"])
        self.assertIs(self.json_call(task, ["show", "t5", "--project", "alpha"])["task"]["sessions"][0]["running"], False)

        unsupported = self.json_call(task, ["start", "t5", "--project", "alpha", "--agent", "hermes", "--print"], expect=2)
        self.assertEqual(unsupported["error"]["code"], "unsupported_agent")
        worker = self.json_call(task, ["start", "t5", "--project", "alpha", "--agent", "claude", "--role", "impl", "--print"])
        self.assertEqual((worker["lock"], worker["lock_state"], worker["record"]["role"]), (None, None, "impl"))

    def test_lead_lock_held_by_another_process_exits_3(self):
        self.json_call(task, ["new", "t6", "--project", "alpha"])
        from cos_command import state
        with state.ScopeLock(self.home, scope="task", project="alpha", task="t6", agent="claude", mode="lead"):
            code, out, err = self.call(task, ["start", "t6", "--project", "alpha", "--agent", "claude"],
                                       launch=lambda *a, **k: self.fail("started while locked"))
            shown = self.json_call(task, ["show", "t6", "--project", "alpha"])
        self.assertEqual(code, 3, err)
        self.assertEqual(shown["task"]["sessions"], [])
        self.assertIs(shown["lead_running"], True)
        self.assertIs(shown["task"]["lead"]["running"], True)
        self.assertNotIn("lead", json.loads((self.directory / "tasks" / "t6" / "task.json").read_text()))


class ReviewRegressionTests(Base):
    """Findings from the Phase 1 review, each reproduced as it was reported."""

    def setUp(self):
        super().setUp()
        self.directory = self.make_project("p", "p")
        self.source = self.directory / "repos" / "p"
        self.outside = self.root / "outside"
        self.outside.mkdir()

    def test_symlinked_tasks_folder_is_refused_before_any_write(self):
        (self.directory / "tasks").rmdir()
        (self.directory / "tasks").symlink_to(self.outside)
        result = self.json_call(task, ["new", "escape", "--project", "p"], expect=4)
        self.assertEqual(result["error"]["code"], "conflict")
        self.assertEqual(list(self.outside.iterdir()), [])
        self.assertNotIn("task/escape", git("branch", "--list", cwd=self.source))
        listing = self.json_call(task, ["list", "--project", "p"])
        self.assertEqual((listing["tasks"], len(listing["problems"])), ([], 1))

    def test_symlinked_task_or_worktrees_folder_is_refused(self):
        self.json_call(task, ["new", "t1", "--project", "p", "--no-worktree"])
        (self.directory / "tasks" / "t2").symlink_to(self.outside)
        self.assertEqual(self.json_call(task, ["new", "t2", "--project", "p"], expect=4)["error"]["code"], "conflict")
        self.assertEqual(self.json_call(task, ["show", "t2", "--project", "p"], expect=4)["error"]["code"], "conflict")
        broken = {"on": True}

        def run(command, **kw):
            if broken["on"] and command[3:5] == ["worktree", "add"]:
                return subprocess.CompletedProcess(command, 128, "", "fatal: synthetic failure")
            return subprocess.run(command, **kw)

        self.json_call(task, ["new", "t3", "--project", "p"], expect=1, run=run)
        trees = self.directory / "tasks" / "t3" / "worktrees"
        if trees.exists():
            trees.rmdir()
        trees.symlink_to(self.outside)
        broken["on"] = False
        result = self.json_call(task, ["new", "t3", "--project", "p"], expect=4, run=run)
        self.assertEqual(result["task"]["worktrees"][0]["state"], "failed")
        self.assertEqual(list(self.outside.iterdir()), [])

    def test_memory_lock_and_file_come_from_the_same_home(self):
        memory_home = self.root / "memory-home"
        memory_home.mkdir(mode=0o700)
        original = '[[projects]]\nid = "other"\npaths = ["/nowhere"]\n'
        (memory_home / "memory.toml").write_text(original, encoding="utf-8")
        self.env["COS_MEMORY_HOME"] = str(memory_home)
        result = self.json_call(project, ["new", "p", "--memory"])
        self.assertIs(result["memory"]["appended"], True)
        self.assertEqual(Path(result["memory"]["backup"]).parent, memory_home / "backups")
        self.assertTrue((memory_home / "state" / "locks" / "memory-toml.lock").exists())
        self.assertFalse((self.home / "state" / "locks" / "memory-toml.lock").exists())
        self.assertFalse((self.home / "memory.toml").exists())
        self.assertEqual(result["project"]["memory_id"], "p")

    def test_omitted_branch_is_compared_as_the_default(self):
        self.json_call(task, ["new", "t4", "--project", "p", "--branch", "custom"])
        result = self.json_call(task, ["new", "t4", "--project", "p"], expect=4)
        self.assertIn("custom", result["error"]["message"])
        self.json_call(task, ["new", "t4", "--project", "p", "--branch", "custom"])

    def test_write_failures_keep_the_json_contract(self):
        broken = {"on": True}

        def run(command, **kw):
            if broken["on"] and command[3:5] == ["worktree", "add"]:
                return subprocess.CompletedProcess(command, 128, "", "fatal: synthetic failure")
            return subprocess.run(command, **kw)

        self.json_call(task, ["new", "t5", "--project", "p"], expect=1, run=run)
        trees = self.directory / "tasks" / "t5" / "worktrees"
        if trees.exists():
            trees.rmdir()
        trees.write_text("not a folder\n")  # the worktree's parent cannot be made
        broken["on"] = False
        result = self.json_call(task, ["new", "t5", "--project", "p"], expect=4, run=run)
        self.assertEqual(result["task"]["worktrees"][0]["state"], "failed")
        trees.unlink()
        task_dir = self.directory / "tasks" / "t5"
        os.chmod(task_dir, 0o500)  # task.json can no longer be replaced
        self.addCleanup(os.chmod, task_dir, 0o700)
        result = self.json_call(task, ["new", "t5", "--project", "p"], expect=1, run=run)
        self.assertEqual(result["error"]["code"], "io")

    def test_repo_set_must_match_the_record_exactly(self):
        second = self.directory / "repos" / "q"
        git("clone", "-q", str(self.upstream("q")), str(second))
        self.json_call(task, ["new", "t6", "--project", "p"])  # the main repo p only
        snap = snapshot(self.directory / "tasks")
        for argv in (["--repo", "p", "--repo", "q"], ["--repo", "q"]):  # more, or a different one
            with self.subTest(argv=argv):
                self.assertEqual(self.json_call(task, ["new", "t6", "--project", "p", *argv], expect=4)["error"]["code"], "conflict")
        self.assertEqual(snapshot(self.directory / "tasks"), snap)
        self.assertNotIn("task/t6", git("branch", "--list", cwd=second))
        self.json_call(task, ["new", "t9", "--project", "p", "--repo", "p", "--repo", "q"])
        self.assertEqual(self.json_call(task, ["new", "t9", "--project", "p", "--repo", "p"], expect=4)["error"]["code"], "conflict")
        same = self.json_call(task, ["new", "t9", "--project", "p", "--repo", "q", "--repo", "p"])  # order does not matter
        self.assertEqual([(w["repo"], w["state"], w["error"]) for w in same["task"]["worktrees"]],
                         [("p", "present", None), ("q", "present", None)])
        self.json_call(task, ["new", "t7", "--project", "p", "--no-worktree"])
        self.assertEqual(self.json_call(task, ["new", "t7", "--project", "p"], expect=4)["error"]["code"], "conflict")

    def test_cli_that_cannot_start_is_io_and_unknown_agent_is_unsupported(self):
        self.json_call(task, ["new", "t8", "--project", "p"])

        def launch(command, cwd=None, env=None):
            raise FileNotFoundError(2, "No such file or directory", command[0])

        result = self.json_call(task, ["start", "t8", "--project", "p", "--agent", "claude"], expect=1, launch=launch)
        self.assertEqual(result["error"]["code"], "io")
        shown = self.json_call(task, ["show", "t8", "--project", "p"])["task"]
        self.assertEqual((shown["status"], shown["sessions"]), ("planned", []))  # nothing ran, nothing changed
        self.assertEqual(shown["events"][-1]["kind"], "launch-failed")
        self.assertIs(self.json_call(task, ["show", "t8", "--project", "p"])["lead_running"], False)
        self.assertEqual(self.json_call(task, ["start", "t8", "--project", "p", "--agent", "hermes"], expect=2)["error"]["code"],
                         "unsupported_agent")

    def test_start_print_json_error_codes_are_structured(self):
        (self.home / "config.toml").write_text('[default]\nagent = "claude"\n', encoding="utf-8")
        cases = [(["--project", "p", "--agent", "hermes"], "unsupported_agent", 2),
                 (["--project", "missing"], "not_found", 2)]
        broken = self.workspace / "projects" / "broken"
        broken.mkdir()
        (broken / "project.md").write_text("# Broken\n", encoding="utf-8")
        cases.append((["--project", "broken"], "usage", 2))
        for argv, code, exit_code in cases:
            with self.subTest(argv=argv):
                done, out, _ = self.call(start, [*argv, "--print", "--json"], sessions=lambda: [])
                payload = json.loads(out)
                self.assertEqual((done, payload["exit"], payload["error"]["code"]), (exit_code, exit_code, code))
        (self.home / "config.toml").unlink()
        done, out, _ = self.call(start, ["--project", "p", "--print", "--json"], sessions=lambda: [])
        self.assertEqual((done, json.loads(out)["error"]["code"]), (2, "usage"))


class StartPlanTests(Base):
    def test_start_print_json_is_a_launch_plan(self):
        self.make_project("alpha")
        (self.home / "config.toml").write_text('[default]\nagent = "claude"\n', encoding="utf-8")
        code, out, err = self.call(start, ["--project", "alpha", "--print", "--json"], run=lambda *a, **k: None,
                                   sessions=lambda: [])
        self.assertEqual(code, 0, err)
        plan = json.loads(out)
        self.assertEqual((plan["schema"], plan["ok"]), ("cos.launch-plan/1", True))
        self.assertEqual(plan["cwd"], str(self.workspace / "projects" / "alpha"))
        self.assertEqual(plan["argv"][-1], plan["prompt"])
        self.assertEqual(plan["record"]["project"], "alpha")
        self.assertEqual(plan["lock"], "project-alpha.lock")
        self.assertEqual((plan["record"]["agent"], plan["record"]["result"]), ("claude", "starting"))
        self.assertFalse((self.home / "state").exists())
        (self.root / "guide.md").write_text("HOST GUIDE\n")
        _, out, _ = self.call(start, ["--project", "alpha", "--print", "--json", "--prompt-file", str(self.root / "guide.md")],
                              sessions=lambda: [])
        self.assertEqual(json.loads(out)["prompt"], plan["prompt"] + "\n\nHOST GUIDE")
        code, out, _ = self.call(start, ["--project", "missing", "--print", "--json"], sessions=lambda: [])
        self.assertEqual((code, json.loads(out)["error"]["code"]), (2, "not_found"))
        code, out, _ = self.call(start, ["--project", "alpha", "--json"], sessions=lambda: [])
        self.assertEqual((code, json.loads(out)["error"]["code"]), (2, "usage"))


if __name__ == "__main__":
    unittest.main()
