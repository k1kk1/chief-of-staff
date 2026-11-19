"""AT-05 test_ingest_partial_rotate：書きかけ・切り詰め・未知形式・上限超の行（期待値は詳細設計 §13.2 の表）。"""

import json
import os
import unittest

import helpers
from helpers import synth


class PartialLineTest(helpers.CompanionCase):
    def setUp(self):
        super().setUp()
        self.init()
        self.full = helpers.read_fixture("claude_basic.jsonl")
        self.partial = helpers.read_fixture("partial_line.jsonl")

    def test_fixture_is_a_prefix_of_the_basic_log_cut_inside_the_last_line(self):
        self.assertTrue(self.full.startswith(self.partial))
        self.assertFalse(self.partial.endswith(b"\n"))
        self.assertLess(len(self.partial), len(self.full))

    def test_first_run_ingests_up_to_the_last_newline_and_leaves_the_partial_line(self):
        path = self.stage_claude("partial_line.jsonl", session=synth.fake_uuid("claude:basic"))
        self.ok("run")
        last_newline = self.partial.rfind(b"\n")
        self.assertEqual(self.q("SELECT committed_offset FROM watermarks")[0][0], last_newline + 1)   # 最後の改行の直後
        self.assertLess(last_newline + 1, path.stat().st_size)
        # 書きかけの行の events・quarantine は 0 件
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM events WHERE byte_end > ?", last_newline + 1), 0)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM quarantine"), 0)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM events WHERE kind = 'turn_end'"), 0)
        self.assertIn(f"未処理バイト数: {len(self.partial) - (last_newline + 1)}", self.ok("status"))

    def test_completing_the_line_ingests_it_exactly_once(self):
        path = self.stage_claude("partial_line.jsonl", session=synth.fake_uuid("claude:basic"))
        self.ok("run")
        before = self.scalar("SELECT COUNT(*) FROM events")
        self.ok("run")                                                  # 書きかけのまま再実行しても変わらない
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM events"), before)
        with open(path, "ab") as fh:
            fh.write(self.full[len(self.partial):])                       # 残りと改行を追記
        self.ok("run")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM events WHERE kind = 'turn_end'"), 1)
        self.assertEqual(self.q("SELECT committed_offset FROM watermarks")[0][0], len(self.full))
        self.ok("run")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM events WHERE kind = 'turn_end'"), 1)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM watermarks"), 1)

    def test_result_equals_ingesting_the_complete_file(self):
        self.stage_claude("partial_line.jsonl", session=synth.fake_uuid("claude:basic"))
        self.ok("run")
        path = next(self.claude_root.rglob("*.jsonl"))
        with open(path, "ab") as fh:
            fh.write(self.full[len(self.partial):])
        self.ok("run")
        incremental = [tuple(r) for r in self.q("SELECT kind, byte_start, byte_end FROM events ORDER BY byte_start, event_id")]
        self.assertTrue(incremental)
        self.assertEqual(sum(1 for r in incremental if r[0] == "turn_end"), 1)
        self.assertEqual(max(r[2] for r in incremental), len(self.full))

    def test_partial_line_in_a_codex_log(self):
        data = helpers.read_fixture("codex_small.jsonl")
        cut = data.rstrip(b"\n").rfind(b"\n") + 1 + 20
        path = self.stage_codex(data[:cut])
        self.ok("run")
        self.assertEqual(self.q("SELECT committed_offset FROM watermarks")[0][0], data[:cut].rfind(b"\n") + 1)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM quarantine"), 0)
        with open(path, "ab") as fh:
            fh.write(data[cut:])
        self.ok("run")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM events WHERE kind = 'turn_end'"), 1)


