"""discover：AT-01・02（Codex・Claude Code のサンプルが同じスキーマで登録 許可 project に一致しない cwd は隔離）と §7.1・§7.5。"""

import json
import unittest
from unittest import mock

import helpers
from cos_memory import util, project_access
from helpers import PROJECT_A, PROJECT_B, synth

OTHER = "/home/user/other"


class RegistrationTest(helpers.CompanionCase):
    def test_codex_and_claude_code_samples_are_registered_with_the_same_schema(self):
        self.init()
        codex = self.stage_codex("codex_basic.jsonl")
        claude = self.stage_claude("claude_basic.jsonl")
        out = self.ok("discover")
        self.assertIn("found=2", out)
        self.assertIn("resolved=2", out)

        sources = {r["agent_kind"]: r for r in self.q("SELECT * FROM log_sources")}
        self.assertEqual(set(sources), {"codex", "claude_code"})
        self.assertEqual(sources["codex"]["path"], str(codex))
        self.assertEqual(sources["claude_code"]["path"], str(claude))
        self.assertEqual(sources["codex"]["source_id"], util.make_source_id("codex", str(codex)))
        for row in sources.values():
            self.assertEqual(row["availability"], "active")
            self.assertTrue(row["session_id"].startswith("sess:"))
        self.assertEqual(sources["codex"]["format_version"], "0.169.0")
        self.assertEqual(sources["claude_code"]["format_version"], "2.1.311")

        sessions = {r["agent_kind"]: r for r in self.q("SELECT * FROM sessions")}
        self.assertEqual(set(sessions), {"codex", "claude_code"})
        for kind, row in sessions.items():
            self.assertEqual(row["project_id"], "proj-a")
            self.assertEqual(row["cwd"], PROJECT_A)
            self.assertEqual(row["status"], "active")
            self.assertTrue(row["first_seen_at"] and row["last_seen_at"])
            self.assertIsNone(row["herdr_pane_id"])
            self.assertEqual(row["session_id"], util.make_session_id(kind, row["native_session_id"]))
        self.assertEqual(sessions["codex"]["native_session_id"], synth.fake_uuid("codex:basic"))
        self.assertEqual(sessions["claude_code"]["native_session_id"], synth.fake_uuid("claude:basic"))

    def test_projects_table_is_synced_from_the_config(self):
        self.init({"proj-a": [PROJECT_A + "/"], "proj-b": [PROJECT_B]})
        self.ok("discover")
        rows = {r["project_id"]: r for r in self.q("SELECT * FROM projects")}
        self.assertEqual(json.loads(rows["proj-a"]["paths_json"]), [PROJECT_A])    # 正規化済み
        self.assertEqual(rows["proj-b"]["scope"], "project")

    def test_only_jsonl_files_are_enumerated(self):
        self.init()
        self.stage_claude("claude_basic.jsonl")
        session = synth.fake_uuid("claude:basic")
        project_dir = self.claude_root / helpers.encode_cwd(PROJECT_A)
        (project_dir / "memory").mkdir()
        (project_dir / "memory" / "notes.md").write_text("x")
        (project_dir / "bridge-pointer.json").write_text("{}")
        (project_dir / session / "tool-results").mkdir(parents=True)
        (project_dir / session / "tool-results" / "big.txt").write_text("x")
        (project_dir / session / "subagents").mkdir(parents=True, exist_ok=True)
        (project_dir / session / "subagents" / "agent-abc.meta.json").write_text("{}")
        (project_dir / session / "custom-title.json").write_text("{}")
        self.stage_codex("codex_small.jsonl")
        (self.codex_root / "session_index.jsonl").write_text("{}\n")
        self.ok("discover")
        paths = {r["path"] for r in self.q("SELECT path FROM log_sources")}
        self.assertEqual(len(paths), 2)
        self.assertTrue(all(p.endswith(".jsonl") for p in paths))
        self.assertFalse(any("session_index" in p or "meta.json" in p or "tool-results" in p for p in paths))

    def test_subagent_file_joins_the_parent_session(self):
        self.init()
        self.stage_claude("claude_basic.jsonl")
        sub = self.stage_claude("claude_subagent.jsonl", subagent="abc123")
        self.assertIn("subagents", str(sub))
        self.ok("discover")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM sessions"), 1)
        rows = self.q("SELECT session_id, availability FROM log_sources")
        self.assertEqual(len(rows), 2)
        self.assertEqual(len({r["session_id"] for r in rows}), 1)
        self.assertTrue(all(r["availability"] == "active" for r in rows))

    def test_discover_is_idempotent(self):
        self.init()
        self.stage_codex("codex_basic.jsonl")
        self.stage_claude("claude_basic.jsonl")
        self.ok("discover")
        columns = "session_id, agent_kind, native_session_id, project_id, cwd, status, herdr_pane_id, first_seen_at"
        before = [tuple(r) for r in self.q(f"SELECT {columns} FROM sessions ORDER BY session_id")]
        out = self.ok("discover")
        self.assertIn("new=0", out)
        self.assertEqual([tuple(r) for r in self.q(f"SELECT {columns} FROM sessions ORDER BY session_id")], before)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM log_sources"), 2)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM quarantine"), 0)

    def test_disabled_source_is_not_enumerated(self):
        self.init(codex=False)
        self.stage_codex("codex_basic.jsonl")
        self.stage_claude("claude_basic.jsonl")
        self.ok("discover")
        self.assertEqual([r["agent_kind"] for r in self.q("SELECT agent_kind FROM log_sources")], ["claude_code"])

    def test_missing_root_directories_are_not_an_error(self):
        self.init()
        out = self.ok("discover")
        self.assertIn("found=0", out)


