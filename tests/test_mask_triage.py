"""AIDD-013: observation masking, triage boundaries, and fixed-corpus labels."""

import json
import unittest
from collections import Counter
from pathlib import Path

from ai_companion.compress.mask import mask_tool_result
from ai_companion.compress.triage import evaluate_segment
from ai_companion.adapters.claude_code import ClaudeCodeAdapter
from ai_companion.normalize.events import Line


class MaskTest(unittest.TestCase):
    def test_one_huge_line_and_multiline_use_same_or_limit(self):
        for body in ("x" * 100, "one\ntwo\nthree"):
            with self.subTest(body=body[:12]):
                result = mask_tool_result({"body": body, "outcome": "success", "ref": "source#1:0-3"},
                                          max_lines=2, max_bytes=8)
                self.assertEqual(result["body"], "[tool output masked: " + str(body.count("\n") + 1) + " lines]")
                self.assertEqual(result["ref"], "source#1:0-3")

    def test_trailing_lf_is_not_counted_as_an_extra_line(self):
        result = mask_tool_result({"body": "first\nsecond\n", "outcome": "success"}, max_bytes=1)
        self.assertEqual(result["line_count"], 2)
        self.assertEqual(result["masked_output"], "[tool output masked: 2 lines]")

    def test_unknown_preserves_available_content(self):
        source = "warning\n" + "x" * 100
        result = mask_tool_result({"body": source, "outcome": "unknown", "ref": "r"}, max_bytes=1)
        self.assertEqual(result["body"], source)
        self.assertEqual(result["outcome"], "unknown")
        self.assertEqual(result["ref"], "r")

    def test_failed_without_error_lines_keeps_head_instead_of_masking(self):
        result = mask_tool_result({"body": "a\nb\nc", "outcome": "failed"}, max_lines=2)
        self.assertEqual(result["body"], "a\nb")

    def test_normal_sized_failed_result_gets_signature_for_recurrence(self):
        payload = {"body": "ERROR E100: missing configuration", "outcome": "failed"}
        normalized = mask_tool_result(payload)
        self.assertEqual(normalized["body"], payload["body"])
        self.assertEqual(normalized["error_lines"], [payload["body"]])
        self.assertEqual(normalized["error_signature"], "ERROR E100: missing configuration")
        event = {"kind": "tool_result", "payload": normalized}
        triage = evaluate_segment([event], other_session_signatures=Counter({normalized["error_signature"]: 2}))
        self.assertIn("recurrence", triage["reasons"])

    def test_persisted_output_uses_preview_byte_count_not_source_size(self):
        result = mask_tool_result({
            "body": "<persisted-output>\npreview-π\n</persisted-output>\n/path/to/tool-results/id.txt",
            "outcome": "success", "persisted_output_size": 9000,
        })
        preview = "preview-π"
        self.assertEqual(result["body"], preview)
        self.assertEqual(result["byte_count"], len(preview.encode("utf-8")))
        self.assertEqual(result["persisted_output_size"], 9000)
        self.assertNotIn("tool-results", result["body"])

    def test_claude_adapter_keeps_only_valid_persisted_size(self):
        adapter = ClaudeCodeAdapter()
        for size, expected in ((9000, 9000), (-1, None), (True, None), ("9000", None)):
            rec = {
                "type": "user", "uuid": "u", "cwd": "/home/user/dir1", "origin": {"kind": "peer"},
                "message": {"content": [{"type": "tool_result", "tool_use_id": "call", "content": "preview"}]},
                "toolUseResult": {"persistedOutputSize": size},
            }
            out = adapter.convert(Line(0, 1, rec, "source#1:0-1"))
            payload = next(e.payload for e in out.events if e.kind == "tool_result")
            self.assertEqual(payload.get("persisted_output_size"), expected)


