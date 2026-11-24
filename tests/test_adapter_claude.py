"""Claude Code アダプタ：変換表（§7.2）・人の発話の判定・終了コード（is_error）・使用量・中断・call_id の対応（§7.5）。"""

import json
import unittest
from collections import Counter

import helpers
from ai_companion.adapters.claude_code import ClaudeCodeAdapter
from ai_companion.normalize.events import Line
from helpers import synth


def run_adapter(data: bytes):
    adapter = ClaudeCodeAdapter()
    adapter.begin_batch()
    outputs = []
    for start, stop in helpers.line_offsets(data):
        try:
            record = json.loads(data[start:stop - 1])
        except ValueError:
            continue
        outputs.append(adapter.convert(Line(start, stop, record, f"src:t#1:{start}-{stop}")))
    return outputs, adapter.end_batch()


def events_of(outputs, kind=None):
    return [e for o in outputs for e in o.events if kind is None or e.kind == kind]


def stats_of(outputs) -> Counter:
    total = Counter()
    for o in outputs:
        total.update(o.stats)
    return total


def quarantines_of(outputs):
    return [q for o in outputs for q in o.quarantines]


class BasicConversionTest(unittest.TestCase):
    def setUp(self):
        self.outputs, _ = run_adapter(helpers.read_fixture("claude_basic.jsonl"))

    def test_kinds(self):
        counts = Counter(e.kind for e in events_of(self.outputs))
        self.assertEqual(counts, Counter({
            "user_message": 1, "tool_call": 1, "tool_result": 1, "assistant_message": 1, "turn_end": 1, "usage": 2}))
        self.assertEqual(quarantines_of(self.outputs), [])

    def test_not_stored_records_are_counted(self):
        self.assertEqual(stats_of(self.outputs), Counter({
            "permission-mode": 1, "last-prompt": 1, "assistant/thinking": 1}))

    def test_common_keys(self):
        for event in events_of(self.outputs):
            self.assertIs(event.payload["sidechain"], False)
            self.assertIsNone(event.payload["turn_id"])
            self.assertEqual(event.payload["cwd"], helpers.PROJECT_A)
        uuids = [e.payload["uuid"] for e in events_of(self.outputs) if e.kind != "usage"]
        self.assertTrue(all(isinstance(u, str) and u for u in uuids))

    def test_call_ids_are_message_content_id_and_tool_use_id(self):
        call = events_of(self.outputs, "tool_call")[0].payload
        result = events_of(self.outputs, "tool_result")[0].payload
        self.assertTrue(call["call_id"].startswith("toolu_"))
        self.assertEqual(call["call_id"], result["call_id"])
        self.assertEqual((call["name"], call["args_summary"]), ("Bash", "python3 -m unittest"))

    def test_messages_and_turn_end(self):
        human = events_of(self.outputs, "user_message")[0].payload
        self.assertEqual((human["text"], human["final"]), ("テストを実行して結果を教えて。", False))
        assistant = events_of(self.outputs, "assistant_message")[0].payload
        self.assertIs(assistant["final"], True)                      # stop_reason が end_turn
        end = events_of(self.outputs, "turn_end")[0].payload
        self.assertEqual((end["reason"], end["duration_ms"], end["turn_id"]), ("completed", 1500, None))

    def test_usage_only_from_api_block_index_zero(self):
        usage = events_of(self.outputs, "usage")
        self.assertEqual(len(usage), 2)                              # thinking を含む 3 つの assistant レコードのうち index 0 は…
        self.assertTrue(all(u.payload["message_id"].startswith("msg_") for u in usage))
        self.assertEqual(usage[0].payload["tokens"]["input_tokens"], 10)
        self.assertEqual(usage[0].payload["tokens"]["cache_read_input_tokens"], 20)
        self.assertNotIn("service_tier", usage[0].payload["tokens"])   # 数値項目だけ

    def test_tool_result_success(self):
        result = events_of(self.outputs, "tool_result")[0].payload
        self.assertEqual((result["outcome"], result["exit_codes"], result["exit_code"]), ("success", [], None))
        self.assertTrue(result["body"].startswith("Ran 3 tests"))
        self.assertRegex(result["ref"], r"^src:t#1:\d+-\d+$")