class RotatedTest(helpers.CompanionCase):
    """世代 1 を切り詰め 世代 2 を別内容で再作成：generation が 1 増え 世代 2 は committed_offset = 0 から読む。"""

    def setUp(self):
        super().setUp()
        self.init()
        self.gen1 = helpers.read_fixture("rotated/gen1.jsonl")
        self.gen2 = helpers.read_fixture("rotated/gen2.jsonl")

    def check_rotation(self, path):
        self.ok("run")
        gen1_events = [tuple(r) for r in self.q("SELECT event_id, kind, byte_start FROM events WHERE generation = 1 ORDER BY event_id")]
        self.assertTrue(gen1_events)
        yield "replace"
        self.ok("run")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM watermarks"), 2)                   # watermarks は 2 行
        generations = self.q("SELECT generation, committed_offset FROM watermarks ORDER BY generation")
        self.assertEqual([r["generation"] for r in generations], [1, 2])
        self.assertEqual(generations[0]["committed_offset"], len(self.gen1))                  # 世代 1 の位置はそのまま
        self.assertEqual(generations[1]["committed_offset"], len(self.gen2))                  # 世代 2 は先頭から読んだ
        still = [tuple(r) for r in self.q("SELECT event_id, kind, byte_start FROM events WHERE generation = 1 ORDER BY event_id")]
        self.assertEqual(still, gen1_events)                                                    # 世代 1 の events は残り 件数は変わらない
        gen2_events = self.scalar("SELECT COUNT(*) FROM events WHERE generation = 2")
        self.assertEqual(gen2_events, 3)                                                       # user_message・assistant_message・usage
        starts = [r[0] for r in self.q("SELECT byte_start FROM events WHERE generation = 2 ORDER BY byte_start")]
        self.assertEqual(starts[0], 0)
        self.assertEqual(self.q("SELECT availability FROM log_sources")[0][0], "active")      # 世代交代後も active
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM quarantine"), 0)
        self.ok("run")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM watermarks"), 2)                    # 3 回目で増えない
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM events"), len(gen1_events) + gen2_events)

    def run_scenario(self, path, replace):
        steps = self.check_rotation(path)
        next(steps)
        replace()
        for _ in steps:
            pass

    def test_truncate_in_place_then_write_new_content(self):
        path = self.stage_claude(self.gen1, session=synth.fake_uuid("claude:rotated"))

        def replace():
            with open(path, "r+b") as fh:        # 切り詰め（同じ inode）
                fh.truncate(0)
            with open(path, "ab") as fh:
                fh.write(self.gen2)

        self.run_scenario(path, replace)

    def test_delete_and_recreate_with_different_content(self):
        path = self.stage_claude(self.gen1, session=synth.fake_uuid("claude:rotated"))

        def replace():
            os.unlink(path)
            path.write_bytes(self.gen2)

        self.run_scenario(path, replace)

    def test_rename_a_new_file_over_the_old_one(self):
        path = self.stage_claude(self.gen1, session=synth.fake_uuid("claude:rotated"))

        def replace():
            new = path.with_name("new.tmp")
            new.write_bytes(self.gen2)
            os.replace(new, path)

        self.run_scenario(path, replace)

    def test_larger_new_content_with_a_different_head_is_detected(self):
        path = self.stage_claude(self.gen1, session=synth.fake_uuid("claude:rotated"))
        self.ok("run")
        bigger = self.gen2 * 4
        self.assertGreater(len(bigger), len(self.gen1))
        path.write_bytes(bigger)                                  # サイズは増えたが先頭が違う
        self.ok("run")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM watermarks"), 2)
        self.assertEqual(self.q("SELECT committed_offset FROM watermarks WHERE generation = 2")[0][0], len(bigger))

    def test_status_counts_the_new_generation_as_unprocessed_until_ingested(self):
        path = self.stage_claude(self.gen1, session=synth.fake_uuid("claude:rotated"))
        self.ok("run")
        path.write_bytes(self.gen2)                                # 古い位置より小さい
        self.assertIn(f"未処理バイト数: {len(self.gen2)}", self.ok("status"))