class UnresolvedProjectTest(helpers.CompanionCase):
    def stage_other_codex(self):
        return self.stage_codex("codex_basic.jsonl", replace={PROJECT_A: OTHER})

    def test_non_git_root_unknown_full_project_uses_normalized_cwd(self):
        self.init()
        self.stage_other_codex()
        project_access.set_access(self.home / "config.toml", "full")
        with mock.patch("cos_memory.config.subprocess.run", return_value=mock.Mock(returncode=1, stdout="")):
            out = self.ok("discover")
        self.assertIn("resolved=1", out)
        row = self.q("SELECT s.project_id, p.paths_json FROM sessions s JOIN projects p USING(project_id)")[0]
        self.assertTrue(row["project_id"].startswith("project-"))
        self.assertEqual(json.loads(row["paths_json"]), [OTHER])
        self.assertEqual(self.q("SELECT availability FROM log_sources")[0][0], "active")

    def test_full_access_rescans_quarantine_and_imports_with_stable_project(self):
        self.init()
        self.stage_other_codex()
        self.ok("discover")
        project_access.set_access(self.home / "config.toml", "full")
        with mock.patch("cos_memory.config.subprocess.run", return_value=mock.Mock(returncode=0, stdout="/stable/repo\n")):
            out = self.ok("discover")
        self.assertIn("resolved=1", out)
        self.assertIn("隔離中のソース（unresolved_project）: 0", self.ok("status"))
        project_id = self.scalar("SELECT project_id FROM sessions")
        self.assertEqual(project_id, "project-" + util.sha256_hex("/stable/repo")[:16])
        self.assertEqual(json.loads(self.scalar("SELECT paths_json FROM projects WHERE project_id=?", project_id)), ["/stable/repo"])

    def test_source_outside_every_allowed_project_is_quarantined_and_not_ingested(self):
        self.init()
        path = self.stage_other_codex()
        out = self.ok("discover")
        self.assertIn("unresolved=1", out)
        source = self.q("SELECT * FROM log_sources")[0]
        self.assertEqual(source["availability"], "quarantined")
        self.assertIsNone(source["session_id"])
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM sessions"), 0)

        q = self.q("SELECT * FROM quarantine")[0]
        self.assertEqual(q["reason"], "unresolved_project")
        self.assertEqual(q["source_id"], source["source_id"])
        self.assertIsNone(q["generation"])
        self.assertIsNone(q["byte_start"])
        self.assertIsNone(q["resolved_at"])
        self.assertEqual(q["item_key"], util.make_item_key(source["source_id"], None, None, None, "unresolved_project"))
        self.assertGreater(q["byte_end"], 0)                      # 走査した位置
        meta = json.loads(q["safe_meta"])
        self.assertEqual(set(meta), {"records", "cwd_kinds", "native_session_id"})
        self.assertGreaterEqual(meta["records"], 1)
        self.assertEqual(meta["cwd_kinds"], 1)
        self.assertNotIn("/home", q["safe_meta"])                  # パスは入れない
        self.assertNotIn(str(path), q["safe_meta"])

        out = self.ok("ingest")
        self.assertIn("sources=0", out)                            # 取り込まない
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM events"), 0)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM watermarks"), 0)

    def test_fixing_the_config_resolves_the_quarantine_and_marks_resolved_at(self):
        self.init()
        self.stage_other_codex()
        self.ok("discover")
        self.write_config({"proj-a": [PROJECT_A], "proj-other": [OTHER]})
        out = self.ok("discover")
        self.assertIn("resolved=1", out)
        q = self.q("SELECT * FROM quarantine")[0]
        self.assertIsNotNone(q["resolved_at"])                     # 解消の記録（status は未解消だけを数える）
        self.assertEqual(self.q("SELECT availability FROM log_sources")[0]["availability"], "active")
        session = self.q("SELECT * FROM sessions")[0]
        self.assertEqual((session["project_id"], session["cwd"]), ("proj-other", OTHER))
        self.assertIn("隔離中のソース（unresolved_project）: 0", self.ok("status"))
        self.ok("ingest")
        self.assertGreater(self.scalar("SELECT COUNT(*) FROM events"), 0)

    def test_sibling_directory_is_not_inside_the_project(self):
        self.init({"p": ["/p"]})
        self.stage_codex("codex_small.jsonl", replace={PROJECT_A: "/p-x"})           # /p と /p-x
        self.stage_claude("claude_basic.jsonl", replace={PROJECT_A: "/p/sub"})       # /p の配下
        out = self.ok("discover")
        self.assertIn("resolved=1", out)
        self.assertIn("unresolved=1", out)
        by_kind = {r["agent_kind"]: r["availability"] for r in self.q("SELECT agent_kind, availability FROM log_sources")}
        self.assertEqual(by_kind, {"codex": "quarantined", "claude_code": "active"})

    def _nocwd_log(self):
        log = synth.ClaudeLog("nocwd")
        log.human("cwd がありません")
        for row in log.rows:
            row.pop("cwd")
        return log.bytes()

    def test_record_without_cwd_is_unresolved_when_registered_only(self):
        self.init()
        self.stage_claude(self._nocwd_log())
        out = self.ok("discover")
        self.assertIn("cwd_missing=1", out)
        self.assertEqual(self.q("SELECT reason FROM quarantine")[0]["reason"], "unresolved_project")
        meta = json.loads(self.q("SELECT safe_meta FROM quarantine")[0]["safe_meta"])
        self.assertEqual(meta["cwd_kinds"], 0)

    def test_record_without_cwd_gets_stable_log_project_in_full_access(self):
        self.init()
        self.stage_claude(self._nocwd_log())
        project_access.set_access(self.home / "config.toml", "full")
        out = self.ok("discover")
        self.assertIn("resolved=1", out)
        row = self.q("SELECT project_id, cwd FROM sessions")[0]
        self.assertTrue(row["project_id"].startswith("log-"))
        self.assertIsNone(row["cwd"])
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM quarantine WHERE resolved_at IS NULL"), 0)
        self.ok("discover")
        self.assertEqual(self.q("SELECT project_id FROM sessions")[0][0], row["project_id"])

    def test_file_uri_cwd_is_matched_after_percent_decoding(self):
        self.init({"p": ["/work/my dir"]})
        log = synth.CodexLog("uri", cwd="/nowhere")
        log.session_meta()
        log.command_execution(0, cwd="/work/my dir/sub")
        log.rows[-1]["payload"]["item"]["cwd"] = "file:///work/my%20dir/sub"
        self.stage_codex(log.bytes())
        self.ok("discover")
        session = self.q("SELECT project_id, cwd FROM sessions")[0]
        self.assertEqual((session["project_id"], session["cwd"]), ("p", "/work/my dir/sub"))

    def test_rescan_resumes_after_the_previous_position_and_restarts_when_projects_change(self):
        self.init()
        log = synth.ClaudeLog("resume", cwd=OTHER)
        log.human("一つ目")
        log.human("二つ目")
        path = self.stage_claude(log.bytes(), cwd=OTHER)
        self.ok("discover")
        first = self.q("SELECT byte_end, safe_meta FROM quarantine")[0]
        self.assertEqual(first["byte_end"], path.stat().st_size)
        self.assertEqual(json.loads(first["safe_meta"])["records"], 2)

        more = synth.ClaudeLog("resume", cwd=OTHER)
        more.rows = log.rows
        more.human("三つ目")
        more.human("四つ目")
        with open(path, "ab") as fh:
            fh.write(synth.to_bytes(more.rows[2:]))
        self.ok("discover")
        second = self.q("SELECT byte_end, safe_meta FROM quarantine")[0]
        self.assertEqual(second["byte_end"], path.stat().st_size)
        self.assertEqual(json.loads(second["safe_meta"])["records"], 4)     # 前回より後ろだけを走査し 件数は累計
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM quarantine"), 1)  # 同じ項目を再投入しない

        self.write_config({"proj-a": [PROJECT_A], "proj-b": [PROJECT_B]})   # projects が変わった → 先頭から
        self.ok("discover")
        third = self.q("SELECT byte_end, safe_meta FROM quarantine")[0]
        self.assertEqual(json.loads(third["safe_meta"])["records"], 4)      # 累計ではなく先頭からの 4 件
        self.assertEqual(third["byte_end"], path.stat().st_size)

    def test_partial_last_line_is_not_scanned(self):
        self.init()
        log = synth.ClaudeLog("partialscan", cwd=OTHER)
        log.human("完全な行")
        data = log.bytes() + b'{"type":"user","cwd":"' + PROJECT_A.encode()        # 書きかけ（改行なし）
        path = self.stage_claude(data, cwd=OTHER)
        self.ok("discover")
        q = self.q("SELECT byte_end FROM quarantine")[0]
        self.assertEqual(q["byte_end"], len(log.bytes()))
        self.assertLess(q["byte_end"], path.stat().st_size)

    def test_broken_lines_are_skipped_while_scanning(self):
        self.init()
        log = synth.ClaudeLog("brokenscan")
        log.raw("{ this is not json")
        log.human("後ろの行で解決できる")
        self.stage_claude(log.bytes())
        self.ok("discover")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM sessions"), 1)


