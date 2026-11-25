"""Codex アダプタ：変換表（§7.2）・kind 別の必須キー・DD-06 の終了コード規則・許可リスト・バッチ境界。"""

import json
import unittest
from collections import Counter
from unittest import mock

import helpers
from ai_companion.adapters.base import LineBuilder
from ai_companion.adapters.codex import CodexAdapter
from ai_companion.normalize.events import Line
from helpers import synth


def run_adapter(data: bytes, adapter: CodexAdapter | None = None, end: bool = True):
    """壊れた JSON の行は飛ばす（解析は取込の役割）。戻り値は (各行の出力, バッチ終了時の件数)。"""
    adapter = adapter or CodexAdapter()
    adapter.begin_batch()
    outputs = []
    for start, stop in helpers.line_offsets(data):
        try:
            record = json.loads(data[start:stop - 1])
        except ValueError:
            continue
        outputs.append(adapter.convert(Line(start, stop, record, f"src:t#1:{start}-{stop}")))
    return outputs, (adapter.end_batch() if end else Counter())


def events_of(outputs, kind=None):
    return [e for o in outputs for e in o.events if kind is None or e.kind == kind]


def stats_of(outputs, extra=None) -> Counter:
    total = Counter(extra or {})
    for o in outputs:
        total.update(o.stats)
    return total


def quarantines_of(outputs):
    return [q for o in outputs for q in o.quarantines]