class UnknownFormatTest(helpers.CompanionCase):
    """未知の種別・壊れた JSON・必須項目の欠落が各 1 件：quarantine が 3 件 既知の行の分だけ events が増える 位置は 3 行とも進む。"""

    def setUp(self):
        super().setUp()
        self.init()

    def test_codex_unknown_format_sample(self):
        path = self.stage_codex("unknown_format.jsonl")
        self.ok("run")
        rows = self.q("SELECT * FROM quarantine ORDER BY byte_start")
        self.assertEqual([r["reason"] for r in rows], ["unknown_format", "parse_error", "unknown_format"])
        self.assertEqual(json.loads(rows[0]["safe_meta"]), {"type": "future_record_kind"})          # 種別名
        self.assertEqual(json.loads(rows[2]["safe_meta"]),
                         {"type": "response_item/function_call", "missing": ["call_id"]})           # 欠落したキー名
        self.assertEqual(json.loads(rows[1]["safe_meta"]), {"bytes": rows[1]["byte_end"] - rows[1]["byte_start"] - 1})
        self.assertEqual(self.event_kinds(), {"session_meta": 1, "turn_start": 1, "turn_end": 1})   # 既知の行の分だけ
        self.assertEqual(self.q("SELECT committed_offset FROM watermarks")[0][0], path.stat().st_size)   # 3 行とも進む
        for row in rows:
            self.assertEqual((row["generation"], row["source_id"] is not None), (1, True))
            self.assertIsNone(row["resolved_at"])

    def test_claude_code_unknown_format_sample(self):
        path = self.stage_claude("claude_unknown_format.jsonl")
        self.ok("run")
        rows = self.q("SELECT * FROM quarantine ORDER BY byte_start")
        self.assertEqual([r["reason"] for r in rows], ["unknown_format", "parse_error", "unknown_format"])
        self.assertEqual(json.loads(rows[0]["safe_meta"]), {"type": "future-record-kind"})
        self.assertEqual(json.loads(rows[2]["safe_meta"]), {"type": "assistant/tool_use", "missing": ["call_id"]})
        self.assertEqual(self.q("SELECT committed_offset FROM watermarks")[0][0], path.stat().st_size)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM events WHERE kind IN ('user_message', 'assistant_message')"), 2)

    def test_quarantine_stores_neither_bodies_nor_paths(self):
        self.stage_codex("unknown_format.jsonl")
        self.ok("run")
        text = " ".join(str(r["safe_meta"]) for r in self.q("SELECT safe_meta FROM quarantine"))
        self.assertNotIn("/home", text)
        self.assertNotIn("shell", text)         # 欠落した行の本文（name）
        self.assertNotIn("task_started", text)  # 壊れた行の本文

    def test_non_utf8_and_nan_lines_are_parse_errors(self):
        log = synth.ClaudeLog("bytes")
        log.human("まず正常な行")
        data = log.bytes() + b"\xff\xfe not utf8 \xc0\n" + b'{"type":"user","x":NaN}\n' + b"[1, 2\n" + b"123\n" + b'"text"\n'
        self.stage_claude(data)
        self.ok("run")
        reasons = [r["reason"] for r in self.q("SELECT reason FROM quarantine ORDER BY byte_start")]
        self.assertEqual(reasons, ["parse_error", "parse_error", "parse_error", "unknown_format", "unknown_format"])
        metas = [json.loads(r[0]) for r in self.q("SELECT safe_meta FROM quarantine ORDER BY byte_start")]
        self.assertEqual(metas[3], {"type": "<non-object>"})                 # JSON としては正しいが オブジェクトではない
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM events"), 1)

    def test_recursion_error_while_parsing_is_a_parse_error_not_a_crash(self):
        import json as json_module
        from unittest import mock
        from ai_companion import ingest
        real_loads = json_module.loads

        def loads(text, **kwargs):
            if text.startswith("[[[["):
                raise RecursionError("maximum recursion depth exceeded")
            return real_loads(text, **kwargs)

        log = synth.ClaudeLog("deep")
        log.human("正常")
        self.stage_claude(log.bytes() + b"[" * 50000 + b"]" * 50000 + b"\n")
        with mock.patch.object(ingest.json, "loads", side_effect=loads):
            self.ok("run")
        self.assertEqual([r["reason"] for r in self.q("SELECT reason FROM quarantine")], ["parse_error"])
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM events"), 1)