class UsageDeduplicationTest(unittest.TestCase):
    def test_same_message_id_across_records_counts_once(self):
        log = synth.ClaudeLog("usage")
        log.human("hi")
        log.assistant_text("one", final=False)
        # 同じ message.id の 2 つ目のレコード（apiBlockIndex = 1 usage は同一）
        again = json.loads(json.dumps(log.rows[-1]))
        again["uuid"] = "00000000-0000-0000-0000-000000000009"
        again["apiBlockIndex"] = 1
        log.rows.append(again)
        outputs, _ = run_adapter(log.bytes())
        self.assertEqual(len(events_of(outputs, "usage")), 1)
        self.assertEqual(len(events_of(outputs, "assistant_message")), 2)

    def test_record_without_api_block_index_makes_no_usage(self):
        log = synth.ClaudeLog("nousage")
        log.assistant_text("x")
        log.rows[-1].pop("apiBlockIndex")
        outputs, _ = run_adapter(log.bytes())
        self.assertEqual(events_of(outputs, "usage"), [])

    def test_index_zero_without_usage_is_quarantined(self):
        log = synth.ClaudeLog("emptyusage")
        log.assistant_text("x")
        log.rows[-1]["message"].pop("usage")
        outputs, _ = run_adapter(log.bytes())
        self.assertEqual(quarantines_of(outputs)[0].safe_meta, {"type": "assistant/usage", "missing": ["tokens"]})
        self.assertEqual(len(events_of(outputs, "assistant_message")), 1)    # 本文は影響を受けない


class ExitCodeRulesTest(unittest.TestCase):
    """数値の終了コード欄は無い：is_error と本文（Exit code N）で判定する。"""

    def result_of(self, text, is_error):
        log = synth.ClaudeLog("exit")
        call = log.tool_use("cmd")
        log.tool_result(call, text, is_error=is_error)
        outputs, _ = run_adapter(log.bytes())
        return events_of(outputs, "tool_result")[0].payload

    def test_error_with_exit_code_text(self):
        p = self.result_of("Exit code 127\ncommand not found", True)
        self.assertEqual((p["outcome"], p["exit_codes"], p["exit_code"]), ("failed", [127], 127))

    def test_error_without_exit_code_text(self):    # Agent 呼出・MCP ツールのエラー
        p = self.result_of("Agent failed: timeout", True)
        self.assertEqual((p["outcome"], p["exit_codes"], p["exit_code"]), ("failed", [], None))

    def test_not_error(self):
        p = self.result_of("Exit code 0 is a fine phrase in output", False)
        self.assertEqual((p["outcome"], p["exit_codes"], p["exit_code"]), ("success", [], None))

    def test_is_error_absent_is_unknown(self):
        p = self.result_of("something", None)
        self.assertEqual((p["outcome"], p["exit_codes"], p["exit_code"]), ("unknown", [], None))

    def test_text_alone_does_not_decide_failure(self):
        p = self.result_of("Exit code 1\nbut flagged ok", False)
        self.assertEqual(p["outcome"], "success")

    def test_exit_code_must_be_at_the_start(self):
        p = self.result_of("output... Exit code 3", True)
        self.assertEqual((p["outcome"], p["exit_codes"]), ("failed", []))

    def test_content_may_be_a_list_of_text_parts(self):
        log = synth.ClaudeLog("listcontent")
        call = log.tool_use("cmd")
        log.tool_result(call, "unused", is_error=True)
        log.rows[-1]["message"]["content"][0]["content"] = [
            {"type": "text", "text": "Exit code 2"}, {"type": "text", "text": "second"}]
        p = events_of(run_adapter(log.bytes())[0], "tool_result")[0].payload
        self.assertEqual((p["exit_codes"], p["body"]), ([2], "Exit code 2\nsecond"))

    def test_fixture_correction_once(self):
        outputs, _ = run_adapter(helpers.read_fixture("claude_correction_once.jsonl"))
        results = events_of(outputs, "tool_result")
        self.assertEqual([(r.payload["outcome"], r.payload["exit_code"]) for r in results],
                         [("failed", 1), ("success", None)])
        humans = [e.payload["text"] for e in events_of(outputs, "user_message")]
        self.assertEqual(len(humans), 2)
        self.assertTrue(humans[1].startswith("そうではなく"))


