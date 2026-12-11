"""Phase 2 task sessions: excluded workspace rules, roles, session locks, update/done/resume, lock_state, hooks."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import uuid

from cos_command import start, state, task
from .test_cos_project_task import NOW, Base


class Sessions(Base):
    def setUp(self):
        super().setUp()
        self.directory = self.make_project("alpha")
        self.tree = self.directory / "tasks" / "t1" / "worktrees" / "alpha"
        self.task_json = self.directory / "tasks" / "t1" / "task.json"
        self.json_call(task, ["new", "t1", "--project", "alpha", "--title", "One"])

    def plan(self, *argv, agent="claude", action="start", tid="t1"):
        return self.json_call(task, [action, tid, "--project", "alpha", "--agent", agent, "--print", *argv])

    def record(self) -> dict:
        return json.loads(self.task_json.read_text())


class RuleTests(Sessions):
    def setUp(self):
        super().setUp()
        self.top = self.workspace / "AGENTS.md"
        self.top.write_text("orchestrator\n")
        (self.directory / "AGENTS.md").write_text("project orchestrator\n")  # the template cos placed is replaced
        (self.directory / "CLAUDE.md").write_text("owner added\n")
        (self.directory / "tasks" / "t1" / "AGENTS.md").write_text("task folder\n")
        (self.tree / "AGENTS.md").write_text("repo rules\n")  # the repository's own rules are kept
        self.expected = [str(self.top), str(self.directory / "AGENTS.md"), str(self.directory / "CLAUDE.md"),
                         str(self.directory / "tasks" / "t1" / "AGENTS.md")]

    def test_claude_and_pi_exclude_the_files_above_the_worktree(self):
        claude = self.plan()
        self.assertEqual(claude["rules"]["excluded"], self.expected)
        self.assertEqual(claude["rules"]["method"], "claudeMdExcludes")
        settings = claude["argv"][claude["argv"].index("--settings") + 1]
        self.assertEqual(json.loads(settings), {"claudeMdExcludes": self.expected})
        self.assertNotIn(str(self.tree / "AGENTS.md"), settings)
        self.assertNotIn("COS_RULES_EXCLUDE", claude["env"])

        pi = self.plan(agent="pi")
        self.assertEqual(pi["rules"]["method"], "pi-extension")
        extension = pi["argv"][pi["argv"].index("-e") + 1]
        self.assertTrue(extension.endswith("cos-task-rules.ts") and Path(extension).is_file())
        self.assertLess(pi["argv"].index("-e"), pi["argv"].index("--"))
        self.assertEqual(json.loads(pi["env"]["COS_RULES_EXCLUDE"]), self.expected)

        for agent in ("codex", "antigravity"):
            with self.subTest(agent=agent):
                plan = self.plan(agent=agent)
                self.assertEqual(plan["rules"]["method"], "not_needed")
                self.assertFalse([part for part in plan["argv"][:-1] if "AGENTS.md" in part or part == "--settings"])
                self.assertNotIn("COS_RULES_EXCLUDE", plan["env"])

    def test_first_prompt_has_the_rules_line_and_task_rules(self):
        plain = self.plan()
        self.assertIn(f"{self.top}・{self.directory / 'AGENTS.md'}）はオーケストレーター用", plain["prompt"])
        self.assertEqual(plain["rules"]["task_rules"], [])
        (self.workspace / "AGENTS.task.md").write_text("safety\n")
        (self.directory / "AGENTS.task.md").write_text("project safety\n")
        plan = self.plan()
        rules = [str(self.workspace / "AGENTS.task.md"), str(self.directory / "AGENTS.task.md")]
        self.assertEqual(plan["rules"]["task_rules"], rules)
        self.assertIn(f"タスクのセッションの決まりとして {'・'.join(rules)} を読んで従う。", plan["prompt"])
        self.assertNotIn(rules[0], plan["rules"]["excluded"])

    def test_no_worktree_and_global_tasks_exclude_above_the_task_folder(self):
        self.json_call(task, ["new", "g1", "--global"])
        plan = self.json_call(task, ["start", "g1", "--global", "--agent", "claude", "--print"])
        self.assertEqual(plan["rules"]["excluded"], [str(self.top)])
        self.assertEqual(plan["env"]["COS_PROJECT"], "")
        self.top.unlink()
        plan = self.json_call(task, ["start", "g1", "--global", "--agent", "claude", "--print"])
        self.assertEqual((plan["rules"]["excluded"], plan["rules"]["method"]), ([], "none"))
        self.assertNotIn("--settings", plan["argv"])


class RoleAndLockTests(Sessions):
    def test_workers_run_side_by_side_and_lead_twice_exits_3(self):
        seen = {}

        def worker(name):
            def launch(command, cwd=None, env=None):
                seen[name] = dict(env)
                if name == "impl":
                    seen["inner"] = self.call(task, ["start", "t1", "--project", "alpha", "--agent", "codex",
                                                     "--role", "review", "--parent", "s1", "--json"],
                                              launch=worker("review"))
                if name == "review":
                    seen["show"] = self.json_call(task, ["show", "t1", "--project", "alpha"])
                    seen["lead"] = self.call(task, ["start", "t1", "--project", "alpha", "--agent", "claude", "--json"],
                                             launch=lambda *a, **k: self.fail("second lead"))
                return subprocess.CompletedProcess(command, 0)
            return launch

        def lead(command, cwd=None, env=None):
            seen["outer"] = self.call(task, ["start", "t1", "--project", "alpha", "--agent", "pi", "--role", "impl",
                                             "--parent", "s1", "--json"], launch=worker("impl"))
            return subprocess.CompletedProcess(command, 0)

        code, _, err = self.call(task, ["start", "t1", "--project", "alpha", "--agent", "claude"], launch=lead)
        self.assertEqual(code, 0, err)
        self.assertEqual((seen["outer"][0], seen["inner"][0]), (0, 0), seen["outer"][2] + seen["inner"][2])
        running = {entry["id"]: (entry["role"], entry["parent"], entry["running"]) for entry in seen["show"]["task"]["sessions"]}
        self.assertEqual(running, {"s1": ("lead", None, True), "s2": ("impl", "s1", True), "s3": ("review", "s1", True)})
        self.assertEqual(seen["lead"][0], 3)
        self.assertEqual(json.loads(seen["lead"][1])["error"]["code"], "locked")
        self.assertEqual({k: seen["impl"][k] for k in ("COS_TASK", "COS_PROJECT", "COS_SESSION", "COS_ROLE")},
                         {"COS_TASK": "t1", "COS_PROJECT": "alpha", "COS_SESSION": "s2", "COS_ROLE": "impl"})
        final = self.json_call(task, ["show", "t1", "--project", "alpha"])["task"]
        self.assertEqual([(s["id"], s["running"], s["exit"]) for s in final["sessions"]],
                         [("s1", False, 0), ("s2", False, 0), ("s3", False, 0)])
        self.assertNotIn("running", self.record()["sessions"][0])

    def test_session_that_ended_without_a_record_reads_not_running(self):
        self.json_call(task, ["start", "t1", "--project", "alpha", "--agent", "codex", "--role", "impl"],
                       launch=lambda command, **k: subprocess.CompletedProcess(command, 0))
        data = self.record()
        data["sessions"][0].update(ended_at=None, exit=None)  # as a closed tab leaves it
        self.task_json.write_text(json.dumps(data))
        (shown,) = self.json_call(task, ["show", "t1", "--project", "alpha"])["task"]["sessions"]
        self.assertEqual((shown["ended_at"], shown["running"]), (None, False))
        lock = state.lock_path(self.home, scope="session", project="alpha", task="t1", session="s1")
        self.assertEqual(lock.name, "task-alpha--t1.s1.lock")
        released = json.loads(lock.read_text())
        self.assertEqual((released["mode"], released["pid"], released["last_pid"]), ("session", None, os.getpid()))
        self.assertIn("released_at", released)

    def test_print_reports_lock_state_and_parent_must_exist(self):
        self.assertEqual(self.plan()["lock_state"], {"held": False})
        with state.ScopeLock(self.home, scope="task", project="alpha", task="t1", agent="claude", mode="lead"):
            held = self.plan()
            worker = self.plan("--role", "impl")
        self.assertEqual((held["lock_state"]["held"], held["lock_state"]["pid"], held["lock_state"]["agent"]),
                         (True, os.getpid(), "claude"))
        self.assertIsNone(worker["lock_state"])
        self.assertIn("claude", held["supported_agents"])
        missing = self.json_call(task, ["start", "t1", "--project", "alpha", "--agent", "claude", "--parent", "s9",
                                        "--print"], expect=2)
        self.assertEqual(missing["error"]["code"], "not_found")
        self.assertEqual(self.json_call(task, ["start", "t1", "--project", "alpha", "--agent", "claude",
                                               "--role", "Bad", "--print"], expect=2)["error"]["code"], "usage")

    def test_cos_start_print_reports_lock_state(self):
        (self.home / "config.toml").write_text('[default]\nagent = "claude"\n', encoding="utf-8")
        argv = ["--project", "alpha", "--print", "--json"]
        _, out, _ = self.call(start, argv, sessions=lambda: [])
        self.assertEqual(json.loads(out)["lock_state"], {"held": False})
        with state.ScopeLock(self.home, scope="project", project="alpha", agent="pi"):
            code, out, _ = self.call(start, argv, sessions=lambda: [])
        plan = json.loads(out)
        self.assertEqual((code, plan["ok"], plan["lock_state"]["held"], plan["lock_state"]["agent"]), (0, True, True, "pi"))
        released = json.loads(state.lock_path(self.home, scope="project", project="alpha").read_text())
        self.assertIsNone(released["pid"])

    def test_retry_of_is_recorded_and_chained(self):
        ok = lambda command, **k: subprocess.CompletedProcess(command, 0)
        self.json_call(task, ["start", "t1", "--project", "alpha", "--agent", "codex", "--role", "impl"], launch=ok)
        self.json_call(task, ["start", "t1", "--project", "alpha", "--agent", "pi", "--role", "impl", "--retry-of", "s1"],
                       launch=ok)
        self.json_call(task, ["start", "t1", "--project", "alpha", "--agent", "claude", "--role", "impl", "--retry-of", "s2"],
                       launch=ok)
        sessions = self.json_call(task, ["show", "t1", "--project", "alpha"])["task"]["sessions"]
        self.assertEqual([(s["retry_of"], s["retry_chain"], s["agent"]) for s in sessions],
                         [(None, 0, "codex"), ("s1", 1, "pi"), ("s2", 2, "claude")])
        self.assertEqual(self.json_call(task, ["start", "t1", "--project", "alpha", "--agent", "pi", "--retry-of", "s7",
                                               "--print"], expect=2)["error"]["code"], "not_found")


class HookWarningTests(Sessions):
    def test_missing_hook_warns_and_antigravity_is_not_a_warning(self):
        plan = self.plan(agent="pi")
        self.assertEqual(plan["warnings"], [{"code": "hook_missing", "agent": "pi", "hint": "cos hook install pi"}])
        self.assertEqual(self.plan(agent="antigravity")["warnings"], [])
        settings = self.root / ".claude" / "settings.json"
        settings.parent.mkdir()
        events = {name: [{"hooks": [{"type": "command", "command": "true # cos-memory-managed-hook-v1"}]}]
                  for name in ("SessionStart", "UserPromptSubmit", "PreCompact")}
        settings.write_text(json.dumps({"hooks": events}))
        self.assertEqual(self.plan(agent="claude")["warnings"], [])
        code, _, err = self.call(task, ["start", "t1", "--project", "alpha", "--agent", "codex", "--role", "x", "--print"])
        self.assertEqual(code, 0)
        self.assertIn("cos hook install codex", err)


class UpdateDoneTests(Sessions):
    def update(self, *argv, expect=0, action="update"):
        return self.json_call(task, [action, "t1", "--project", "alpha", *argv], expect=expect)

    def test_status_moves_and_same_values_change_nothing(self):
        self.assertEqual(self.update("--status", "waiting", expect=2)["error"]["code"], "usage")  # planned -> waiting
        self.assertEqual(self.update(expect=2)["error"]["code"], "usage")
        self.assertEqual(self.update("--status", "active")["task"]["status"], "active")
        self.assertEqual(self.update("--status", "waiting", "--note", "判断待ち")["task"]["status"], "waiting")
        before = self.task_json.read_bytes()
        again = self.update("--status", "waiting", "--note", "判断待ち")
        self.assertEqual(self.task_json.read_bytes(), before)
        self.assertIs(again["task"]["lead"]["running"], False)
        for bad in ("3/2", "a/b", "-1/2"):
            with self.subTest(progress=bad):
                self.assertEqual(self.update("--progress", bad, expect=2)["error"]["code"], "usage")
        report = self.directory / "tasks" / "t1" / "report.md"
        report.write_text("done\n")
        result = self.update("--progress", "2/5", "--report", str(report))["task"]
        self.assertEqual((result["progress"], result["report"]),
                         ({"done": 2, "total": 5, "note": "判断待ち"}, "report.md"))
        outside = self.root / "elsewhere.md"
        outside.write_text("x\n")
        self.assertEqual(self.update("--report", "elsewhere.md", expect=2)["error"]["code"], "usage")
        self.assertEqual(self.json_call(task, ["update", "t1", "--project", "alpha", "--report", "elsewhere.md"],
                                        cwd=self.root)["task"]["report"], str(outside))
        self.assertEqual(self.update("--status", "abandoned")["task"]["status"], "abandoned")
        self.assertEqual(self.update("--status", "active", expect=2)["error"]["code"], "usage")
        kinds = [e["kind"] for e in self.record()["events"]]
        self.assertEqual(kinds.count("note"), 1)
        self.assertEqual(kinds[-1], "status")

    def test_done_needs_active_and_refuses_a_running_lead(self):
        self.assertEqual(self.update(action="done", expect=2)["error"]["code"], "usage")  # planned
        self.update("--status", "active")
        with state.ScopeLock(self.home, scope="task", project="alpha", task="t1", agent="claude", mode="lead"):
            refused = self.update(action="done", expect=4)
            self.assertEqual(refused["error"]["code"], "conflict")
            forced = self.update("--force", "--note", "記録だけ", action="done")
        self.assertEqual(forced["task"]["status"], "done")
        self.assertTrue(self.record()["events"][-1]["forced"])
        before = self.task_json.read_bytes()
        self.assertEqual(self.update("--note", "もう一度", action="done")["task"]["status"], "done")
        self.assertEqual(self.task_json.read_bytes(), before)

    def test_task_and_writer_come_from_the_session_environment(self):
        self.env.update(COS_TASK="t1", COS_PROJECT="alpha", COS_SESSION="s2")
        result = self.json_call(task, ["update", "--status", "active"], cwd=self.root)
        self.assertEqual(result["task"]["events"][-1]["by"], "cos task update (s2)")
        self.assertEqual(self.json_call(task, ["show"], cwd=self.root)["task"]["id"], "t1")
        self.env.update(COS_TASK="", COS_PROJECT="")
        self.assertEqual(self.json_call(task, ["update", "--note", "x"], expect=2)["error"]["code"], "usage")


class ResumeTests(Sessions):
    def finish(self, *argv):
        seen = {}

        def launch(command, cwd=None, env=None):
            seen["argv"], seen["env"] = command, env
            return subprocess.CompletedProcess(command, 0)

        self.json_call(task, [*argv[:1], "t1", "--project", "alpha", *argv[1:]], launch=launch)
        return seen

    def test_claude_resumes_its_conversation_with_the_same_rules(self):
        (self.workspace / "AGENTS.md").write_text("orchestrator\n")
        first = self.finish("start", "--agent", "claude")
        (session,) = self.record()["sessions"]
        self.assertEqual(session["conversation_source"], "assigned")
        conversation = session["conversation_id"]
        uuid.UUID(conversation)
        self.assertEqual(first["argv"][first["argv"].index("--session-id") + 1], conversation)
        transcript = self.root / ".claude" / "projects" / "-encoded-cwd" / f"{conversation}.jsonl"
        transcript.parent.mkdir(parents=True)
        transcript.write_text("{}\n")  # what claude saves once the conversation has content
        again = self.finish("resume")
        argv = again["argv"]
        self.assertEqual(argv[argv.index("--resume") + 1], conversation)
        self.assertNotIn("--session-id", argv)
        self.assertIn("--settings", argv)
        task_dir = self.directory / "tasks" / "t1"
        self.assertEqual(argv[-1], "cos task resume でこの会話を再開した（前のセッション s1）。\n"
                                   f"次の報告は {task_dir / 'reports' / 's2-lead-1.md'}（cos task update --status waiting --report で記録）。")
        second = self.record()["sessions"][1]
        self.assertEqual((second["id"], second["conversation_id"], second["agent"]), ("s2", conversation, "claude"))
        self.assertEqual(self.record()["events"][-2]["resumed"], "s1")

    def test_a_continued_lead_gets_what_changed_and_a_new_request_in_full(self):
        (self.directory / "tasks" / "t1" / "brief.md").write_text("first request\n")
        self.finish("start", "--agent", "claude")
        conversation = self.record()["sessions"][0]["conversation_id"]
        transcript = self.root / ".claude" / "projects" / "-cwd" / f"{conversation}.jsonl"
        transcript.parent.mkdir(parents=True)
        transcript.write_text("{}\n")
        report = self.directory / "tasks" / "t1" / "reports" / "s1-lead-1.md"
        report.write_text("half done\n")
        self.json_call(task, ["update", "t1", "--project", "alpha", "--note", "OLD NOTE", "--report", str(report)])
        message = self.root / "back.md"
        message.write_text("SEND BACK: もう 1 点\n")
        plan = self.plan("--prompt-file", str(message), action="resume")
        self.assertTrue(plan["resume"]["conversation"])
        self.assertIn("新しい依頼:\nSEND BACK: もう 1 点", plan["prompt"])
        self.assertIn("reports/s2-lead-2.md（cos task update --status waiting --report で記録）", plan["prompt"])
        for absent in ("first request", "half done", "OLD NOTE", "brief.md", "上位フォルダの作業場所ルール",
                       "--progress", "書き直さず"):
            self.assertNotIn(absent, plan["prompt"])

    def test_resume_new_leaves_the_conversation_and_hands_over_the_work(self):
        (self.directory / "tasks" / "t1" / "brief.md").write_text("first request\n")
        self.finish("start", "--agent", "claude")
        conversation = self.record()["sessions"][0]["conversation_id"]
        transcript = self.root / ".claude" / "projects" / "-cwd" / f"{conversation}.jsonl"
        transcript.parent.mkdir(parents=True)
        transcript.write_text("{}\n")
        report = self.directory / "tasks" / "t1" / "reports" / "s1-lead-1.md"
        report.write_text("half done\n")
        self.json_call(task, ["update", "t1", "--project", "alpha", "--note", "途中", "--report", str(report)])
        self.json_call(task, ["done", "t1", "--project", "alpha"])
        argv = self.finish("resume", "--new")["argv"]
        second = self.record()["sessions"][1]
        self.assertEqual((argv[0], argv[argv.index("--session-id") + 1]), ("claude", second["conversation_id"]))
        self.assertNotEqual(second["conversation_id"], conversation)
        # A new conversation: where the request and the last report are, not their text again.
        task_dir = self.directory / "tasks" / "t1"
        for text in ("s1 の再開（会話は引き継いでいない）。", f"依頼: {task_dir / 'brief.md'}",
                     f"前の報告: {report}", "進捗のメモ: 途中"):
            self.assertIn(text, argv[-1])
        for absent in ("first request", "half done", "cos task update --progress", "上位フォルダの作業場所ルール",
                       "書き直さず", "直接編集しない"):
            self.assertNotIn(absent, argv[-1])
        self.assertIn("reports/s2-lead-2.md（cos task update --status waiting --report で記録）", argv[-1])

    def test_a_new_lead_conversation_names_the_earlier_sessions_added_request(self):
        task_dir = self.directory / "tasks" / "t1"
        (task_dir / "brief.md").write_text("first request\n")
        added, again = self.root / "added.md", self.root / "again.md"
        added.write_text("EARLIER ADDED\n")
        again.write_text("THIS TIME\n")
        self.finish("start", "--agent", "antigravity", "--prompt-file", str(added))  # s1, saved in briefs/
        prompt = self.plan("--prompt-file", str(again), action="resume", agent="antigravity")["prompt"]
        self.assertIn(f"依頼: {task_dir / 'brief.md'}", prompt)
        self.assertIn(f"以前のリードへの追加の依頼:\n- {task_dir / 'briefs' / 's1-lead.md'}", prompt)
        self.assertIn("新しい依頼:\nTHIS TIME", prompt)
        for absent in ("first request", "EARLIER ADDED"):
            self.assertNotIn(absent, prompt)
        self.assertEqual(self.record()["status"], "active")

    def test_a_conversation_that_was_never_saved_starts_a_new_one(self):
        self.finish("start", "--agent", "claude")
        recorded = self.record()["sessions"][0]["conversation_id"]
        plan = self.plan(action="resume")
        self.assertEqual((plan["resume"]["from"], plan["resume"]["conversation"]), ("s1", False))
        (missing,) = [w for w in plan["warnings"] if w["code"] == "conversation_missing"]
        self.assertEqual((missing["session"], missing["conversation_id"]), ("s1", recorded))
        self.assertEqual(plan["record"]["conversation_source"], "assigned")
        self.assertNotEqual(plan["record"]["conversation_id"], recorded)
        self.assertNotIn("--resume", plan["argv"])
        self.assertIn("s1 の再開（会話は引き継いでいない）。", plan["prompt"])
        seen = {}

        def launch(command, cwd=None, env=None):
            seen["argv"] = command
            return subprocess.CompletedProcess(command, 0)

        result = self.json_call(task, ["resume", "t1", "--project", "alpha"], launch=launch)
        self.assertEqual([w["code"] for w in result["warnings"] if w["code"] == "conversation_missing"],
                         ["conversation_missing"])
        second = self.record()["sessions"][1]
        self.assertEqual(seen["argv"][seen["argv"].index("--session-id") + 1], second["conversation_id"])
        self.assertNotEqual(second["conversation_id"], recorded)

    def test_codex_id_is_matched_from_its_session_log(self):
        codex = self.root / "codex-home"
        self.env["CODEX_HOME"] = str(codex)
        day = NOW.astimezone()
        logs = codex / "sessions" / f"{day:%Y}" / f"{day:%m}" / f"{day:%d}"
        logs.mkdir(parents=True)
        found = str(uuid.uuid4())

        def launch(command, cwd=None, env=None):
            for sid, place in ((str(uuid.uuid4()), self.root), (found, cwd)):
                meta = {"type": "session_meta", "payload": {"id": sid, "timestamp": NOW.isoformat(), "cwd": str(place)}}
                (logs / f"rollout-{sid}.jsonl").write_text(json.dumps(meta) + "\n")
            return subprocess.CompletedProcess(command, 0)

        self.json_call(task, ["start", "t1", "--project", "alpha", "--agent", "codex"], launch=launch)
        (session,) = self.record()["sessions"]
        self.assertEqual((session["conversation_id"], session["conversation_source"]), (found, "matched"))
        argv = self.finish("resume")["argv"]
        self.assertEqual(argv[:3], ["codex", "resume", found])

    def test_without_a_conversation_resume_starts_new_with_the_report(self):
        self.finish("start", "--agent", "antigravity")
        self.assertIsNone(self.record()["sessions"][0]["conversation_id"])
        report = self.directory / "tasks" / "t1" / "reports" / "s1-lead-1.md"
        report.write_text("half done\n")
        self.json_call(task, ["update", "t1", "--project", "alpha", "--status", "waiting", "--note", "途中",
                              "--report", str(report)])
        plan = self.plan(action="resume", agent="antigravity")
        self.assertEqual((plan["resume"]["from"], plan["resume"]["conversation"]), ("s1", False))
        self.assertIn("s1 の再開（会話は引き継いでいない）。", plan["prompt"])
        self.assertIn("進捗のメモ: 途中", plan["prompt"])
        self.assertIn(f"前の報告: {report}", plan["prompt"])
        self.assertNotIn("half done", plan["prompt"])
        self.assertIn("reports/s2-lead-2.md", plan["prompt"])  # numbering goes on after a resume
        argv = self.finish("resume")["argv"]
        self.assertEqual(argv[0], "agy")
        self.assertEqual(self.record()["status"], "active")
        with state.ScopeLock(self.home, scope="task", project="alpha", task="t1", agent="claude", mode="lead"):
            self.json_call(task, ["resume", "t1", "--project", "alpha"], expect=3,
                           launch=lambda *a, **k: self.fail("resumed while locked"))

    def test_a_worker_gets_its_own_brief_and_its_report_leaves_the_leads(self):
        task_dir = self.directory / "tasks" / "t1"
        (task_dir / "brief.md").write_text("WHOLE TASK\n")
        assignment = self.root / "assignment.md"
        assignment.write_text("ONLY THE PARSER\n")
        reports, prompts = task_dir / "reports", {}

        def reporting(name):
            def launch(command, cwd=None, env=None):
                prompts[name] = command[-1]
                (reports / name).write_text(name)
                outer, self.env = self.env, {**self.env, **env}
                try:
                    result = self.json_call(task, ["update", "--report", str(reports / name)])
                finally:
                    self.env = outer
                self.assertEqual(Path(result["next_report"]).name, name.replace("-1.md", "-2.md"))
                return subprocess.CompletedProcess(command, 0)
            return launch

        self.json_call(task, ["start", "t1", "--project", "alpha", "--agent", "claude"], launch=reporting("s1-lead-1.md"))
        self.json_call(task, ["start", "t1", "--project", "alpha", "--agent", "claude", "--role", "impl",
                              "--prompt-file", str(assignment)], launch=reporting("s2-impl-1.md"))
        record = self.record()
        self.assertEqual(record["report"], "reports/s1-lead-1.md")
        self.assertEqual([entry["report"] for entry in record["sessions"]], ["reports/s1-lead-1.md", "reports/s2-impl-1.md"])
        self.assertEqual([entry["session"] for entry in record["events"] if entry["kind"] == "report"], ["s1", "s2"])
        self.assertEqual((task_dir / record["sessions"][1]["brief"]).read_text(), "ONLY THE PARSER\n")
        for name, inside, outside in (("s1-lead-1.md", "WHOLE TASK", "担当の依頼"), ("s2-impl-1.md", "ONLY THE PARSER", "WHOLE TASK")):
            self.assertIn(f"--report {reports / name}", prompts[name])
            self.assertIn(inside, prompts[name])
            self.assertNotIn(outside, prompts[name])
        self.assertIn("--status waiting", prompts["s1-lead-1.md"])  # only the lead waits for the orchestrator
        worker = prompts["s2-impl-1.md"]
        self.assertNotIn("--status", worker)
        self.assertIn('--note "判断待ち: …"', worker)
        # Its own assignment, where to work and how to report: not the task's brief, the worktrees, the progress
        # boilerplate or the workspace-rules notice.
        for absent in ("brief.md", "worktree:", "--progress", "上位フォルダの作業場所ルール"):
            self.assertNotIn(absent, worker)
        self.assertTrue(worker.startswith("このセッションは プロジェクト"))
        self.assertIn("のワーカー（impl）。担当の依頼だけを行う。", worker)
        self.assertIn(f"担当の依頼（{task_dir / 'briefs' / 's2-impl.md'}）:\nONLY THE PARSER", worker)
        unassigned = self.plan("--role", "review")["prompt"]  # no assignment: never the task's brief instead
        self.assertNotIn("WHOLE TASK", unassigned)
        self.assertIn("担当の依頼は渡されていない。", unassigned)

    def test_a_worker_keeps_its_own_brief_on_resume_and_retry(self):
        task_dir = self.directory / "tasks" / "t1"
        (task_dir / "brief.md").write_text("WHOLE TASK\n")
        assignment, more, rest = (self.root / name for name in ("a.md", "more.md", "rest.md"))
        assignment.write_text("ONLY THE PARSER\n")
        more.write_text("ALSO THE TESTS\n")
        rest.write_text("WHAT IS LEFT\n")
        self.finish("start", "--agent", "antigravity", "--role", "impl", "--prompt-file", str(assignment))
        report = task_dir / "reports" / "s1-impl-1.md"
        report.write_text("HALF OF IT\n")
        self.env.update(COS_TASK="t1", COS_PROJECT="alpha", COS_SESSION="s1")
        self.json_call(task, ["update", "--report", str(report), "--note", "LEAD NOTE"])
        for key in ("COS_TASK", "COS_PROJECT", "COS_SESSION"):
            self.env.pop(key)

        # A new conversation (antigravity keeps none): its own saved assignment and the earlier report, by path.
        resumed = self.plan("--role", "impl", action="resume", agent="antigravity")
        self.assertFalse(resumed["resume"]["conversation"])
        self.assertIn(f"s1 の再開（会話は引き継いでいない）。前の報告: {report}", resumed["prompt"])
        self.assertNotIn("書き直さず", resumed["prompt"])
        self.assertIn('--note "判断待ち: …"', resumed["prompt"])
        self.assertIn(f"担当の依頼は {task_dir / 'briefs' / 's1-impl.md'} にある（読んでから進める）。", resumed["prompt"])
        for absent in ("ONLY THE PARSER", "HALF OF IT", "LEAD NOTE", "WHOLE TASK", "brief.md"):
            self.assertNotIn(absent, resumed["prompt"])
        # A new --prompt-file: its text in full, the saved assignment by path; the brief keeps both.
        added = self.plan("--role", "impl", "--prompt-file", str(more), action="resume", agent="antigravity")["prompt"]
        self.assertIn(f"これまでの担当の依頼: {task_dir / 'briefs' / 's1-impl.md'}", added)
        self.assertIn(f"新しい依頼（{task_dir / 'briefs' / 's2-impl.md'}）:\nALSO THE TESTS", added)
        self.assertNotIn("ONLY THE PARSER", added)
        self.finish("resume", "--role", "impl", "--agent", "antigravity", "--prompt-file", str(more))
        s2 = self.record()["sessions"][1]
        self.assertEqual((task_dir / s2["brief"]).read_text(), "ONLY THE PARSER\n\n## 追加の依頼\n\nALSO THE TESTS\n")

        # A retry without a new assignment goes on with the saved one (by path), and keeps it for the next session.
        retried = self.plan("--role", "impl", "--retry-of", "s2")
        self.assertIn("s2 の再試行。", retried["prompt"])
        self.assertIn(f"担当の依頼は {task_dir / s2['brief']} にある（読んでから進める）。", retried["prompt"])
        self.assertNotIn("ONLY THE PARSER", retried["prompt"])
        self.assertEqual(retried["record"]["brief"], "briefs/s3-impl.md")
        # With one, that is the assignment in full and the earlier one is named by path.
        replaced = self.plan("--role", "impl", "--retry-of", "s2", "--prompt-file", str(rest))
        self.assertIn(f"これまでの担当の依頼: {task_dir / s2['brief']}", replaced["prompt"])
        self.assertIn("WHAT IS LEFT", replaced["prompt"])
        self.assertNotIn("ONLY THE PARSER", replaced["prompt"])

    def test_a_continued_worker_conversation_gets_only_what_is_new(self):
        assignment, more = self.root / "a.md", self.root / "more.md"
        assignment.write_text("ONLY THE PARSER\n")
        more.write_text("ALSO THE TESTS\n")
        self.finish("start", "--agent", "claude", "--role", "impl", "--prompt-file", str(assignment))
        conversation = self.record()["sessions"][0]["conversation_id"]
        transcript = self.root / ".claude" / "projects" / "-cwd" / f"{conversation}.jsonl"
        transcript.parent.mkdir(parents=True)
        transcript.write_text("{}\n")
        plain = self.plan("--role", "impl", action="resume")
        self.assertTrue(plain["resume"]["conversation"])
        self.assertTrue(plain["prompt"].startswith("cos task resume でこの会話を再開した"))
        self.assertNotIn("ONLY THE PARSER", plain["prompt"])
        self.assertEqual(plain["record"]["brief"], "briefs/s2-impl.md")  # kept for a later new conversation
        added = self.plan("--role", "impl", "--prompt-file", str(more), action="resume")["prompt"]
        self.assertIn("追加の依頼", added)
        self.assertIn("ALSO THE TESTS", added)
        self.assertNotIn("ONLY THE PARSER", added)

    def test_a_continued_worker_conversation_gets_a_first_assignment_in_full(self):
        assignment = self.root / "a.md"
        assignment.write_text("FIRST ASSIGNMENT\n")
        self.finish("start", "--agent", "claude", "--role", "impl")  # started without one
        self.assertIsNone(self.record()["sessions"][0]["brief"])
        conversation = self.record()["sessions"][0]["conversation_id"]
        transcript = self.root / ".claude" / "projects" / "-cwd" / f"{conversation}.jsonl"
        transcript.parent.mkdir(parents=True)
        transcript.write_text("{}\n")
        plan = self.plan("--role", "impl", "--prompt-file", str(assignment), action="resume")
        self.assertTrue(plan["resume"]["conversation"])
        task_dir = self.directory / "tasks" / "t1"
        self.assertIn(f"担当の依頼（{task_dir / 'briefs' / 's2-impl.md'}）:\nFIRST ASSIGNMENT", plan["prompt"])
        self.assertNotIn("追加の依頼", plan["prompt"])
        self.finish("resume", "--role", "impl", "--prompt-file", str(assignment))
        self.assertEqual((task_dir / self.record()["sessions"][1]["brief"]).read_text(), "FIRST ASSIGNMENT\n")

    def test_a_retry_carries_over_only_the_same_worker_roles_assignment(self):
        lead_extra, impl, new = (self.root / name for name in ("lead.md", "impl.md", "new.md"))
        lead_extra.write_text("LEAD ONLY\n")
        impl.write_text("IMPL WORK\n")
        new.write_text("NEW WORK\n")
        self.finish("start", "--agent", "claude", "--prompt-file", str(lead_extra))  # s1 lead, its brief saved
        self.finish("start", "--agent", "claude", "--role", "impl", "--prompt-file", str(impl))  # s2 impl
        self.assertEqual(self.record()["sessions"][0]["brief"], "briefs/s1-lead.md")
        # Never the lead's or another role's: nothing is carried over, and nothing of it is named.
        for role, retried in (("impl", "s1"), ("review", "s2")):
            with self.subTest(role=role, retried=retried):
                plan = self.plan("--role", role, "--retry-of", retried)
                for absent in ("LEAD ONLY", "IMPL WORK", "briefs/s1-lead.md", "briefs/s2-impl.md"):
                    self.assertNotIn(absent, plan["prompt"])
                self.assertIn("担当の依頼は渡されていない。", plan["prompt"])
                self.assertIsNone(plan["record"]["brief"])
        # A numbered role of the same worker (Herdr's --new: impl-2) carries it over.
        numbered = self.plan("--role", "impl-2", "--retry-of", "s2")
        self.assertIn(f"担当の依頼は {self.directory / 'tasks' / 't1' / 'briefs' / 's2-impl.md'} にある", numbered["prompt"])
        self.assertNotIn("IMPL WORK", numbered["prompt"])
        # A new assignment comes first.
        renewed = self.plan("--role", "impl-2", "--retry-of", "s2", "--prompt-file", str(new))
        self.assertIn("NEW WORK", renewed["prompt"])
        self.assertNotIn("IMPL WORK", renewed["prompt"])
        lead = self.plan("--role", "impl", "--retry-of", "s1", "--prompt-file", str(new))["prompt"]
        self.assertIn("NEW WORK", lead)
        self.assertNotIn("LEAD ONLY", lead)

    def test_a_new_lead_conversation_names_every_earlier_lead_request_once(self):
        task_dir = self.directory / "tasks" / "t1"
        files = {name: self.root / f"{name}.md" for name in ("one", "two", "work", "now")}
        for name, path in files.items():
            path.write_text(f"BODY {name}\n")
        self.finish("start", "--agent", "antigravity", "--prompt-file", str(files["one"]))  # s1 lead
        self.finish("start", "--agent", "antigravity", "--role", "impl", "--prompt-file", str(files["work"]))  # s2
        self.finish("resume", "--agent", "antigravity", "--prompt-file", str(files["two"]))  # s3 lead
        self.finish("resume", "--agent", "antigravity")  # s4 lead: carries nothing new
        def listed(prompt):
            lines = prompt.splitlines()
            start = lines.index("以前のリードへの追加の依頼:")
            return [line for line in lines[start + 1:] if line.startswith("- ")]

        prompt = self.plan("--prompt-file", str(files["now"]), action="resume", agent="antigravity")["prompt"]
        self.assertEqual(listed(prompt), [f"- {task_dir / 'briefs' / name}" for name in ("s1-lead.md", "s3-lead.md")])
        self.assertIn("新しい依頼:\nBODY now", prompt)
        for absent in ("BODY one", "BODY two", "BODY work", "s2-impl.md"):
            self.assertNotIn(absent, prompt)
        (task_dir / "briefs" / "s1-lead.md").unlink()  # gone: not named
        prompt = self.plan(action="resume", agent="antigravity")["prompt"]
        self.assertEqual(listed(prompt), [f"- {task_dir / 'briefs' / 's3-lead.md'}"])

    def test_guide_file_on_new_reaches_only_a_new_conversation_and_guide_file_always(self):
        entry, guide = self.root / "entry.md", self.root / "guide.md"
        entry.write_text("ENTRY LINE\n")
        guide.write_text("HOST GUIDE\n")
        self.finish("start", "--agent", "claude")
        conversation = self.record()["sessions"][0]["conversation_id"]
        transcript = self.root / ".claude" / "projects" / "-cwd" / f"{conversation}.jsonl"
        transcript.parent.mkdir(parents=True)
        transcript.write_text("{}\n")
        continued = self.plan("--guide-file-on-new", str(entry), action="resume")
        self.assertTrue(continued["resume"]["conversation"])
        self.assertNotIn("ENTRY LINE", continued["prompt"])
        self.assertNotIn("以前のリード", continued["prompt"])
        # An explicit --guide-file keeps its contract: added on a continued resume too.
        both = self.plan("--guide-file", str(guide), "--guide-file-on-new", str(entry), action="resume")["prompt"]
        self.assertTrue(both.endswith("HOST GUIDE"))
        self.assertNotIn("ENTRY LINE", both)
        for argv in (("--new",), ("--agent", "codex")):  # --new, another agent: a new conversation
            with self.subTest(argv=argv):
                fresh = self.json_call(task, ["resume", "t1", "--project", "alpha", "--agent", "claude", "--print",
                                              "--guide-file", str(guide), "--guide-file-on-new", str(entry), *argv])
                self.assertFalse(fresh["resume"]["conversation"])
                self.assertTrue(fresh["prompt"].endswith("HOST GUIDE\n\nENTRY LINE"))
        # A conversation gone between the check and the launch: the launch decides.
        transcript.unlink()
        gone = self.plan("--guide-file-on-new", str(entry), action="resume")
        self.assertFalse(gone["resume"]["conversation"])
        self.assertTrue(gone["prompt"].endswith("ENTRY LINE"))
        # start has no such option.
        self.assertEqual(self.json_call(task, ["start", "t1", "--project", "alpha", "--guide-file-on-new", str(entry),
                                               "--print"], expect=2)["error"]["code"], "usage")

    def test_a_guide_file_is_added_to_the_prompt_only_when_given_and_is_no_brief(self):
        (self.directory / "tasks" / "t1" / "brief.md").write_text("WHOLE TASK\n")
        guide = self.root / "guide.md"
        guide.write_text("HOST GUIDE\n")
        for action, role in (("start", "lead"), ("start", "impl"), ("resume", "lead")):
            with self.subTest(action=action, role=role):
                self.assertNotIn("HOST GUIDE", self.plan("--role", role, action=action)["prompt"])
                plan = self.plan("--role", role, "--guide-file", str(guide), action=action)
                self.assertTrue(plan["prompt"].endswith("HOST GUIDE"))
                self.assertEqual("WHOLE TASK" in plan["prompt"], role == "lead")
                self.assertIsNone(plan["record"]["brief"])


if __name__ == "__main__":
    import unittest
    unittest.main()