class OversizeTest(helpers.CompanionCase):
    """上限超の行（max_line_bytes を小さくして作る）：quarantine（oversize）が 1 件 本文は保存しない 位置は進む。"""

    LIMIT = 1000

    def long_log(self, size):
        log = synth.ClaudeLog("oversize")
        log.human("前の行")
        log.human("長い行 " + "OVERSIZE-BODY-MARKER " + "x" * size)
        log.human("後の行")
        return log

    def test_a_line_over_the_limit_is_quarantined_and_the_position_advances(self):
        self.init(ingest={"max_line_bytes": self.LIMIT, "max_read_bytes": 8192})
        log = self.long_log(2000)
        path = self.stage_claude(log.bytes())
        self.ok("run")
        rows = self.q("SELECT * FROM quarantine")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["reason"], "oversize")
        spans = helpers.line_offsets(log.bytes())
        self.assertEqual((rows[0]["byte_start"], rows[0]["byte_end"]), spans[1])
        meta = json.loads(rows[0]["safe_meta"])
        self.assertEqual(meta, {"bytes": spans[1][1] - spans[1][0] - 1})
        self.assertGreater(meta["bytes"], self.LIMIT)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM events WHERE kind = 'user_message'"), 2)   # 前後の行は取り込む
        self.assertEqual(self.q("SELECT committed_offset FROM watermarks")[0][0], path.stat().st_size)   # 位置は進む
        dump = " ".join(str(tuple(r)) for r in self.q("SELECT * FROM events")) + str(tuple(rows[0]))
        self.assertNotIn("OVERSIZE-BODY-MARKER", dump)                                            # 本文は保存しない

    def test_the_limit_is_on_the_line_length_without_the_newline(self):
        self.init(ingest={"max_line_bytes": self.LIMIT, "max_read_bytes": 8192})
        base = {"type": "user", "sessionId": synth.fake_uuid("claude:exact"), "cwd": helpers.PROJECT_A,
                "origin": {"kind": "human"}, "message": {"role": "user", "content": ""}}

        def sized(n):
            record = json.loads(json.dumps(base))
            record["message"]["content"] = "a"
            text = synth.dumps(record)
            record["message"]["content"] = "a" * (1 + n - len(text.encode()))
            return synth.dumps(record).encode()

        exact, over = sized(self.LIMIT), sized(self.LIMIT + 1)
        self.assertEqual((len(exact), len(over)), (self.LIMIT, self.LIMIT + 1))
        self.stage_claude(exact + b"\n" + over + b"\n")
        self.ok("run")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM events"), 1)                  # 上限ちょうどは取り込む
        self.assertEqual([r["reason"] for r in self.q("SELECT reason FROM quarantine")], ["oversize"])

    def test_a_line_longer_than_the_read_window_is_skipped_up_to_the_next_newline(self):
        self.init(ingest={"max_line_bytes": self.LIMIT, "max_read_bytes": 2000})
        log = self.long_log(5000)                                  # 窓（2000）より長い行
        path = self.stage_claude(log.bytes())
        self.ok("discover")
        for _ in range(10):
            self.ok("ingest")
            if self.q("SELECT committed_offset FROM watermarks")[0][0] == path.stat().st_size:
                break
        self.assertEqual(self.q("SELECT committed_offset FROM watermarks")[0][0], path.stat().st_size)   # 詰まらない
        rows = self.q("SELECT * FROM quarantine")
        self.assertEqual([r["reason"] for r in rows], ["oversize"])
        spans = helpers.line_offsets(log.bytes())
        self.assertEqual((rows[0]["byte_start"], rows[0]["byte_end"]), spans[1])
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM events WHERE kind = 'user_message'"), 2)

    def test_an_unfinished_giant_line_is_not_quarantined_until_its_newline_arrives(self):
        self.init(ingest={"max_line_bytes": self.LIMIT, "max_read_bytes": 2000})
        head = synth.ClaudeLog("giant")
        head.human("前の行")
        giant = b'{"type":"user","message":{"content":"' + b"y" * 4000        # 改行なし（書きかけ）
        path = self.stage_claude(head.bytes() + giant)
        self.ok("run")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM quarantine"), 0)
        self.assertEqual(self.q("SELECT committed_offset FROM watermarks")[0][0], len(head.bytes()))
        with open(path, "ab") as fh:
            fh.write(b'"}}\n')
        self.ok("run")
        self.assertEqual([r["reason"] for r in self.q("SELECT reason FROM quarantine")], ["oversize"])
        self.assertEqual(self.q("SELECT committed_offset FROM watermarks")[0][0], path.stat().st_size)

    def test_a_partial_line_shorter_than_the_limit_waits(self):
        self.init(ingest={"max_line_bytes": self.LIMIT, "max_read_bytes": 8192})
        head = synth.ClaudeLog("short")
        head.human("前の行")
        path = self.stage_claude(head.bytes() + b'{"type":"user","message":{"content":"' + b"y" * 300)
        self.ok("run")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM quarantine"), 0)
        self.assertEqual(self.q("SELECT committed_offset FROM watermarks")[0][0], len(head.bytes()))


class AllSamplesThreeTimesTest(helpers.CompanionCase):
    """全サンプルを 3 回取込：2 回目以降は events・quarantine・ingest_stats の件数が変わらない。"""

    def test_all_samples(self):
        self.init({"proj-a": [helpers.PROJECT_A, helpers.PROJECT_B, "/home/user"]})
        names = ("unknown_format.jsonl", "codex_small.jsonl", "codex_multi_command.jsonl")
        for index, name in enumerate(names):
            self.stage_codex(name, date=f"2026/02/{index + 1:02d}", session=synth.fake_uuid(f"all-codex-{index}"))
        for index, name in enumerate(("claude_unknown_format.jsonl", "partial_line.jsonl", "secrets.jsonl",
                                      "claude_cwd_change.jsonl")):
            data = helpers.read_fixture(name)
            fake = synth.fake_uuid(f"all-claude-{index}")
            original = helpers.first_value(data, "sessionId")
            self.stage_claude(data.replace(original.encode(), fake.encode()), session=fake)
        self.ok("discover")
        counts = []
        for _ in range(3):
            self.ok("ingest")
            counts.append(self.counts())
        self.assertGreater(counts[0]["quarantine"], 0)
        self.assertEqual(counts[1], counts[0])
        self.assertEqual(counts[2], counts[0])


if __name__ == "__main__":
    unittest.main()