class NativeSessionIdTest(helpers.CompanionCase):
    def test_id_falls_back_to_the_file_name_uuid(self):
        self.init()
        uid = "0192a3b4-c5d6-7e8f-9012-3456789abcde"
        log = synth.ClaudeLog("noid")
        log.human("sessionId がありません")
        for row in log.rows:
            row.pop("sessionId")
        self.stage_claude(log.bytes(), session=uid)
        codex = synth.CodexLog("noid")
        codex.session_meta()
        codex.rows[0]["payload"].pop("id")
        codex.task_started()
        codex_uid = "11111111-2222-3333-4444-555555555555"
        self.stage_codex(codex.bytes(), session=codex_uid)
        self.ok("discover")
        got = {r["agent_kind"]: r["native_session_id"] for r in self.q("SELECT agent_kind, native_session_id FROM sessions")}
        self.assertEqual(got, {"claude_code": uid, "codex": codex_uid})

    def test_subagent_id_falls_back_to_the_parent_directory_name(self):
        self.init()
        uid = "0192a3b4-c5d6-7e8f-9012-3456789abcde"
        log = synth.ClaudeLog("subnoid", sidechain=True)
        log.assistant_text("x")
        for row in log.rows:
            row.pop("sessionId")
        self.stage_claude(log.bytes(), session=uid, subagent="beef01")
        self.ok("discover")
        self.assertEqual(self.q("SELECT native_session_id FROM sessions")[0][0], uid)

    def test_first_record_with_a_value_wins_over_the_file_name(self):
        self.init()
        log = synth.ClaudeLog("recordid")
        log.human("x")
        self.stage_claude(log.bytes(), session="99999999-9999-9999-9999-999999999999")
        self.ok("discover")
        self.assertEqual(self.q("SELECT native_session_id FROM sessions")[0][0], synth.fake_uuid("claude:recordid"))

    def test_no_id_anywhere_is_quarantined_as_unknown_format(self):
        self.init()
        log = synth.ClaudeLog("hopeless")
        log.human("ID がどこにもありません")
        for row in log.rows:
            row.pop("sessionId")
        path = self.stage_claude(log.bytes(), name="not-a-uuid.jsonl")
        out = self.ok("discover")
        self.assertIn("no_id=1", out)
        q = self.q("SELECT * FROM quarantine")[0]
        self.assertEqual(q["reason"], "unknown_format")
        self.assertEqual(json.loads(q["safe_meta"]), {"type": "session", "missing": ["native_session_id"]})
        self.assertEqual(self.q("SELECT availability, session_id FROM log_sources")[0][:], ("quarantined", None))
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM sessions"), 0)
        self.assertNotIn(str(path), q["safe_meta"])

    def test_existing_session_keeps_its_project_even_if_a_later_file_has_another_cwd(self):
        self.init({"proj-a": [PROJECT_A], "proj-b": [PROJECT_B]})
        self.stage_claude("claude_basic.jsonl")                                         # project A で確定
        sub = synth.ClaudeLog("later", cwd=PROJECT_B, sidechain=True, session=synth.fake_uuid("claude:basic"))
        sub.assistant_text("別の cwd のサブエージェント")
        self.stage_claude(sub.bytes(), cwd=PROJECT_A, session=synth.fake_uuid("claude:basic"), subagent="aa11")
        self.ok("discover")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM sessions"), 1)
        self.assertEqual(self.q("SELECT project_id FROM sessions")[0][0], "proj-a")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM log_sources WHERE availability = 'active'"), 2)

    def test_existing_session_in_a_project_outside_the_config_is_unresolved(self):
        self.init({"proj-a": [PROJECT_A]})
        self.stage_claude("claude_basic.jsonl")
        self.ok("discover")
        self.write_config({"proj-z": ["/elsewhere"]})
        self.stage_claude("claude_subagent.jsonl", session=synth.fake_uuid("claude:basic"), subagent="bb22")
        self.ok("discover")
        states = {r["path"].endswith("bb22.jsonl"): r["availability"] for r in self.q("SELECT path, availability FROM log_sources")}
        self.assertEqual(states, {False: "quarantined", True: "quarantined"})