class BasicConversionTest(unittest.TestCase):
    def setUp(self):
        self.outputs, self.end = run_adapter(helpers.read_fixture("codex_basic.jsonl"))
        self.events = events_of(self.outputs)

    def kinds(self):
        return Counter(e.kind for e in self.events)

    def test_kinds(self):
        self.assertEqual(self.kinds(), Counter({
            "session_meta": 4, "turn_start": 1, "user_message": 1, "assistant_message": 2, "tool_call": 1,
            "tool_result": 1, "usage": 1, "turn_end": 1}))
        self.assertEqual(quarantines_of(self.outputs), [])

    def test_records_that_are_not_stored_are_counted_by_original_record_name(self):
        self.assertEqual(stats_of(self.outputs, self.end), Counter({
            "response_item/message": 2,          # developer の注入と agents_md の注入
            "response_item/reasoning": 1,
            "event_msg/token_count": 1,           # token_usage_record と同じ使用量（DD-07）
            "event_msg/item_completed": 1,        # AgentMessage（他の種別と重複）
        }))

    def test_nothing_outside_the_allow_list_is_taken(self):
        text = json.dumps([e.payload for e in self.events], ensure_ascii=False)
        for marker in synth.MARKERS:     # アカウント系 ID・commit_hash・repository_url・指示文
            self.assertNotIn(marker, text, marker)

    def test_every_event_has_the_common_keys_and_required_keys(self):
        from ai_companion.normalize.events import COMMON_KEYS, REQUIRED_KEYS
        for event in self.events:
            for key in COMMON_KEYS + REQUIRED_KEYS[event.kind]:
                self.assertIn(key, event.payload, f"{event.kind}.{key}")
            self.assertIs(event.payload["sidechain"], False)
            self.assertIsNone(event.payload["uuid"])

    def test_session_meta_allow_list(self):
        metas = events_of(self.outputs, "session_meta")
        first = metas[0].payload
        self.assertEqual(
            {k: v for k, v in first.items() if k not in ("sidechain", "uuid", "turn_id")},
            {"cwd": helpers.PROJECT_A, "cli_version": "0.169.0", "originator": "codex-tui", "source": "vscode",
             "model_provider": "openai", "git_branch": "sample-branch"})
        turn_context = metas[1].payload
        self.assertEqual(turn_context["model"], "gpt-6-luna")
        self.assertEqual(turn_context["effort"], "max")
        self.assertEqual(turn_context["approval_policy"], "never")
        self.assertEqual(turn_context["sandbox_policy_type"], "danger-full-access")
        self.assertEqual(turn_context["cwd"], helpers.PROJECT_A)
        self.assertIsNotNone(turn_context["turn_id"])
        self.assertEqual(set(metas[2].payload) - {"sidechain", "uuid", "turn_id"}, {"cwd"})   # world_state
        self.assertEqual(metas[2].payload["cwd"], helpers.PROJECT_A)
        self.assertEqual(metas[3].payload["cwd"], helpers.PROJECT_A)                           # thread_settings_applied

    def test_messages(self):
        user = events_of(self.outputs, "user_message")[0].payload
        self.assertEqual(user["text"], "テストを実行して結果を教えて。")
        self.assertIs(user["final"], False)
        flags = [e.payload["final"] for e in events_of(self.outputs, "assistant_message")]
        self.assertEqual(flags, [False, True])   # phase が final_answer のものだけ最終応答

    def test_tool_call_and_result(self):
        call = events_of(self.outputs, "tool_call")[0].payload
        self.assertEqual(call["name"], "exec")
        self.assertTrue(call["call_id"].startswith("call_"))
        self.assertEqual(call["args_summary"], "python3 -m unittest")
        result = events_of(self.outputs, "tool_result")[0].payload
        self.assertEqual(result["call_id"], call["call_id"])
        self.assertEqual((result["exit_codes"], result["exit_code"], result["outcome"]), ([0], 0, "success"))
        self.assertEqual(result["statuses"], ["completed"])
        self.assertEqual(result["durations_ms"], [12])
        self.assertTrue(result["body"].startswith("Ran 3 tests"))
        self.assertEqual(result["cwd"], helpers.PROJECT_A)        # file:// は外す
        self.assertRegex(result["ref"], r"^src:t#1:\d+-\d+$")

    def test_usage_comes_from_token_usage_record_only(self):
        usage = events_of(self.outputs, "usage")
        self.assertEqual(len(usage), 1)
        self.assertEqual(usage[0].payload["tokens"]["input_tokens"], 100)
        self.assertEqual(usage[0].payload["tokens"]["total_tokens"], 120)
        self.assertTrue(usage[0].payload["message_id"].startswith("resp_"))

    def test_turns(self):
        start = events_of(self.outputs, "turn_start")[0].payload
        end = events_of(self.outputs, "turn_end")[0].payload
        self.assertEqual((start["reason"], start["duration_ms"]), (None, None))
        self.assertEqual((end["reason"], end["duration_ms"]), ("completed", 4200))
        self.assertEqual(start["turn_id"], end["turn_id"])

    def test_occurred_at_is_utc_iso_with_milliseconds(self):
        for event in self.events:
            self.assertRegex(event.occurred_at, r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")

    def test_conversion_is_deterministic(self):
        again, _ = run_adapter(helpers.read_fixture("codex_basic.jsonl"))
        self.assertEqual([(e.kind, e.payload) for e in events_of(again)], [(e.kind, e.payload) for e in self.events])


class UserMessageJudgementTest(unittest.TestCase):
    def convert_message(self, role, provenance_types, content="本文"):
        payload = {"type": "message", "role": role, "content": [{"type": "input_text", "text": content}]}
        if provenance_types is not None:
            payload["internal_chat_message_metadata_passthrough"] = {
                "content_item_metadata": [{"provenance": {"type": t}} for t in provenance_types]}
        record = helpers.codex_record("response_item", payload)
        adapter = CodexAdapter()
        adapter.begin_batch()
        return adapter.convert(Line(0, 10, record, "ref"))

    def test_human_user_message(self):
        out = self.convert_message("user", ["user"])
        self.assertEqual([e.kind for e in out.events], ["user_message"])

    def test_injected_user_messages_are_counted_not_stored(self):
        for provenance in ("agents_md", "harness", "skills", "tool"):
            out = self.convert_message("user", [provenance])
            self.assertEqual((out.events, out.stats), ([], Counter({"response_item/message": 1})), provenance)

    def test_developer_messages_are_counted_not_stored(self):
        out = self.convert_message("developer", ["harness"])
        self.assertEqual((out.events, out.stats), ([], Counter({"response_item/message": 1})))

    def test_mixed_provenance_and_missing_provenance_are_quarantined_not_dropped(self):
        mixed = self.convert_message("user", ["agents_md", "user"])
        self.assertEqual(mixed.events, [])
        self.assertEqual(mixed.quarantines[0].reason, "unknown_format")
        self.assertEqual(mixed.quarantines[0].safe_meta["variant"], "mixed_provenance")
        missing = self.convert_message("user", None)
        self.assertEqual(missing.quarantines[0].safe_meta, {"type": "response_item/message", "missing": ["provenance"]})

    def test_unknown_role_is_quarantined_without_the_raw_value_if_it_is_not_an_identifier(self):
        out = self.convert_message("system", ["user"])
        self.assertEqual(out.quarantines[0].safe_meta["variant"], "role:system")
        odd = self.convert_message("sys tem /home/x", ["user"])
        self.assertEqual(odd.quarantines[0].safe_meta["variant"], "role:<invalid>")


class ExitCodeRulesTest(unittest.TestCase):
    """DD-06：exit_codes は付いた CommandExecution の順 exit_code は最初の 0 以外（すべて 0 なら 0）。"""

    def test_three_commands_zero_one_zero(self):
        outputs, end = run_adapter(helpers.read_fixture("codex_multi_command.jsonl"))
        results = events_of(outputs, "tool_result")
        first = results[0].payload
        self.assertEqual(first["exit_codes"], [0, 1, 0])
        self.assertEqual(first["exit_code"], 1)
        self.assertEqual(first["outcome"], "failed")
        self.assertEqual(first["statuses"], ["completed", "failed", "completed"])
        self.assertEqual(first["durations_ms"], [12, 12, 12])

    def test_function_call_output_has_no_exit_codes(self):
        outputs, _ = run_adapter(helpers.read_fixture("codex_multi_command.jsonl"))
        last = events_of(outputs, "tool_result")[-1].payload
        self.assertEqual((last["exit_codes"], last["exit_code"], last["outcome"]), ([], None, "unknown"))
        self.assertEqual(last["body"], "hi")

    def test_call_without_output_makes_no_tool_result_and_stray_command_is_orphan(self):
        outputs, end = run_adapter(helpers.read_fixture("codex_multi_command.jsonl"))
        self.assertEqual(len(events_of(outputs, "tool_call")), 3)
        self.assertEqual(len(events_of(outputs, "tool_result")), 2)          # 出力のない呼出は tool_result を作らない
        self.assertEqual(stats_of(outputs, end)["orphan_exec"], 1)           # 呼出のない CommandExecution
        self.assertEqual(quarantines_of(outputs), [])                         # 隔離ではなく件数だけ（§7.5）

    def test_all_zero_is_success(self):
        log = synth.CodexLog("zeros")
        call = log.tool_call("x")
        log.command_execution(0)
        log.command_execution(0)
        log.tool_output(call, "ok")
        outputs, _ = run_adapter(log.bytes())
        result = events_of(outputs, "tool_result")[0].payload
        self.assertEqual((result["exit_codes"], result["exit_code"], result["outcome"]), ([0, 0], 0, "success"))

    def test_first_nonzero_wins_over_a_later_one(self):
        log = synth.CodexLog("nonzero")
        call = log.tool_call("x")
        for code in (0, 127, 1):
            log.command_execution(code)
        log.tool_output(call, "ok")
        result = events_of(run_adapter(log.bytes())[0], "tool_result")[0].payload
        self.assertEqual((result["exit_codes"], result["exit_code"]), ([0, 127, 1], 127))

    def test_a_call_with_no_command_executions_is_unknown(self):
        log = synth.CodexLog("noexec")
        call = log.tool_call("x")
        log.tool_output(call, "ok")
        result = events_of(run_adapter(log.bytes())[0], "tool_result")[0].payload
        self.assertEqual((result["exit_codes"], result["exit_code"], result["outcome"]), ([], None, "unknown"))

    def test_batch_boundary_inside_a_call_makes_the_attached_commands_orphans(self):
        data = helpers.read_fixture("codex_multi_command.jsonl")
        spans = helpers.line_offsets(data)
        first = data[:spans[5][1]]       # 呼出 + CommandExecution 2 件まで
        rest = data[spans[5][1]:]
        out1, end1 = run_adapter(first)
        self.assertEqual(events_of(out1, "tool_result"), [])
        self.assertEqual(end1["orphan_exec"], 2)                     # 出力が来ていない呼出へ付けた分
        out2, end2 = run_adapter(rest)
        result = events_of(out2, "tool_result")[0].payload
        self.assertEqual((result["exit_codes"], result["outcome"]), ([], "unknown"))   # 次のバッチの tool_result は unknown
        self.assertEqual(stats_of(out2, end2)["orphan_exec"], 1 + 1)  # 3 件目と呼出のない 1 件

    def test_adapter_state_does_not_carry_over_between_batches(self):
        log = synth.CodexLog("carry")
        call = log.tool_call("x")
        log.command_execution(1)
        out1, end1 = run_adapter(log.bytes())
        self.assertEqual(end1["orphan_exec"], 1)
        late = synth.CodexLog("carry")
        late.tool_output(call, "late")
        out2, _ = run_adapter(late.bytes())
        self.assertEqual(events_of(out2, "tool_result")[0].payload["outcome"], "unknown")

    def test_parallel_calls_attach_to_the_last_opened_call(self):
        log = synth.CodexLog("parallel")
        first = log.tool_call("a")
        second = log.tool_call("b")
        log.command_execution(1)
        log.tool_output(first, "A")
        log.tool_output(second, "B")
        results = {e.payload["call_id"]: e.payload for e in events_of(run_adapter(log.bytes())[0], "tool_result")}
        self.assertEqual(results[first]["exit_codes"], [])
        self.assertEqual(results[second]["exit_codes"], [1])

    def test_command_execution_without_exit_code_is_quarantined(self):
        log = synth.CodexLog("noexit")
        call = log.tool_call("x")
        log.command_execution(0)
        log.rows[-1]["payload"]["item"].pop("exit_code")
        log.tool_output(call, "ok")
        outputs, _ = run_adapter(log.bytes())
        self.assertEqual(quarantines_of(outputs)[0].safe_meta["missing"], ["exit_code"])
        self.assertEqual(events_of(outputs, "tool_result")[0].payload["outcome"], "unknown")


class InterruptedTest(unittest.TestCase):
    def test_turn_aborted_is_turn_end_interrupted_without_task_complete(self):
        outputs, _ = run_adapter(helpers.read_fixture("codex_interrupted.jsonl"))
        ends = events_of(outputs, "turn_end")
        self.assertEqual(len(ends), 1)
        self.assertEqual(ends[0].payload["reason"], "interrupted")
        self.assertIsNone(ends[0].payload["duration_ms"])
        self.assertEqual(len(events_of(outputs, "turn_start")), 1)


class ReplayKnownCodexQuarantineTest(helpers.CompanionCase):
    def test_replay_resolves_known_record_quarantines_without_changing_events_or_jobs(self):
        self.init()
        session = synth.fake_uuid("replay-known-codex")
        records = [
            {"type": "session_meta", "payload": {"id": session, "cwd": helpers.PROJECT_A}},
            {"type": "CollabAgentToolCall"},
            {"type": "SubAgentActivity"},
            {"type": "agent_message"},
            {"type": "inter_agent_communication_metadata"},
            {"type": "event_msg", "payload": {"type": "item_completed", "item": {"type": "FileChange"}}},
        ]
        data = b"".join(json.dumps(row).encode() + b"\n" for row in records)
        path = self.stage_codex(data, session=session)
        original = CodexAdapter.convert
        known = {"CollabAgentToolCall", "SubAgentActivity", "agent_message", "inter_agent_communication_metadata"}

        def old_convert(adapter, line):
            record = line.record
            rtype = record.get("type") if isinstance(record, dict) else None
            payload = record.get("payload", {}) if isinstance(record, dict) else {}
            if rtype in known or (rtype == "event_msg" and payload.get("item", {}).get("type") == "FileChange"):
                builder = LineBuilder()
                builder.quarantine("unknown_format", {"type": rtype})
                return builder.out
            return original(adapter, line)

        with mock.patch.object(CodexAdapter, "convert", old_convert):
            self.ok("run")
        sid = self.source_id(path)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM quarantine WHERE resolved_at IS NULL"), 5)
        before = (self.scalar("SELECT COUNT(*) FROM events"), self.scalar("SELECT COUNT(*) FROM review_jobs"))
        output = self.ok("replay", "--source", sid)
        self.assertIn("quarantine_resolved=5", output)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM quarantine WHERE resolved_at IS NULL"), 0)
        self.assertEqual((self.scalar("SELECT COUNT(*) FROM events"), self.scalar("SELECT COUNT(*) FROM review_jobs")), before)
        self.assertEqual(CodexAdapter().parser_version, "codex-1")


class QuarantineRulesTest(unittest.TestCase):
    def convert(self, record):
        adapter = CodexAdapter()
        adapter.begin_batch()
        return adapter.convert(Line(0, 5, record, "ref"))

    def test_unknown_type_is_quarantined_with_its_name(self):
        out = self.convert({"type": "future_record_kind", "payload": {"type": "x"}})
        self.assertEqual((out.events, out.quarantines[0].reason, out.quarantines[0].safe_meta),
                         ([], "unknown_format", {"type": "future_record_kind"}))

    def test_unknown_names_that_are_not_identifiers_are_not_recorded(self):
        out = self.convert({"type": "has space/and slash", "payload": {}})
        self.assertEqual(out.quarantines[0].safe_meta, {"type": "<invalid>"})

    def test_unknown_payload_types(self):
        for record, name in (
            ({"type": "event_msg", "payload": {"type": "brand_new"}}, "event_msg/brand_new"),
            ({"type": "response_item", "payload": {"type": "web_search_call"}}, "response_item/web_search_call"),
        ):
            out = self.convert(record)
            self.assertEqual(out.quarantines[0].safe_meta, {"type": name}, name)

    def test_unknown_item_completed_type(self):
        out = self.convert({"type": "event_msg", "payload": {"type": "item_completed", "item": {"type": "FileChange"}}})
        self.assertEqual(out.quarantines, [])
        self.assertEqual(out.stats, {"event_msg/item_completed": 1})

    def test_known_collaboration_records_are_counted_only(self):
        records = (
            {"type": "CollabAgentToolCall"},
            {"type": "SubAgentActivity"},
            {"type": "agent_message"},
            {"type": "inter_agent_communication_metadata"},
            {"type": "response_item", "payload": {"type": "CollabAgentToolCall"}},
            {"type": "response_item", "payload": {"type": "SubAgentActivity"}},
            {"type": "response_item", "payload": {"type": "agent_message"}},
            {"type": "response_item", "payload": {"type": "inter_agent_communication_metadata"}},
        )
        for record in records:
            with self.subTest(record=record):
                out = self.convert(record)
                self.assertEqual(out.events, [])
                self.assertEqual(out.quarantines, [])
                self.assertEqual(sum(out.stats.values()), 1)

    def test_not_an_object_and_missing_type_and_missing_payload(self):
        self.assertEqual(self.convert(["a"]).quarantines[0].safe_meta, {"type": "<non-object>"})
        self.assertEqual(self.convert({"payload": {}}).quarantines[0].safe_meta, {"type": "<none>", "missing": ["type"]})
        self.assertEqual(self.convert({"type": "event_msg"}).quarantines[0].safe_meta,
                         {"type": "event_msg", "missing": ["payload"]})

    def test_required_keys_missing_names_the_keys(self):
        cases = {
            "name": {"type": "function_call", "call_id": "c", "arguments": "{}"},
            "call_id": {"type": "function_call", "name": "shell", "arguments": "{}"},
        }
        for missing, payload in cases.items():
            out = self.convert({"type": "response_item", "payload": payload})
            self.assertEqual((out.events, out.quarantines[0].safe_meta),
                             ([], {"type": "response_item/function_call", "missing": [missing]}), missing)
        both = self.convert({"type": "response_item", "payload": {"type": "custom_tool_call"}})
        self.assertEqual(both.quarantines[0].safe_meta["missing"], ["call_id", "name"])
        output = self.convert({"type": "response_item", "payload": {"type": "custom_tool_call_output"}})
        self.assertEqual(output.quarantines[0].safe_meta["missing"], ["call_id"])

    def test_message_without_content_and_usage_without_numbers(self):
        msg = self.convert({"type": "response_item", "payload": {
            "type": "message", "role": "assistant"}})
        self.assertEqual(msg.quarantines[0].safe_meta, {"type": "response_item/message", "missing": ["text"]})
        usage = self.convert({"type": "token_usage_record", "payload": {"usage": {"note": "text only"}}})
        self.assertEqual(usage.quarantines[0].safe_meta, {"type": "token_usage_record", "missing": ["tokens"]})

    def test_nullable_keys_do_not_cause_quarantine(self):
        out = self.convert({"type": "event_msg", "payload": {"type": "task_started"}})
        self.assertEqual(out.quarantines, [])
        self.assertIsNone(out.events[0].payload["turn_id"])

    def test_unparsable_timestamp_gives_null_occurred_at(self):
        out = self.convert({"type": "event_msg", "timestamp": "not a time", "payload": {"type": "task_started"}})
        self.assertIsNone(out.events[0].occurred_at)
        out = self.convert({"type": "event_msg", "timestamp": "2026-01-01T09:00:00+09:00",
                            "payload": {"type": "task_started"}})
        self.assertEqual(out.events[0].occurred_at, "2026-01-01T00:00:00.000Z")


class ScanTest(unittest.TestCase):
    def test_scan_record_extracts_id_cwd_and_version(self):
        adapter = CodexAdapter()
        meta = adapter.scan_record({"type": "session_meta", "payload": {"id": "abc", "cwd": "/p", "cli_version": "1"}})
        self.assertEqual((meta.native_id, meta.cwd, meta.version), ("abc", "/p", "1"))
        self.assertEqual(adapter.scan_record({"type": "turn_context", "payload": {"cwd": "/q"}}).cwd, "/q")
        self.assertEqual(adapter.scan_record({"type": "world_state", "payload": {"state": {"environments": {
            "environments": {"local": {"cwd": "/w"}}}}}}).cwd, "/w")
        self.assertEqual(adapter.scan_record({"type": "event_msg", "payload": {
            "type": "thread_settings_applied", "thread_settings": {"cwd": "/t"}}}).cwd, "/t")
        self.assertEqual(adapter.scan_record({"type": "event_msg", "payload": {
            "type": "item_completed", "item": {"cwd": "file:///i"}}}).cwd, "file:///i")
        self.assertEqual(adapter.scan_record({"type": "event_msg", "payload": {"type": "task_started"}}).cwd, None)
        self.assertEqual(adapter.scan_record("junk").native_id, None)

    def test_fallback_session_id_is_the_uuid_at_the_end_of_the_file_name(self):
        adapter = CodexAdapter()
        uid = "0192a3b4-c5d6-7e8f-9012-3456789abcde"
        self.assertEqual(adapter.fallback_session_id(f"/r/2026/01/01/rollout-2026-01-01T00-00-00-{uid}.jsonl"), uid)
        self.assertIsNone(adapter.fallback_session_id("/r/2026/01/01/rollout-without-id.jsonl"))


if __name__ == "__main__":
    unittest.main()
