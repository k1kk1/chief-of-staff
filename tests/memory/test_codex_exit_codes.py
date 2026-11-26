"""test_codex_exit_codes（DD-06）：exit_codes=[0,1,0]・exit_code=1・outcome=failed。

--max-bytes で呼出の途中に分割すると orphan_exec の件数が ingest_stats に記録され outcome=unknown 出力のない呼出は tool_result を作らない。
"""

import json
import unittest

import helpers


class ExitCodesTest(helpers.CompanionCase):
    def setUp(self):
        super().setUp()
        self.init()
        self.path = self.stage_codex("codex_multi_command.jsonl")
        self.data = self.path.read_bytes()

    def results(self):
        return self.payloads("tool_result")

    def orphan_total(self):
        return self.scalar("SELECT COALESCE(SUM(count), 0) FROM ingest_stats WHERE name = 'orphan_exec'")

    def test_one_call_with_three_commands(self):
        self.ok("run")
        first = self.results()[0]
        self.assertEqual(first["exit_codes"], [0, 1, 0])
        self.assertEqual(first["exit_code"], 1)
        self.assertEqual(first["outcome"], "failed")
        self.assertEqual(first["statuses"], ["completed", "failed", "completed"])

    def test_call_without_output_creates_no_tool_result(self):
        self.ok("run")
        self.assertEqual(self.event_kinds()["tool_call"], 3)
        self.assertEqual(self.event_kinds()["tool_result"], 2)          # 出力のあった 2 呼出だけ
        outputs = {r["call_id"] for r in self.results()}
        without = [c for c in self.payloads("tool_call") if c["args_summary"] == "call without output"][0]
        self.assertNotIn(without["call_id"], outputs)

    def test_function_call_output_is_unknown(self):
        self.ok("run")
        last = self.results()[-1]
        self.assertEqual((last["exit_codes"], last["exit_code"], last["outcome"]), ([], None, "unknown"))

    def test_command_without_a_call_is_counted_as_orphan_exec_not_quarantined(self):
        self.ok("run")
        self.assertEqual(self.orphan_total(), 1)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM quarantine WHERE reason = 'orphan_exec'"), 0)   # 隔離には積まない（§7.5）
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM quarantine"), 0)
        self.assertIn("orphan_exec=1", self.ok("status"))

    def test_split_in_the_middle_of_a_call(self):
        spans = helpers.line_offsets(self.data)
        # 行 3 = 呼出 行 4・5 = CommandExecution（0・1）で窓を切る
        self.ok("discover")
        self.ok("ingest", "--max-bytes", str(spans[5][1]))
        self.assertEqual(self.q("SELECT committed_offset FROM watermarks")[0][0], spans[5][1])
        self.assertEqual(self.orphan_total(), 2)                       # 出力が来ていない呼出へ付けた 2 件
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM events WHERE kind = 'tool_result'"), 0)
        self.ok("ingest")
        self.assertEqual(self.q("SELECT committed_offset FROM watermarks")[0][0], len(self.data))
        split = self.results()[0]
        self.assertEqual((split["exit_codes"], split["exit_code"], split["outcome"]), ([], None, "unknown"))
        self.assertEqual(self.orphan_total(), 2 + 1 + 1)               # 切れ目の 2 件 + 3 件目 + 呼出のない 1 件
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM quarantine"), 0)

    def test_split_only_changes_the_tool_result_not_the_other_events(self):
        spans = helpers.line_offsets(self.data)
        self.ok("discover")
        self.ok("ingest", "--max-bytes", str(spans[5][1]))
        self.ok("ingest")
        # 切らずに取り込んだ場合と kind の内訳は同じ（tool_result の中身だけが違う）
        self.assertEqual(self.event_kinds(), {"session_meta": 1, "turn_start": 1, "user_message": 1, "tool_call": 3,
                                       "tool_result": 2, "turn_end": 1})

    def test_counts_do_not_grow_on_reruns_after_a_split(self):
        spans = helpers.line_offsets(self.data)
        self.ok("discover")
        self.ok("ingest", "--max-bytes", str(spans[5][1]))
        self.ok("ingest")
        before = (self.counts(), self.orphan_total())
        for _ in range(2):
            self.ok("ingest")
        self.assertEqual((self.counts(), self.orphan_total()), before)

    def test_fix_after_error_fixture(self):
        self.stage_codex("codex_fix_after_error.jsonl")
        self.ok("run")
        by_call = {}
        for payload in self.payloads("tool_result"):
            by_call.setdefault(payload["call_id"], payload)
        fixed = [p for p in by_call.values() if p["body"] in ("make: *** [build] Error 1", "done")]
        self.assertEqual({(p["body"], p["outcome"], p["exit_code"]) for p in fixed},
                         {("make: *** [build] Error 1", "failed", 1), ("done", "success", 0)})

    def test_old_exit_code_rules_would_miss_a_failure_in_the_middle(self):
        """最後の 1 件だけを使うと [0, 1, 0] の失敗が見えない（DD-06 の根拠）。"""
        self.ok("run")
        result = self.results()[0]
        self.assertEqual(result["exit_codes"][-1], 0)
        self.assertEqual(result["outcome"], "failed")


class BodyAndCwdTest(helpers.CompanionCase):
    def test_tool_result_body_is_the_output_text_and_cwd_has_no_file_scheme(self):
        self.init()
        self.stage_codex("codex_basic.jsonl")
        self.ok("run")
        result = self.payloads("tool_result")[0]
        self.assertEqual(result["body"], "Ran 3 tests in 0.01s\nOK")
        self.assertEqual(result["cwd"], helpers.PROJECT_A)
        self.assertNotIn("file://", json.dumps(self.payloads()))


if __name__ == "__main__":
    unittest.main()