class ProjectRemovedFromConfigTest(helpers.CompanionCase):
    def test_removed_project_reverts_sources_and_stops_ingest_without_deleting_rows(self):
        self.init({"proj-a": [PROJECT_A], "proj-b": [PROJECT_B]})
        path = self.stage_claude("claude_basic.jsonl")
        self.ok("run")
        events_before = self.scalar("SELECT COUNT(*) FROM events")
        self.assertGreater(events_before, 0)

        self.write_config({"proj-b": [PROJECT_B]})                              # proj-a を外す
        out = self.ok("discover")
        self.assertIn("reverted=1", out)
        source = self.q("SELECT * FROM log_sources")[0]
        self.assertEqual((source["availability"], source["session_id"]), ("quarantined", None))
        q = self.q("SELECT reason, resolved_at FROM quarantine WHERE reason = 'unresolved_project'")
        self.assertEqual((len(q), q[0]["resolved_at"]), (1, None))
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM projects WHERE project_id = 'proj-a'"), 1)  # 行は削除しない
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM sessions"), 1)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM events"), events_before)

        with open(path, "ab") as fh:
            fh.write(helpers.read_fixture("claude_basic_append.jsonl"))
        self.ok("ingest")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM events"), events_before)   # 取り込みが止まる
        self.assertIn("隔離中のソース（unresolved_project）: 1", self.ok("status"))

        self.write_config({"proj-a": [PROJECT_A]})                                # 戻すと再開
        self.ok("discover")
        self.assertEqual(self.q("SELECT availability FROM log_sources")[0][0], "active")
        self.assertIsNotNone(self.q("SELECT resolved_at FROM quarantine WHERE reason = 'unresolved_project'")[0][0])
        self.ok("ingest")
        self.assertGreater(self.scalar("SELECT COUNT(*) FROM events"), events_before)