class HumanUtteranceTest(unittest.TestCase):
    def convert_user(self, **overrides):
        log = synth.ClaudeLog("human")
        log.human("本文です", **overrides)
        outputs, _ = run_adapter(log.bytes())
        return outputs[0]

    def test_human_message(self):
        out = self.convert_user()
        self.assertEqual([e.kind for e in out.events], ["user_message"])

    def test_sdk_prompt_without_origin_is_human(self):   # AIDD-047
        log = synth.ClaudeLog("human")
        log.human("本文です")
        record = log.rows[-1]
        record.pop("origin")
        record["promptSource"] = "sdk"
        record["message"]["content"] = [{"type": "text", "text": "SDK 経由の発話"}]
        out = run_adapter(log.bytes())[0][0]
        self.assertEqual([e.kind for e in out.events], ["user_message"])
        self.assertEqual(out.events[0].payload["text"], "SDK 経由の発話")
        for extra in ({"isMeta": True}, {"isSidechain": True}, {"origin": {"kind": "task-notification"}}):
            log = synth.ClaudeLog("human")
            log.human("本文です")
            record = log.rows[-1]
            record.pop("origin")
            record["promptSource"] = "sdk"
            record.update(extra)
            out = run_adapter(log.bytes())[0][0]
            self.assertEqual(out.events, [], extra)

    def test_not_stored_cases_are_counted(self):
        cases = [
            {"isMeta": True},
            {"isSidechain": True},
            {"origin": {"kind": "peer"}},
            {"origin": None},
        ]
        for extra in cases:
            log = synth.ClaudeLog("human")
            log.human("本文です")
            record = log.rows[-1]
            for key, value in extra.items():
                if value is None:
                    record.pop(key)
                else:
                    record[key] = value
            out = run_adapter(log.bytes())[0][0]
            self.assertEqual((out.events, out.stats), ([], Counter({"user": 1})), extra)

    def test_text_starting_with_a_tag_is_a_wrapper(self):
        for text in ("<local-command-stdout>x</local-command-stdout>", "<command-name>/foo</command-name>",
                     "<command-message>x</command-message>", "<bash-input>ls</bash-input>", "  <system-reminder>x"):
            log = synth.ClaudeLog("wrap")
            log.human(text)
            out = run_adapter(log.bytes())[0][0]
            self.assertEqual((out.events, out.stats), ([], Counter({"user": 1})), text)

    def test_text_that_only_looks_like_a_tag_is_a_message(self):
        for text in ("<3 すき", "1 < 2 なので", "a <b> c"):
            log = synth.ClaudeLog("notag")
            log.human(text)
            self.assertEqual(run_adapter(log.bytes())[0][0].events[0].kind, "user_message", text)

    def test_image_only_message_is_stored_with_empty_text(self):
        log = synth.ClaudeLog("image")
        log.image_only_user()
        event = run_adapter(log.bytes())[0][0].events[0]
        self.assertEqual((event.kind, event.payload["text"]), ("user_message", ""))

    def test_text_parts_are_joined(self):
        log = synth.ClaudeLog("parts")
        log.human("x")
        log.rows[-1]["message"]["content"] = [{"type": "text", "text": "一"}, {"type": "text", "text": "二"}]
        self.assertEqual(run_adapter(log.bytes())[0][0].events[0].payload["text"], "一\n二")

    def test_user_record_without_content_is_quarantined(self):
        log = synth.ClaudeLog("nocontent")
        log.human("x")
        log.rows[-1]["message"].pop("content")
        out = run_adapter(log.bytes())[0][0]
        self.assertEqual(out.quarantines[0].safe_meta, {"type": "user", "missing": ["text"]})