class TriageTest(unittest.TestCase):
    def test_single_correction_is_protected_without_recurrence(self):
        result = evaluate_segment([
            {"kind": "user_message", "payload": {"text": "違う。release target を使う"}},
        ])
        self.assertTrue(result["candidate"])
        self.assertIn("user_correction", result["reasons"])
        self.assertNotIn("recurrence", result["reasons"])

    def test_recurrence_requires_two_other_sessions(self):
        event = {"kind": "tool_result", "payload": {"outcome": "failed", "error_signature": "E100"}}
        self.assertFalse(evaluate_segment([event], other_session_signatures=Counter(E100=1))["candidate"])
        result = evaluate_segment([event], other_session_signatures=Counter(E100=2))
        self.assertFalse(result["candidate"])  # recurrence weight alone remains below score 3
        self.assertIn("recurrence", result["reasons"])

    def test_distinct_error_signatures_are_candidates_without_novelty(self):
        events = [
            {"kind": "tool_result", "payload": {"outcome": "failed", "error_signature": "ERROR E100"}},
            {"kind": "tool_result", "payload": {"outcome": "failed", "error_signature": "ERROR E200"}},
        ]
        result = evaluate_segment(events, novelty=False)
        self.assertTrue(result["candidate"])
        self.assertEqual(result["score"], 3)
        self.assertIn("distinct_error_signatures", result["reasons"])

    def test_resolution_requires_the_same_command(self):
        events = [
            {"kind": "tool_call", "payload": {"name": "Bash", "args_summary": "make build", "call_id": "a"}},
            {"kind": "tool_result", "payload": {"call_id": "a", "outcome": "failed"}},
            {"kind": "tool_call", "payload": {"name": "Bash", "args_summary": "make release", "call_id": "b"}},
            {"kind": "tool_result", "payload": {"call_id": "b", "outcome": "success"}},
        ]
        result = evaluate_segment(events)
        self.assertNotIn("error_resolved", result["reasons"])

    def test_resolution_requires_success_after_failure(self):
        events = [
            {"kind": "tool_call", "payload": {"name": "Bash", "args_summary": "make build", "call_id": "a"}},
            {"kind": "tool_result", "payload": {"call_id": "a", "outcome": "success"}},
            {"kind": "tool_call", "payload": {"name": "Bash", "args_summary": "make build", "call_id": "b"}},
            {"kind": "tool_result", "payload": {"call_id": "b", "outcome": "failed"}},
        ]
        result = evaluate_segment(events)
        self.assertNotIn("error_resolved", result["reasons"])

    def test_owner_utterance_makes_candidate_and_adds_eight(self):   # AIDD-047
        long = evaluate_segment([{"kind": "user_message", "payload": {"text": "この設定の方針を決めたので覚えておいて"}}])
        short = evaluate_segment([{"kind": "user_message", "payload": {"text": "今日はいい天気ですね。"}}])
        self.assertTrue(long["candidate"])
        self.assertIn("owner_utterance", long["reasons"])
        self.assertEqual(long["score"], 8)
        self.assertFalse(short["candidate"])
        self.assertNotIn("owner_utterance", short["reasons"])

    def test_chitchat_skips_and_repetition_alone_does_not_select(self):
        chat = evaluate_segment([{"kind": "user_message", "payload": {"text": "hello"}}])
        repeated = evaluate_segment([
            {"kind": "tool_call", "payload": {"name": "test", "args_summary": "tests"}},
            {"kind": "tool_result", "payload": {"outcome": "success"}},
        ])
        self.assertFalse(chat["candidate"])
        self.assertIn("skipped", chat["reasons"])
        self.assertFalse(repeated["candidate"])

    def test_fixed_corpus_is_synthetic_and_has_no_threshold(self):
        root = Path(__file__).resolve().parents[1]
        corpus = json.loads((root / "scripts/fixtures/eval_corpus.json").read_text())
        self.assertFalse(corpus["provenance"]["real_logs_used"])
        self.assertIsNone(corpus["acceptance_thresholds"])
        cases = {case["id"]: case for case in corpus["cases"]}
        for case_id in ("single_correction", "repeated_harmless_output", "similar_distinct_errors",
                        "similar_distinct_errors_shared_prefix", "successful_workaround"):
            self.assertIn(case_id, cases)
        self.assertTrue(cases["single_correction"]["expected"]["triage_candidate"])
        self.assertFalse(cases["repeated_harmless_output"]["expected"]["triage_candidate"])

    def test_evaluator_measures_source_mask_template_and_closed_digest_segments(self):
        from scripts.fixtures.evaluate_triage import evaluate

        report = evaluate()
        self.assertEqual(report["false_skip"]["count"], 0)
        self.assertEqual(report["false_skip"]["case_ids"], [])
        self.assertEqual(report["false_candidate"]["count"], 0)
        self.assertEqual(report["false_candidate"]["non_candidate_case_denominator"], 1)
        self.assertEqual(report["false_aggregation"]["status"], "measured")
        self.assertEqual(report["false_aggregation"]["count"], 0)
        self.assertEqual(report["template_integration"]["status"], "executed")
        self.assertEqual(report["important_fact_reproduction"]["C_mask_template_triage"]["status"],
                         "partially_measured")
        self.assertEqual(report["false_skip"]["candidate_cases_expected"], 4)
        self.assertEqual(report["false_skip"]["candidate_case_denominator"], 3)
        self.assertEqual(report["important_fact_reproduction"]["C_mask_template_triage"]["recovered"], 8)
        c_total = report["important_fact_reproduction"]["C_mask_template_triage"]
        self.assertEqual(c_total["total"], 10)
        self.assertEqual(c_total["candidate_cases_unmeasured"], [])
        self.assertEqual(report["false_skip"]["unmeasured_candidate_cases"], [])
        self.assertFalse(report["novelty"]["assumed_novel"])
        cases = {case["id"]: case for case in report["cases"]}
        for case in cases.values():
            facts = case["important_fact_reproduction"]
            self.assertEqual(facts["A_uncompressed"]["recovered"], facts["A_uncompressed"]["total"])
            self.assertEqual(facts["B_mask_only"]["recovered"], facts["B_mask_only"]["total"])
            self.assertEqual(case["template_integration"]["status"], "executed")
        single = cases["single_correction"]
        single_c = single["important_fact_reproduction"]["C_mask_template_triage"]
        digest = single_c["candidate_digest"]
        self.assertEqual(digest["status"], "measured")
        self.assertEqual((digest["recovered"], digest["total"]), (1, 3))
        self.assertIn("close_unfinished=True", digest["closure_assumption"])
        self.assertEqual(digest["missing_context"], False)
        self.assertEqual(digest["note"],
                         "missing_context is false under close_unfinished; "
                         "the closing signal is assumed, not observed")
        self.assertEqual(digest["missing"], ["command change"])
        self.assertTrue(single["triage"]["open_trailing_candidate"])
        self.assertTrue(single["triage"]["closed_candidate"] is True)  # AIDD-047: owner_utterance
        self.assertTrue(cases["single_correction"]["triage"]["open_trailing_segment"])
        harmless_c = cases["repeated_harmless_output"]["important_fact_reproduction"]["C_mask_template_triage"]
        self.assertEqual(harmless_c["candidate_digest"]["status"], "not_candidate")
        generated_views = harmless_c["generated_mask_template_views"]
        self.assertEqual(generated_views["status"], "generated_views_measured")
        self.assertEqual(generated_views["persistence"]["status"], "unmeasured")
        self.assertEqual(generated_views["mask_event_facts"]["recovered"], 3)
        self.assertEqual(generated_views["mask_event_facts"]["total"], 3)
        workaround_c = cases["successful_workaround"]["important_fact_reproduction"]["C_mask_template_triage"]
        self.assertEqual(workaround_c["candidate_digest"]["status"], "measured")
        self.assertEqual(workaround_c["candidate_digest"]["unobservable_under_digest_contract"], [])
        self.assertEqual(workaround_c["candidate_digest"]["recovered"], 3)
        harmless = cases["repeated_harmless_output"]["template_integration"]
        self.assertEqual(harmless["occurrences"], 41)
        errors = cases["similar_distinct_errors"]["template_integration"]
        self.assertEqual(len(errors["expected_error_signatures"]["E100"]), 1)
        self.assertEqual(len(errors["expected_error_signatures"]["E200"]), 1)
        self.assertNotEqual(errors["expected_error_signatures"]["E100"],
                            errors["expected_error_signatures"]["E200"])
        shared = cases["similar_distinct_errors_shared_prefix"]["template_integration"]
        self.assertEqual(shared["merged_expected_error_signatures"], [])
        self.assertEqual(len(shared["without_error_signature_control"]["merged_expected_error_signatures"]), 1)

    def test_digest_fact_assertions_reject_unlinked_or_unavailable_facts(self):
        from scripts.fixtures.evaluate_triage import _assert_digest_fact

        digest = {"goal": "make build", "attempts": ["Bash make build", "Bash make release"],
                  "outcome": "success", "key_correction": "release target",
                  "failures": [{"error_signature": "E100 missing config"}]}
        self.assertTrue(_assert_digest_fact([digest], {"type": "user_text_contains", "needle": "release"}))
        self.assertTrue(_assert_digest_fact([digest], {"type": "tool_call_exists", "command": "make release"}))
        self.assertFalse(_assert_digest_fact([digest], {"type": "last_tool_result", "outcome": "failed"}))
        self.assertFalse(_assert_digest_fact([digest], {"type": "error_line_contains",
                                                        "needles": ["E200", "invalid config"]}))
        self.assertIsNone(_assert_digest_fact([digest], {"type": "ordered_call_results", "steps": [
            {"command": "make build", "outcome": "failed"},
            {"command": "make release", "outcome": "success"},
        ]}))
        self.assertIsNone(_assert_digest_fact([digest], {"type": "tool_result_min_line_count", "count": 40}))

    def test_digest_ordered_call_results_use_segment_local_call_result_attempts(self):
        from scripts.fixtures.evaluate_triage import _assert_digest_fact

        digest = {"attempts": ["Bash validate --strict [result=failed]",
                               "Bash validate --lenient [result=success]"]}
        self.assertTrue(_assert_digest_fact([digest], {"type": "ordered_call_results", "steps": [
            {"command": "Bash validate --strict", "outcome": "failed"},
            {"command": "Bash validate --lenient", "outcome": "success"},
        ]}))
        split_segments = [{"attempts": ["Bash validate --strict [result=failed]"]},
                          {"attempts": ["Bash validate --lenient [result=success]"]}]
        self.assertFalse(_assert_digest_fact(split_segments, {"type": "ordered_call_results", "steps": [
            {"command": "Bash validate --strict", "outcome": "failed"},
            {"command": "Bash validate --lenient", "outcome": "success"},
        ]}))

    def test_fact_assertions_reject_wrong_order_speaker_and_call_pairing(self):
        from scripts.fixtures.evaluate_triage import _assert_fact

        ordered = {"type": "ordered_outcomes", "outcomes": ["failed", "success"]}
        reverse = [
            {"kind": "tool_result", "payload": {"outcome": "success"}},
            {"kind": "tool_result", "payload": {"outcome": "failed"}},
        ]
        self.assertFalse(_assert_fact(reverse, ordered))

        correction = {"type": "user_text_contains", "needle": "release"}
        assistant_only = [{"kind": "assistant_message", "payload": {"text": "Use release"}}]
        self.assertFalse(_assert_fact(assistant_only, correction))

        paired = {"type": "ordered_call_results", "steps": [
            {"command": "make build", "outcome": "failed"},
            {"command": "make release", "outcome": "success"},
        ]}
        mismatched = [
            {"kind": "tool_call", "payload": {"call_id": "a", "args_summary": "make release"}},
            {"kind": "tool_result", "payload": {"call_id": "a", "outcome": "failed"}},
            {"kind": "tool_call", "payload": {"call_id": "b", "args_summary": "make build"}},
            {"kind": "tool_result", "payload": {"call_id": "b", "outcome": "success"}},
        ]
        self.assertFalse(_assert_fact(mismatched, paired))


if __name__ == "__main__":
    unittest.main()