class AvailabilityTest(helpers.CompanionCase):
    def test_missing_and_restored(self):
        self.init()
        path = self.stage_claude("claude_basic.jsonl")
        self.ok("run")
        data = path.read_bytes()
        path.unlink()
        out = self.ok("discover")
        self.assertIn("missing=1", out)
        self.assertEqual(self.q("SELECT availability FROM log_sources")[0][0], "missing")
        out = self.ok("ingest")                       # 消えたファイルでも落ちない
        self.assertIn("missing=1", out)
        path.write_bytes(data)
        out = self.ok("discover")
        self.assertIn("restored=1", out)
        self.assertEqual(self.q("SELECT availability FROM log_sources")[0][0], "active")

    def test_a_file_that_still_exists_is_not_missing_even_if_the_globs_no_longer_list_it(self):
        self.init()
        path = self.stage_claude("claude_basic.jsonl")
        self.ok("run")
        text = (self.home / "config.toml").read_text(encoding="utf-8").replace(
            'globs = ["*/*.jsonl", "*/*/subagents/agent-*.jsonl"]', 'globs = ["none-*.jsonl"]')
        (self.home / "config.toml").write_text(text, encoding="utf-8")
        out = self.ok("discover")
        self.assertIn("found=0", out)
        self.assertIn("missing=0", out)                                    # ファイルは在る（列挙から外れただけ）
        self.assertEqual(self.q("SELECT availability FROM log_sources")[0][0], "active")
        self.assertTrue(path.exists())

    def test_generation_change_keeps_the_source_active(self):
        self.init()
        path = self.stage_claude("rotated/gen1.jsonl")
        self.ok("run")
        path.write_bytes(helpers.read_fixture("rotated/gen2.jsonl"))
        self.ok("run")
        self.assertEqual(self.q("SELECT availability FROM log_sources")[0][0], "active")


