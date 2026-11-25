"""P2 digest construction, project safety and idempotent persistence."""
import json
import tempfile
import unittest
from pathlib import Path

import helpers
from ai_companion.compress.digest import build_digest, process_session_events
from ai_companion.store import db, migrate
from ai_companion.store.digests import triage_events


class DigestTest(unittest.TestCase):
    def test_digest_contract_and_unknown_interrupted_outcome(self):
        events = [
            {"kind": "user_message", "payload": {"text": "Build feature"}, "ref": "safe#1"},
            {"kind": "tool_call", "payload": {"name": "edit", "args_summary": "file"}},
            {"kind": "turn_end", "payload": {"reason": "interrupted"}},
        ]
        digest = build_digest(events)
        self.assertEqual(set(digest), {"goal", "attempts", "outcome", "key_correction", "failures", "reusable_learning", "evidence_refs", "missing_context",
                                      "utterances", "final_report", "failed_count"})
        self.assertEqual(digest["outcome"], "unknown")
        self.assertEqual(digest["goal"], "Build feature")
        self.assertEqual(digest["evidence_refs"], ["safe#1"])

    def test_utterances_final_report_failed_count_and_ref_cap(self):   # AIDD-047
        events = [{"kind": "user_message", "payload": {"text": f"発話{i}" + "あ" * 420}, "ref": f"s#{i}"} for i in range(8)]
        events += [{"kind": "assistant_message", "payload": {"text": "途中", "final": False}},
                   {"kind": "assistant_message", "payload": {"text": "最終" + "い" * 1500, "final": True}},
                   {"kind": "tool_result", "payload": {"outcome": "failed"}}]
        events += [{"kind": "tool_call", "payload": {"name": "x"}, "ref": f"t#{i}"} for i in range(30)]
        digest = build_digest(events)
        self.assertEqual(len(digest["utterances"]), 6)
        self.assertTrue(digest["utterances"][0].startswith("発話0"))
        self.assertTrue(digest["utterances"][-1].startswith("発話7"))
        self.assertTrue(all(len(t) <= 400 for t in digest["utterances"]))
        self.assertGreater(len(digest["final_report"]), 1000)
        self.assertTrue(digest["final_report"].startswith("最終"))
        self.assertEqual(digest["failed_count"], 1)
        self.assertLessEqual(len(digest["evidence_refs"]), 20)
        self.assertLessEqual(len(json.dumps(digest, ensure_ascii=False, separators=(",", ":"))), 4000)

    def test_size_limit_drops_attempts_before_utterances(self):   # AIDD-047
        events = [{"kind": "user_message", "payload": {"text": "利用者の意図" + "あ" * 380}} for _ in range(6)]
        events += [{"kind": "assistant_message", "payload": {"text": "報告" + "い" * 1100, "final": True}}]
        events += [{"kind": "tool_call", "payload": {"name": "Bash", "args_summary": "u" * 200, "call_id": str(i)}} for i in range(10)]
        digest = build_digest(events)
        self.assertLessEqual(len(json.dumps(digest, ensure_ascii=False, separators=(",", ":"))), 4000)
        self.assertEqual(len(digest["utterances"]), 6)
        self.assertTrue(digest["final_report"])
        self.assertTrue(digest["missing_context"])

    def test_size_limit_keeps_at_least_two_evidence_refs(self):   # AIDD-047
        events = [{"kind": "user_message", "payload": {"text": "意図" + "あ" * 390}, "ref": f"s#{i}"} for i in range(6)]
        events += [{"kind": "assistant_message", "payload": {"text": "い" * 1200, "final": True}, "ref": "s#a"}]
        events += [{"kind": "tool_call", "payload": {"name": "Bash", "args_summary": "u" * 200, "call_id": str(i)},
                    "ref": f"t#{i}"} for i in range(12)]
        digest = build_digest(events)
        self.assertGreaterEqual(len(digest["evidence_refs"]), 2)
        self.assertLessEqual(len(json.dumps(digest, ensure_ascii=False, separators=(",", ":"))), 4000)
        one = build_digest([{"kind": "user_message", "payload": {"text": "あ" * 400}, "ref": "only#1"}] * 1)
        self.assertEqual(one["evidence_refs"], ["only#1"])

    def test_attempts_include_only_call_id_matched_command_results(self):
        events = [
            {"kind": "tool_call", "payload": {"name": "Bash", "call_id": "c1", "args_summary": "make test"}},
            {"kind": "tool_call", "payload": {"name": "Bash", "call_id": "c2", "args_summary": "deploy"}},
            # Deliberately reverse result order: order must not create a false pairing.
            {"kind": "tool_result", "payload": {"call_id": "c2", "outcome": "failed"}},
            {"kind": "tool_result", "payload": {"call_id": "c1", "outcome": "success"}},
        ]
        digest = build_digest(events)
        self.assertEqual(digest["attempts"], [
            "Bash make test [result=success]", "Bash deploy [result=failed]",
        ])

    def test_unmatched_or_invalid_call_result_stays_unknown(self):
        events = [
            {"kind": "tool_call", "payload": {"name": "Bash", "call_id": "c1", "args_summary": "test"}},
            {"kind": "tool_result", "payload": {"call_id": "other", "outcome": "success"}},
        ]
        self.assertEqual(build_digest(events)["attempts"], ["Bash test [result=unknown]"])
        missing_id = [{"kind": "tool_call", "payload": {"name": "Bash", "args_summary": "test"}}]
        self.assertEqual(build_digest(missing_id)["attempts"], ["Bash test [result=unknown]"])

    def test_duplicate_call_or_result_ids_are_ambiguous(self):
        duplicate_calls = [
            {"kind": "tool_call", "payload": {"name": "Bash", "call_id": "same", "args_summary": "first"}},
            {"kind": "tool_call", "payload": {"name": "Bash", "call_id": "same", "args_summary": "second"}},
            {"kind": "tool_result", "payload": {"call_id": "same", "outcome": "success"}},
        ]
        self.assertEqual(build_digest(duplicate_calls)["attempts"], [
            "Bash first [result=unknown]", "Bash second [result=unknown]",
        ])
        duplicate_results = [
            {"kind": "tool_call", "payload": {"name": "Bash", "call_id": "same", "args_summary": "test"}},
            {"kind": "tool_result", "payload": {"call_id": "same", "outcome": "success"}},
            {"kind": "tool_result", "payload": {"call_id": "same", "outcome": "failed"}},
        ]
        self.assertEqual(build_digest(duplicate_results)["attempts"], ["Bash test [result=unknown]"])

    def test_digest_serialized_output_hard_limit_trims_details_and_refs(self):
        events = [{"kind": "user_message", "payload": {"text": "Keep the goal"}, "ref": "x" * 5000}]
        events.extend({"kind": "tool_call", "payload": {"name": "edit", "args_summary": "a" * 500}} for _ in range(10))
        events.extend({"kind": "tool_result", "payload": {"outcome": "failed", "error_signature": f"error-{i}-" + "z" * 500}} for i in range(10))
        digest = build_digest(events)
        encoded = json.dumps(digest, ensure_ascii=False, separators=(",", ":"))
        self.assertLessEqual(len(encoded), 4000)
        self.assertTrue(digest["missing_context"])
        self.assertEqual(digest["goal"], "Keep the goal")
        self.assertEqual(digest["evidence_refs"], [])

    def test_json_escaped_control_text_and_unbounded_outcome_stay_within_limit(self):
        events = [
            {"kind": "user_message", "payload": {"text": "\x01" * 500}},
            {"kind": "user_message", "payload": {"text": "actually " + "\n" * 500}},
            {"kind": "tool_result", "payload": {"outcome": "x" * 10000}},
        ]
        digest = build_digest(events)
        encoded = json.dumps(digest, ensure_ascii=False, separators=(",", ":"))
        self.assertLessEqual(len(encoded), 4000)
        self.assertEqual(digest["outcome"], "unknown")
        self.assertTrue(digest["missing_context"])

    def test_unicode_text_is_truncated_only_at_codepoint_boundaries(self):
        text = "🌱" * 500
        events = [{"kind": "user_message", "payload": {"text": text}},
                  {"kind": "user_message", "payload": {"text": "actually " + text}}]
        digest = build_digest(events)
        encoded = json.dumps(digest, ensure_ascii=False, separators=(",", ":"))
        self.assertLessEqual(len(encoded), 4000)
        self.assertTrue(digest["goal"] == text or text.startswith(digest["goal"]))
        self.assertTrue(digest["key_correction"].startswith("actually "))

    def test_codex_requires_closed_turn_and_cross_project_is_skipped(self):
        rows = [
            {"event_id": "a", "kind": "turn_start", "payload": {"cwd": "/p"}},
            {"event_id": "b", "kind": "user_message", "payload": {"text": "Actually do this"}},
        ]
        self.assertEqual(process_session_events(rows, agent_kind="codex", session_project_id="p",
                      resolve_project=lambda cwd: "p" if cwd == "/p" else None), [])
        rows.append({"event_id": "c", "kind": "turn_end", "payload": {"cwd": "/q"}})
        result = process_session_events(rows, agent_kind="codex", session_project_id="p",
                     resolve_project=lambda cwd: "p" if cwd == "/p" else None)[0]
        self.assertEqual(result["reasons"], ["skipped", "cross_project"])
        self.assertIsNone(result["digest"])

    def test_claude_trailing_segment_requires_timeout_or_herdr_close_signal(self):
        rows = [{"event_id": "u", "kind": "user_message", "payload": {"text": "Actually fix it"}},
                {"event_id": "r", "kind": "tool_result", "payload": {"outcome": "success"}}]
        args = dict(agent_kind="claude_code", session_project_id="p", resolve_project=lambda _: "p")
        self.assertEqual(process_session_events(rows, **args), [])
        closed = process_session_events(rows, close_unfinished=True, **args)
        self.assertEqual(len(closed), 1)
        self.assertTrue(closed[0]["candidate"])
        self.assertEqual(closed[0]["digest"]["outcome"], "success")

    def test_results_in_other_segment_are_not_paired_or_promoted(self):
        # §8.5: no pairing across segments; §8.4: error_resolved stays within a segment.
        def call(cid, text="t"):
            return {"kind": "tool_call", "payload": {"name": "Bash", "call_id": cid, "args_summary": text}}

        def result(cid, outcome):
            return {"kind": "tool_result", "payload": {"call_id": cid, "outcome": outcome}}
        args = dict(agent_kind="claude_code", session_project_id="p",
                    resolve_project=lambda _: "p", close_unfinished=True)
        seg_a = [{"kind": "user_message", "payload": {"text": "go"}}, call("c1", "make test")]
        seg_b = [{"kind": "user_message", "payload": {"text": "again"}}, result("c1", "success")]
        self.assertEqual(build_digest(seg_a)["attempts"], ["Bash make test [result=unknown]"])
        for decision in process_session_events(seg_a + seg_b, **args):
            self.assertNotIn("error_resolved", decision["reasons"])
            self.assertNotIn("[result=success]", " ".join(decision["digest"]["attempts"]) if decision["digest"] else "")
        # failure in segment A, retry success in segment B: no cross-segment resolution.
        fail_a = [{"kind": "user_message", "payload": {"text": "run"}}, call("f1", "make test"),
                  result("f1", "failed")]
        ok_b = [{"kind": "user_message", "payload": {"text": "retry"}}, call("f2", "make test"),
                result("f2", "success")]
        decisions = process_session_events(fail_a + ok_b, **args)
        self.assertEqual(len(decisions), 2)
        for decision in decisions:
            self.assertNotIn("error_resolved", decision["reasons"])

    def test_triage_persists_safe_digest_job_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            conn = db.connect(Path(tmp) / "db.sqlite")
            self.addCleanup(conn.close)
            migrate.ensure_schema(conn)
            conn.execute("INSERT INTO projects VALUES ('p','[]','project','now')")
            conn.execute("INSERT INTO sessions(session_id,agent_kind,native_session_id,project_id,cwd,first_seen_at,last_seen_at) VALUES ('s','codex','n','p','/p','now','now')")
            conn.execute("INSERT INTO log_sources(source_id,agent_kind,path,session_id,availability) VALUES ('src','codex','/x','s','active')")
            payloads = [("start", "turn_start", {"cwd": "/p"}), ("user", "user_message", {"text": "Actually fix this"}),
                        ("end", "turn_end", {})]
            for i, (eid, kind, payload) in enumerate(payloads):
                conn.execute("INSERT INTO events(event_id,session_id,source_id,generation,byte_start,byte_end,kind,safe_payload,schema_version,parser_version) VALUES (?,?,?,?,?,?,?,?,?,?)",
                             (eid, "s", "src", 1, i, i+1, kind, json.dumps(payload), "1", "1"))
            project = type("P", (), {"id": "p", "paths": ("/p",)})()
            first = triage_events(conn, [project])
            second = triage_events(conn, [project])
            self.assertEqual(first["jobs"], 1)
            self.assertEqual(second["segments"], 0)
            self.assertEqual(conn.execute("SELECT count(*) FROM digests").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT count(*) FROM review_jobs WHERE tier='judge'").fetchone()[0], 1)

    def _claude_session(self, tmp):
        conn = db.connect(Path(tmp) / "db.sqlite")
        self.addCleanup(conn.close)
        migrate.ensure_schema(conn)
        conn.execute("INSERT INTO projects VALUES ('p','[]','project','now')")
        conn.execute("INSERT INTO sessions(session_id,agent_kind,native_session_id,project_id,cwd,first_seen_at,last_seen_at) VALUES ('s','claude_code','n','p','/p','now','now')")
        for src in ("main", "sub"):
            conn.execute("INSERT INTO log_sources(source_id,agent_kind,path,session_id,availability) VALUES (?,'claude_code',?,'s','active')", (src, "/" + src))
        return conn

    def _event(self, conn, eid, src, start, kind, payload, at, generation=1):
        conn.execute("INSERT INTO events(event_id,session_id,source_id,generation,byte_start,byte_end,kind,occurred_at,safe_payload,schema_version,parser_version) VALUES (?,'s',?,?,?,?,?,?,?,'1','1')",
                     (eid, src, generation, start, start + 1, kind, at, json.dumps(payload)))

    def test_subagent_file_does_not_mix_into_parent_segments(self):   # AIDD-054
        with tempfile.TemporaryDirectory() as tmp:
            conn = self._claude_session(tmp)
            call = lambda args: {"name": "Bash", "call_id": args, "args_summary": args}
            self._event(conn, "m1", "main", 10, "user_message", {"text": "最初の依頼をお願いします"}, "2026-01-01T00:00:00.000Z")
            self._event(conn, "m2", "main", 30, "tool_call", call("parent-one"), "2026-01-01T00:01:00.000Z")
            self._event(conn, "m3", "main", 50, "user_message", {"text": "次の依頼もどうかお願いします"}, "2026-01-01T02:00:00.000Z")
            self._event(conn, "m4", "main", 70, "tool_call", call("parent-two"), "2026-01-01T02:01:00.000Z")
            # 位置は最初の区間の中 時刻は2番目の区間のあと
            self._event(conn, "s1", "sub", 20, "tool_call", call("child"), "2026-01-01T03:00:00.000Z")
            self._event(conn, "s2", "sub", 90, "assistant_message", {"text": "子の報告", "final": True}, "2026-01-01T03:01:00.000Z")
            report = triage_events(conn, [type("P", (), {"id": "p", "paths": ("/p",)})()])
            self.assertEqual(report["segments"], 2)
            rows = conn.execute("SELECT first_event_id,last_event_id,safe_digest FROM digests ORDER BY first_event_id").fetchall()
            self.assertEqual([(r["first_event_id"], r["last_event_id"]) for r in rows], [("m1", "m2"), ("m3", "m4")])
            self.assertEqual([json.loads(r["safe_digest"])["attempts"] for r in rows],
                             [["Bash parent-one [result=unknown]"], ["Bash parent-two [result=unknown]"]])

    def test_rewritten_file_generations_are_segmented_separately(self):   # AIDD-054
        with tempfile.TemporaryDirectory() as tmp:
            conn = self._claude_session(tmp)
            for gen in (1, 2):
                self._event(conn, f"g{gen}a", "main", 10, "user_message", {"text": f"世代{gen}の依頼をお願いします"}, f"2026-01-0{gen}T00:00:00.000Z", gen)
                self._event(conn, f"g{gen}b", "main", 30, "tool_call", {"name": "Bash", "call_id": "c", "args_summary": f"gen{gen}"}, f"2026-01-0{gen}T00:01:00.000Z", gen)
            triage_events(conn, [type("P", (), {"id": "p", "paths": ("/p",)})()])
            spans = [tuple(r) for r in conn.execute("SELECT first_event_id,last_event_id FROM digests ORDER BY first_event_id")]
            self.assertEqual(spans, [("g1a", "g1b"), ("g2a", "g2b")])

    def test_running_subagent_keeps_the_parent_segment_open(self):   # AIDD-054
        with tempfile.TemporaryDirectory() as tmp:
            conn = self._claude_session(tmp)
            from ai_companion.util import now_iso
            self._event(conn, "m1", "main", 90, "user_message", {"text": "長い作業をお願いします"}, "2026-01-01T00:00:00.000Z")
            self._event(conn, "s1", "sub", 10, "assistant_message", {"text": "作業中"}, now_iso())
            report = triage_events(conn, [type("P", (), {"id": "p", "paths": ("/p",)})()])
            self.assertEqual(report["segments"], 0)