class InterruptedTest(unittest.TestCase):
    def test_interrupt_marker_is_turn_end_interrupted(self):
        outputs, _ = run_adapter(helpers.read_fixture("claude_interrupted.jsonl"))
        ends = events_of(outputs, "turn_end")
        self.assertEqual([(e.payload["reason"], e.payload["duration_ms"]) for e in ends],
                         [("interrupted", None), ("interrupted", None)])
        # 中断の印は人の発話として保存しない（印の本文はどのイベントにも残らない）
        texts = [e.payload.get("text") for e in events_of(outputs)]
        self.assertFalse(any(t and "Request interrupted" in t for t in texts))

    def test_rejected_tool_use_result_is_a_failed_tool_result(self):
        outputs, _ = run_adapter(helpers.read_fixture("claude_interrupted.jsonl"))
        result = events_of(outputs, "tool_result")[0].payload
        self.assertEqual((result["outcome"], result["exit_codes"]), ("failed", []))

    def test_marker_is_judged_before_the_human_check(self):
        log = synth.ClaudeLog("marker-first")
        log.human("[Request interrupted by user]")        # 人の発話の形をしていても中断の印を先に評価する
        out = run_adapter(log.bytes())[0][0]
        self.assertEqual([e.kind for e in out.events], ["turn_end"])
        self.assertEqual(out.events[0].payload["reason"], "interrupted")

    def test_marker_with_tool_result_gives_both(self):
        log = synth.ClaudeLog("both")
        call = log.tool_use("x")
        log.tool_result(call, "rejected", is_error=True)
        log.rows[-1]["message"]["content"].append({"type": "text", "text": "[Request interrupted by user for tool use]"})
        kinds = [e.kind for e in run_adapter(log.bytes())[0][1].events]
        self.assertEqual(kinds, ["tool_result", "turn_end"])


class SidechainTest(unittest.TestCase):
    def test_subagent_records_are_marked_sidechain_and_initial_prompt_is_not_stored(self):
        outputs, _ = run_adapter(helpers.read_fixture("claude_subagent.jsonl"))
        events = events_of(outputs)
        self.assertTrue(all(e.payload["sidechain"] is True for e in events))
        self.assertEqual({e.kind for e in events}, {"tool_call", "tool_result", "assistant_message", "usage"})
        self.assertEqual(stats_of(outputs), Counter({"user": 1}))      # サブエージェントの初回プロンプト


