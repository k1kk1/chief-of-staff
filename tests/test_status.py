"""status：§12.1 の P1 の項目（ID・件数・時刻だけ 本文は表示しない）。"""

import unittest

import helpers
from ai_companion import config, diagnostics
from ai_companion.store import db
from helpers import synth


class StatusDataTest(helpers.CompanionCase):
    def collect(self, project=None):
        conn = db.connect(self.home / "companion.sqlite3", query_only=True)
        self.addCleanup(conn.close)
        return diagnostics.collect_status(conn, config.load_config(self.home / "config.toml"), project)

    def test_empty_database(self):
        self.init()
        data = self.collect()
        self.assertEqual(data["sources"], {})
        self.assertEqual(data["sessions"], {})
        self.assertEqual(data["events"], {})
        self.assertIsNone(data["last_ingest_at"])
        self.assertEqual((data["pending_bytes"], data["stale_generations"], data["sources_unresolved_project"]), (0, 0, 0))
        text = self.ok("status")
        self.assertIn("最終取込時刻: なし", text)

    def test_all_p1_items(self):
        self.init({"proj-a": [helpers.PROJECT_A], "proj-b": [helpers.PROJECT_B]})
        self.stage_codex("codex_basic.jsonl")
        self.stage_codex("unknown_format.jsonl", date="2026/01/02", session=synth.fake_uuid("status-unknown"))
        self.stage_claude("claude_basic.jsonl")
        self.stage_claude("claude_cwd_change.jsonl", cwd=helpers.PROJECT_B, replace={helpers.PROJECT_A: helpers.PROJECT_B})
        self.stage_claude("claude_subagent.jsonl", subagent="abc", session=synth.fake_uuid("claude:basic"))
        self.stage_codex("codex_small.jsonl", date="2026/01/03", replace={helpers.PROJECT_A: "/home/user/other"})
        self.ok("run")
        data = self.collect()
        self.assertEqual(data["sources"], {"active": 5, "quarantined": 1})
        self.assertEqual(data["sources_unresolved_project"], 1)
        self.assertEqual(data["sessions"], {"proj-a": 3, "proj-b": 1})
        self.assertEqual(sum(data["events"].values()), self.scalar("SELECT COUNT(*) FROM events"))
        self.assertTrue({"user_message", "assistant_message", "tool_call", "tool_result", "usage"} <= set(data["events"]))
        self.assertIsNotNone(data["last_ingest_at"])
        self.assertEqual(data["pending_bytes"], 0)
        self.assertEqual(data["quarantine"], {"unresolved_project": 1, "unknown_format": 2, "parse_error": 1})
        self.assertEqual(data["ingest_stats"]["response_item/reasoning"], 1)
        self.assertEqual(data["stale_generations"], 0)

    def test_quarantine_counts_only_unresolved_items(self):
        self.init({"other": ["/elsewhere"]})
        self.stage_claude("claude_basic.jsonl")
        self.ok("run")
        self.assertEqual(self.collect()["quarantine"], {"unresolved_project": 1})
        self.write_config({"other": ["/elsewhere"], "fixed": [helpers.PROJECT_A]})
        self.ok("run")
        data = self.collect()
        self.assertEqual(data["quarantine"], {})                     # 解消した項目は数えない
        self.assertEqual(data["sources_unresolved_project"], 0)

    def test_project_filter(self):
        self.init({"proj-a": [helpers.PROJECT_A], "proj-b": [helpers.PROJECT_B]})
        self.stage_claude("claude_basic.jsonl")
        self.stage_claude("claude_cwd_change.jsonl", cwd=helpers.PROJECT_B, replace={helpers.PROJECT_A: helpers.PROJECT_B})
        self.stage_codex("codex_small.jsonl", replace={helpers.PROJECT_A: "/home/user/other"})
        self.ok("run")
        only_a = self.collect("proj-a")
        self.assertEqual(only_a["sessions"], {"proj-a": 1})
        self.assertEqual(only_a["sources"], {"active": 1})
        self.assertIsNone(only_a["sources_unresolved_project"])      # 解決前のソースは project に属さない
        self.assertEqual(only_a["quarantine"], {})
        events_a = sum(only_a["events"].values())
        events_b = sum(self.collect("proj-b")["events"].values())
        self.assertEqual(events_a + events_b, sum(self.collect()["events"].values()))
        code, _, err = self.cli("status", "--project", "no-such-project")
        self.assertEqual(code, 2)
        self.assertIn("no-such-project", err)
        self.assertIn("project=proj-a", self.ok("status", "--project", "proj-a"))


class StatusOutputTest(helpers.CompanionCase):
    def test_status_works_without_allowed_projects(self):
        self.init()
        self.write_config({})
        out = self.ok("status")
        self.assertIn("Chief of Staff status", out)
        self.assertIn("セッション: 0", out)

    def test_labels_and_no_bodies_or_paths(self):
        self.init()
        codex = self.stage_codex("codex_basic.jsonl")
        claude = self.stage_claude("claude_basic.jsonl")
        self.ok("run")
        text = self.ok("status")
        for label in ("ソース: 2（active=2）", "隔離中のソース（unresolved_project）: 0", "セッション: 2（proj-a=2）",
                      "イベント: ", "最終取込時刻: 20", "未処理バイト数: 0", "隔離（未解消）: 0", "保存しなかった件数: ",
                      "再取込が要る世代（parser_version が現行と異なる）: 0"):
            self.assertIn(label, text)
        for secret in ("テストを実行して結果を教えて", "すべて成功しました", "python3 -m unittest", str(codex),
                       str(claude), str(self.home), "/home/user"):
            self.assertNotIn(secret, text)

    def test_status_does_not_write_and_does_not_need_the_writer_lock(self):
        self.init()
        self.stage_claude("claude_basic.jsonl")
        self.ok("run")
        snapshot = {name: [tuple(r) for r in self.db().execute(f"SELECT * FROM {name}").fetchall()]
                    for name in ("events", "log_sources", "watermarks", "sessions", "quarantine", "ingest_stats",
                                 "meta", "projects", "hints")}
        with db.WriterLock(self.home / "lock"):                       # 書き手がロックを持っていても読める
            out = self.ok("status")
        self.assertIn("ソース", out)
        again = {name: [tuple(r) for r in self.db().execute(f"SELECT * FROM {name}").fetchall()] for name in snapshot}
        self.assertEqual(again, snapshot)

    def test_unprocessed_bytes_are_the_difference_between_size_and_committed_offset(self):
        self.init()
        path = self.stage_claude("claude_basic.jsonl")
        self.ok("discover")
        self.assertIn(f"未処理バイト数: {path.stat().st_size}", self.ok("status"))      # 未取込はファイル全体
        self.ok("ingest")
        self.assertIn("未処理バイト数: 0", self.ok("status"))
        with open(path, "ab") as fh:
            fh.write(b'{"partial":')                                                      # 書きかけ
        self.assertIn("未処理バイト数: 11", self.ok("status"))

    def test_missing_files_do_not_break_status(self):
        self.init()
        path = self.stage_claude("claude_basic.jsonl")
        self.ok("run")
        path.unlink()
        out = self.ok("status")
        self.assertIn("未処理バイト数: 0", out)

    def test_status_before_init_is_a_configuration_error(self):
        code, _, err = self.cli("status")
        self.assertEqual(code, 2)
        self.assertIn("init", err)


if __name__ == "__main__":
    unittest.main()