class HerdrAssistTest(helpers.CompanionCase):
    """herdr は読み取りの任意機能（補助情報）。試験では実行を差し替える。"""

    def panes(self, *panes):
        return json.dumps({"result": {"type": "agent_list", "agents": [
            {"pane_id": pid, "agent": agent, "cwd": cwd, "agent_status": "idle"} for pid, agent, cwd in panes]}})

    def test_pane_id_is_recorded_only_when_the_cwd_matches_a_single_pane(self):
        self.init(herdr_enabled=True)
        self.stage_claude("claude_basic.jsonl")
        self.herdr_call.side_effect = None
        self.herdr_call.return_value = self.panes(("w1:p1", "claude", PROJECT_A), ("w1:p2", "claude", "/elsewhere"))
        out = self.ok("discover")
        self.assertIn("herdr=ok", out)
        self.assertEqual(self.q("SELECT herdr_pane_id FROM sessions")[0][0], "w1:p1")

        self.herdr_call.return_value = self.panes(("w1:p1", "claude", PROJECT_A), ("w1:p3", "claude", PROJECT_A))
        self.ok("discover")                            # 同じ cwd のペインが 2 つ → 曖昧なので記録しない
        self.assertIsNone(self.q("SELECT herdr_pane_id FROM sessions")[0][0])

    def test_pane_id_is_cleared_when_the_agent_in_the_pane_changes(self):
        self.init(herdr_enabled=True)
        self.stage_claude("claude_basic.jsonl")
        self.herdr_call.side_effect = None
        self.herdr_call.return_value = self.panes(("w1:p1", "claude", PROJECT_A))
        self.ok("discover")
        self.assertEqual(self.q("SELECT herdr_pane_id FROM sessions")[0][0], "w1:p1")
        self.herdr_call.return_value = self.panes(("w1:p1", "codex", PROJECT_A))     # 同じペインで Codex に入れ替わった
        self.ok("discover")
        self.assertIsNone(self.q("SELECT herdr_pane_id FROM sessions")[0][0])
        self.stage_codex("codex_small.jsonl")
        self.ok("discover")
        by_kind = {r["agent_kind"]: r["herdr_pane_id"] for r in self.q("SELECT agent_kind, herdr_pane_id FROM sessions")}
        self.assertEqual(by_kind, {"claude_code": None, "codex": "w1:p1"})

    def test_failure_of_herdr_does_not_stop_discover(self):
        self.init(herdr_enabled=True)
        self.stage_claude("claude_basic.jsonl")
        for failure in (OSError("no herdr"), json.JSONDecodeError("x", "", 0)):
            self.herdr_call.side_effect = failure
            out = self.ok("discover")
            self.assertIn("herdr=unavailable", out)
            self.assertEqual(self.scalar("SELECT COUNT(*) FROM sessions"), 1)
        self.herdr_call.side_effect = None
        self.herdr_call.return_value = "not json"
        self.assertIn("herdr=unavailable", self.ok("discover"))

    def test_herdr_is_not_called_when_disabled_and_only_agent_list_is_used_when_enabled(self):
        self.init(herdr_enabled=False)
        self.stage_claude("claude_basic.jsonl")
        self.ok("run")
        self.herdr_call.assert_not_called()
        self.write_config(herdr_enabled=True)
        self.herdr_call.side_effect = None
        self.herdr_call.return_value = self.panes()
        self.ok("discover")
        self.herdr_call.assert_called_once_with("herdr")

    def test_default_runner_runs_only_agent_list_with_a_timeout(self):
        from unittest import mock
        completed = mock.Mock(returncode=0, stdout=self.panes())
        with mock.patch("subprocess.run", return_value=completed) as run:
            self.assertEqual(helpers.REAL_RUN_AGENT_LIST("herdr"), self.panes())
        args, kwargs = run.call_args
        self.assertEqual(args[0], ["herdr", "agent", "list"])      # send-keys・prompt・start などは使わない
        self.assertEqual(kwargs["timeout"], 10.0)
        with mock.patch("subprocess.run", return_value=mock.Mock(returncode=1, stdout="")):
            with self.assertRaises(OSError):
                helpers.REAL_RUN_AGENT_LIST("herdr")


if __name__ == "__main__":
    unittest.main()