class OtherRecordTypesTest(unittest.TestCase):
    def convert(self, record):
        adapter = ClaudeCodeAdapter()
        adapter.begin_batch()
        return adapter.convert(Line(0, 5, record, "ref"))

    def test_ignored_types_are_counted_by_name(self):
        for rtype in ("attachment", "api-request", "mode", "permission-mode", "atis-latch", "api-request-blob",
                      "queue-operation", "last-prompt", "file-history-snapshot", "bridge-session", "agent-name",
                      "custom-title", "relocated", "ai-title", "tools-used", "api-request-shape",
                      "file-history-delta", "cost-state"):
            out = self.convert({"type": rtype, "sessionId": "s"})
            self.assertEqual((out.events, out.quarantines, out.stats), ([], [], Counter({rtype: 1})), rtype)

    def test_system_records(self):
        self.assertEqual(self.convert({"type": "system", "subtype": "compact_boundary"}).stats,
                         Counter({"system/compact_boundary": 1}))
        self.assertEqual(self.convert({"type": "system", "subtype": "stop_hook_summary"}).stats,
                         Counter({"system/stop_hook_summary": 1}))
        self.assertEqual(self.convert({"type": "system"}).stats, Counter({"system": 1}))
        end = self.convert({"type": "system", "subtype": "turn_duration", "durationMs": 77}).events[0]
        self.assertEqual((end.kind, end.payload["reason"], end.payload["duration_ms"]), ("turn_end", "completed", 77))
        self.assertIsNone(self.convert({"type": "system", "subtype": "turn_duration"}).events[0].payload["duration_ms"])

    def test_error_level_makes_an_error_event(self):
        out = self.convert({"type": "system", "subtype": "api_error", "level": "error", "content": "boom"})
        self.assertEqual((out.events[0].kind, out.events[0].payload["text"]), ("error", "boom"))
        none = self.convert({"type": "system", "subtype": "api_error", "level": "error"})
        self.assertEqual(none.quarantines[0].safe_meta, {"type": "system/error", "missing": ["text"]})

    def test_turn_duration_wins_over_error_level(self):
        out = self.convert({"type": "system", "subtype": "turn_duration", "level": "error", "durationMs": 1})
        self.assertEqual(out.events[0].kind, "turn_end")

    def test_unknown_type_non_object_and_missing_type(self):
        self.assertEqual(self.convert({"type": "brand-new"}).quarantines[0].safe_meta, {"type": "brand-new"})
        self.assertEqual(self.convert(["x"]).quarantines[0].safe_meta, {"type": "<non-object>"})
        self.assertEqual(self.convert({"sessionId": "s"}).quarantines[0].safe_meta,
                         {"type": "<none>", "missing": ["type"]})

    def test_assistant_block_types(self):
        def assistant(block):
            return self.convert({"type": "assistant", "message": {"content": [block], "id": "m"}})

        self.assertEqual(assistant({"type": "thinking", "thinking": "x"}).stats, Counter({"assistant/thinking": 1}))
        odd = assistant({"type": "server_tool_use", "id": "x"})
        self.assertEqual(odd.quarantines[0].safe_meta, {"type": "assistant", "block_type": "server_tool_use"})
        no_id = assistant({"type": "tool_use", "name": "Bash", "input": {}})
        self.assertEqual(no_id.quarantines[0].safe_meta, {"type": "assistant/tool_use", "missing": ["call_id"]})
        no_name = assistant({"type": "tool_use", "id": "t", "input": {}})
        self.assertEqual(no_name.quarantines[0].safe_meta["missing"], ["name"])
        no_text = assistant({"type": "text"})
        self.assertEqual(no_text.quarantines[0].safe_meta["missing"], ["text"])
        no_content = self.convert({"type": "assistant", "message": {}})
        self.assertEqual(no_content.quarantines[0].safe_meta, {"type": "assistant", "missing": ["content"]})

    def test_assistant_content_may_be_a_plain_string(self):
        out = self.convert({"type": "assistant", "message": {"content": "plain", "stop_reason": "end_turn"}})
        self.assertEqual((out.events[0].payload["text"], out.events[0].payload["final"]), ("plain", True))

    def test_tool_result_without_tool_use_id_is_quarantined(self):
        out = self.convert({"type": "user", "message": {"content": [{"type": "tool_result", "content": "x"}]}})
        self.assertEqual(out.quarantines[0].safe_meta, {"type": "user/tool_result", "missing": ["call_id"]})

    def test_format_version_is_reported(self):
        self.assertEqual(self.convert({"type": "mode", "version": "2.1.311"}).format_version, "2.1.311")
        self.assertIsNone(self.convert({"type": "mode"}).format_version)

    def test_args_summary_prefers_the_command_then_a_short_field(self):
        def summary(inp, name="Bash"):
            out = self.convert({"type": "assistant", "message": {"content": [
                {"type": "tool_use", "id": "t", "name": name, "input": inp}]}})
            return out.events[0].payload["args_summary"]

        self.assertEqual(summary({"command": "ls -la", "description": "list"}), "ls -la")
        self.assertEqual(summary({"file_path": "/a/b.py", "old_string": "BIG" * 100}, "Edit"), "/a/b.py")
        self.assertEqual(summary({"weird": 1}), '{"weird":1}')
        self.assertEqual(summary("not a dict"), "")


class ScanTest(unittest.TestCase):
    def test_scan_record(self):
        adapter = ClaudeCodeAdapter()
        info = adapter.scan_record({"sessionId": "s1", "cwd": "/p", "version": "2.1.311"})
        self.assertEqual((info.native_id, info.cwd, info.version), ("s1", "/p", "2.1.311"))
        self.assertEqual(adapter.scan_record({"type": "queue-operation"}).native_id, None)
        self.assertEqual(adapter.scan_record("junk").cwd, None)

    def test_fallback_session_id(self):
        adapter = ClaudeCodeAdapter()
        uid = "0192a3b4-c5d6-7e8f-9012-3456789abcde"
        self.assertEqual(adapter.fallback_session_id(f"/r/-p/{uid}.jsonl"), uid)
        self.assertEqual(adapter.fallback_session_id(f"/r/-p/{uid}/subagents/agent-abc123.jsonl"), uid)   # 親ディレクトリ名
        self.assertIsNone(adapter.fallback_session_id("/r/-p/not-a-uuid.jsonl"))
        self.assertIsNone(adapter.fallback_session_id("/r/-p/xyz/subagents/agent-abc123.jsonl"))


if __name__ == "__main__":
    unittest.main()
