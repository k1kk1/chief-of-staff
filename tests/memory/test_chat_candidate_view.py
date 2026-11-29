import sqlite3
import unittest
from types import SimpleNamespace
from unittest import mock

from cos_memory.chat.candidate_view import build_candidate_view, ensure_schema as ensure_candidate_schema, verify_candidate_view_binding
from cos_memory.chat.segment import ensure_schema
from cos_memory.chat.store import ensure_schema as ensure_chat_schema, put_body


class CandidateViewTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        ensure_chat_schema(self.db)
        ensure_schema(self.db)
        self.db.execute("INSERT INTO logs(log_id,agent,created_at,updated_at,total) VALUES ('l','pi','now','now',4)")
        self.ids = []
        for seq, source, text in ((0,'a','A'*600),(1,'a','B'*600),(2,'b','SECRET'),(3,'a','C'*600)):
            body_id = put_body(self.db, text)
            uid = f"m{seq}"
            self.ids.append(uid)
            self.db.execute("INSERT INTO messages VALUES ('l',?,'user',NULL,?,?,?, ?,1)", (seq,source,str(seq),uid,body_id))
        import json, hashlib
        ids = ['m0','m1','m3']
        encoded = json.dumps(ids,separators=(",",":"))
        digest = hashlib.sha256(encoded.encode()).hexdigest()
        self.db.execute("INSERT INTO chat_triage_candidates VALUES (?,?,?,?,?,?,?,?,?)", ('cand','l','pi','a',0,0,3,encoded,digest))
        self.db.commit()

    def tearDown(self):
        self.db.close()

    def candidate(self):
        return {'candidate_id':'cand','log_id':'l','source_id':'a','message_ids':['m0','m1','m3']}

    def test_source_only_render_and_reuse(self):
        calls=[]
        def summarize(children):
            calls.append(children)
            return ('folded summary', 20)
        first=build_candidate_view(self.db,self.candidate(),budget=300,summarize=summarize)
        second=build_candidate_view(self.db,self.candidate(),budget=300,summarize=summarize)
        self.assertLessEqual(first['chars'],300)
        self.assertNotIn('SECRET',first['text'])
        self.assertEqual(first['text'],second['text'])
        self.assertEqual(len(calls),1)

    def test_complete_long_utf8_leaf_is_kept_when_candidate_fits(self):
        originals = ["道具結果🙂" * 120, "talk-é" * 100, "user-λ" * 100]
        for uid, text in zip(self.candidate()["message_ids"], originals):
            body_id = put_body(self.db, text)
            self.db.execute("UPDATE messages SET body_id=? WHERE source_uid=?", (body_id, uid))
        self.db.commit()
        view = build_candidate_view(self.db, self.candidate())
        for text in originals:
            self.assertIn(text, view["text"])
        self.assertLessEqual(view["chars"], 4000)

    def test_over_budget_long_bodies_fold_and_cached_retry_does_not_call_again(self):
        for uid, text in zip(self.candidate()["message_ids"], ["道具結果🙂" * 400] * 3):
            body_id = put_body(self.db, text)
            self.db.execute("UPDATE messages SET body_id=? WHERE source_uid=?", (body_id, uid))
        self.db.commit()
        calls = []
        def summarize(children):
            calls.append(children)
            return ("合成要約", 20)
        first = build_candidate_view(self.db, self.candidate(), budget=300, summarize=summarize,
                                     reserve_tokens=lambda children: 1)
        second = build_candidate_view(self.db, self.candidate(), budget=300, summarize=summarize,
                                      reserve_tokens=lambda children: 1)
        self.assertLessEqual(first["chars"], 300)
        self.assertEqual(first["text"], second["text"])
        self.assertEqual(len(calls), 1)

    def test_message_change_invalidates_or_rejects_cache(self):
        changed=self.candidate(); changed['message_ids']=['m0','m1']
        with self.assertRaises(ValueError):
            build_candidate_view(self.db,changed)

    def test_rendered_bytes_are_bound_and_new_budget_replaces_binding(self):
        first=build_candidate_view(self.db,self.candidate(),budget=2000)
        import hashlib
        self.assertEqual(first['rendered_view_hash'],hashlib.sha256(first['text'].encode('utf-8')).hexdigest())
        self.assertTrue(verify_candidate_view_binding(self.db,candidate_id=first['candidate_id'],
            message_ids_hash=first['message_ids_hash'],view_hash=first['rendered_view_hash']))
        stored=self.db.execute("SELECT message_ids_hash,rendered_view_hash FROM chat_candidate_views WHERE candidate_id=?",(first['candidate_id'],)).fetchone()
        self.assertEqual(tuple(stored),(first['message_ids_hash'],first['rendered_view_hash']))
        second=build_candidate_view(self.db,self.candidate(),budget=300)
        self.assertNotEqual(first['rendered_view_hash'],second['rendered_view_hash'])
        self.assertFalse(verify_candidate_view_binding(self.db,candidate_id=first['candidate_id'],
            message_ids_hash=first['message_ids_hash'],view_hash=first['rendered_view_hash']))
        self.assertTrue(verify_candidate_view_binding(self.db,candidate_id=second['candidate_id'],
            message_ids_hash=second['message_ids_hash'],view_hash=second['rendered_view_hash']))

    def test_failed_render_revokes_previous_binding(self):
        view=build_candidate_view(self.db,self.candidate(),budget=300)
        with self.assertRaises(ValueError):
            build_candidate_view(self.db,self.candidate(),budget=1)
        self.assertFalse(verify_candidate_view_binding(self.db,candidate_id=view['candidate_id'],
            message_ids_hash=view['message_ids_hash'],view_hash=view['rendered_view_hash']))

    def test_changed_candidate_content_replaces_binding_and_fold_cache(self):
        first=build_candidate_view(self.db,self.candidate(),budget=2000)
        build_candidate_view(self.db,self.candidate(),budget=800)
        updated=put_body(self.db,'changed body text ' * 50)
        self.db.execute("UPDATE messages SET body_id=? WHERE log_id='l' AND source_uid='m0'",(updated,))
        build_candidate_view(self.db,self.candidate(),budget=800)
        self.assertEqual(self.db.execute("SELECT COUNT(DISTINCT message_hash) FROM chat_candidate_nodes WHERE candidate_id='cand'").fetchone()[0],2)
        second=build_candidate_view(self.db,self.candidate(),budget=2000)
        self.assertNotEqual(first['rendered_view_hash'],second['rendered_view_hash'])
        self.assertFalse(verify_candidate_view_binding(self.db,candidate_id=first['candidate_id'],
            message_ids_hash=first['message_ids_hash'],view_hash=first['rendered_view_hash']))
        self.assertTrue(verify_candidate_view_binding(self.db,candidate_id=second['candidate_id'],
            message_ids_hash=second['message_ids_hash'],view_hash=second['rendered_view_hash']))

    def test_view_limit_is_hard_capped(self):
        with self.assertRaises(ValueError):
            build_candidate_view(self.db,self.candidate(),budget=4001)

    def _candidate_for_ids(self, ids):
        import hashlib, json
        encoded = json.dumps(ids, separators=(",", ":"))
        digest = hashlib.sha256(encoded.encode()).hexdigest()
        self.db.execute("UPDATE chat_triage_candidates SET message_ids_json=?,message_ids_hash=? WHERE candidate_id='cand'", (encoded, digest))
        self.db.commit()
        return {**self.candidate(), "message_ids": ids}

    def _four_message_candidate(self):
        body_id = put_body(self.db, "D" * 600)
        self.db.execute("INSERT INTO messages VALUES ('l',4,'user',NULL,'a','4','m4',?,1)", (body_id,))
        self.db.commit()
        return self._candidate_for_ids(["m0", "m1", "m3", "m4"])

    def test_single_large_message_chunks_utf8_safely_and_folds_without_truncation(self):
        from cos_memory.chat.candidate_view import MAX_NODE_BYTES
        original = ("道具入力🙂" * 500) + ("道具結果λ" * 500)
        body_id = put_body(self.db, original)
        self.db.execute("UPDATE messages SET body_id=? WHERE source_uid='m0'", (body_id,))
        candidate = self._candidate_for_ids(["m0"])
        seen_leaf_chunks = []
        calls = []
        def summarize(children):
            calls.append(children)
            if all(not child.startswith("要約") for child in children):
                self.assertTrue(all(len(child.encode("utf-8")) <= MAX_NODE_BYTES for child in children))
                seen_leaf_chunks.extend(children)
            return ("要約" + str(len(seen_leaf_chunks)), 2)
        view = build_candidate_view(self.db, candidate, summarize=summarize,
                                   reserve_tokens=lambda children: 1)
        self.assertLessEqual(view["chars"], 4000)
        self.assertNotIn("fold_pending", view["warnings"])
        self.assertEqual("".join(seen_leaf_chunks), " ".join(original.split()))
        self.assertIn("0+1|", view["text"])
        self.assertTrue(verify_candidate_view_binding(self.db, candidate_id="cand",
            message_ids_hash=view["message_ids_hash"], view_hash=view["rendered_view_hash"]))
        reused = build_candidate_view(self.db, candidate, summarize=summarize,
                                      reserve_tokens=lambda children: 1)
        self.assertEqual(reused["text"], view["text"])
        self.assertEqual(len(calls), len(seen_leaf_chunks) // 2)

    def test_large_and_short_messages_keep_each_message_identity_in_mixed_view(self):
        large_id = put_body(self.db, "結果🙂" * 1800)
        self.db.execute("UPDATE messages SET body_id=? WHERE source_uid='m0'", (large_id,))
        for uid, value in (("m1", "talk 保持"), ("m3", "tool 結果保持")):
            body_id = put_body(self.db, value)
            self.db.execute("UPDATE messages SET body_id=? WHERE source_uid=?", (body_id, uid))
        self.db.commit()
        view = build_candidate_view(self.db, self.candidate(), summarize=lambda children: ("compact", 1),
                                   reserve_tokens=lambda children: 1)
        self.assertIn("0+1|", view["text"])
        self.assertIn("1+1|talk 保持", view["text"])
        self.assertIn("2+1|tool 結果保持", view["text"])

    def test_chunk_boundary_and_budget_retry_preserve_cached_provisional(self):
        from cos_memory.chat.candidate_view import _utf8_chunks, MAX_NODE_BYTES
        exact = "a" * MAX_NODE_BYTES
        chunks = _utf8_chunks(exact + "🙂")
        self.assertEqual(chunks, [exact, "🙂"])
        body_id = put_body(self.db, "境界🙂" * 1500)
        self.db.execute("UPDATE messages SET body_id=? WHERE source_uid='m0'", (body_id,))
        candidate = self._candidate_for_ids(["m0"])
        denied = build_candidate_view(self.db, candidate, daily_token_limit=0,
            summarize=lambda children: self.fail("reservation should prevent provider call"),
            reserve_tokens=lambda children: 1)
        self.assertIn("fold_pending", denied["warnings"])
        retried = build_candidate_view(self.db, candidate, summarize=lambda children: ("復帰要約", 2),
            reserve_tokens=lambda children: 1)
        self.assertNotIn("fold_pending", retried["warnings"])
        self.assertIn("0+1|", retried["text"])

    def test_successful_folds_charge_actual_usage_across_repeated_calls(self):
        from datetime import date
        candidate = self._four_message_candidate()
        calls = []
        def summarize(children):
            calls.append(children)
            return (f"summary-{len(calls)}", 10 if len(calls) == 1 else 20)
        build_candidate_view(self.db, candidate, budget=300, summarize=summarize,
                             reserve_tokens=lambda children: 1, daily_token_limit=100)
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.db.execute("SELECT tokens FROM chat_summary_usage WHERE usage_date=?",
                                        (date.today().isoformat(),)).fetchone()[0], 30)

    def test_unknown_fallback_usage_keeps_full_reservation(self):
        from datetime import date
        from cos_memory.chat.view import SummaryResult
        candidate = self._four_message_candidate()
        calls = []
        def summarize(children):
            calls.append(children)
            return SummaryResult("fallback estimate unavailable", None, provider_known=True, budget_exempt=False)
        build_candidate_view(self.db, candidate, budget=300, summarize=summarize,
                             reserve_tokens=lambda children: 10, daily_token_limit=30)
        self.assertEqual(len(calls), 1)
        day = date.today().isoformat()
        self.assertEqual(self.db.execute("SELECT tokens FROM chat_summary_usage WHERE usage_date=?", (day,)).fetchone()[0], 30)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM chat_candidate_nodes WHERE method='summary_usage_unknown_reserved'").fetchone()[0], 1)
        self.assertIsNone(self.db.execute("SELECT tokens FROM chat_summary_estimated_usage WHERE usage_date=?", (day,)).fetchone())

    def test_failed_fallback_with_known_usage_settles_reservation(self):
        from datetime import date
        candidate = self._four_message_candidate()
        class Failed(Exception):
            usage = (4, 3)
        def summarize(children):
            summarize.last_usage = (999, 999)
            raise Failed("secret must not be persisted")
        summarize.budget_exempt = True
        result = build_candidate_view(self.db, candidate, budget=300, summarize=summarize,
                                      reserve_tokens=lambda children: 10, daily_token_limit=100)
        self.assertIn("fold_pending", result["warnings"])
        self.assertEqual(self.db.execute("SELECT tokens FROM chat_summary_usage WHERE usage_date=?",
                                         (date.today().isoformat(),)).fetchone()[0], 14)
        audit = self.db.execute("SELECT scope,scope_id,outcome,usage_state,input_tokens,output_tokens FROM chat_summary_attempts LIMIT 1").fetchone()
        self.assertEqual(tuple(audit), ("candidate", candidate["candidate_id"], "failure", "known", 4, 3))

    def test_callback_usage_settles_failed_call_and_does_not_reuse_stale_value(self):
        from datetime import date
        candidate = self._four_message_candidate()
        calls = []
        class Failed(Exception):
            pass
        def summarize(children):
            self.assertIsNone(summarize.last_usage)
            calls.append(children)
            summarize.last_usage = (0, 0)
            raise Failed("must not be logged")
        summarize.last_usage = (999, 999)
        build_candidate_view(self.db, candidate, budget=300, summarize=summarize,
                             reserve_tokens=lambda children: 10, daily_token_limit=100)
        day = date.today().isoformat()
        self.assertEqual(self.db.execute("SELECT tokens FROM chat_summary_usage WHERE usage_date=?", (day,)).fetchone()[0], 0)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM chat_summary_attempts WHERE scope='candidate' AND usage_state='known' AND input_tokens=0 AND output_tokens=0").fetchone()[0], len(calls))

    def test_local_fm_crash_keeps_before_call_reservation(self):
        from datetime import date
        class SimulatedCrash(BaseException):
            pass
        candidate = self._candidate_for_ids(["m0", "m1", "m3"])
        def summarize(children):
            raise SimulatedCrash()
        summarize.budget_exempt = True
        with self.assertRaises(SimulatedCrash):
            build_candidate_view(self.db, candidate, budget=300, summarize=summarize,
                                 reserve_tokens=lambda children: 10, daily_token_limit=100)
        day = date.today().isoformat()
        self.assertEqual(self.db.execute("SELECT tokens FROM chat_summary_usage WHERE usage_date=?", (day,)).fetchone()[0], 100)
        self.assertIsNone(self.db.execute("SELECT tokens FROM chat_summary_estimated_usage WHERE usage_date=?", (day,)).fetchone())

    def test_provider_without_usage_upper_bound_is_not_invoked(self):
        candidate = self.candidate()
        calls = []
        result = build_candidate_view(self.db, candidate, budget=300,
            summarize=lambda children: calls.append(children) or ("must not run", None),
            reserve_tokens=lambda children: (_ for _ in ()).throw(ValueError("no bound")))
        self.assertEqual(calls, [])
        self.assertIn("summary_usage_bound_unavailable", result["warnings"])
        self.assertIsNone(self.db.execute("SELECT tokens FROM chat_summary_usage").fetchone())

    def test_summary_output_is_utf8_capped_without_losing_usage_accounting(self):
        import hashlib, json
        from datetime import date
        from cos_memory.chat.view import SummaryResult
        ensure_candidate_schema(self.db)
        body_id = put_body(self.db, "x" * 1024)
        self.db.execute("UPDATE messages SET body_id=? WHERE source_uid='m0'", (body_id,))
        ids = ["m0"]
        encoded = json.dumps(ids, separators=(",", ":"))
        digest = hashlib.sha256(encoded.encode()).hexdigest()
        self.db.execute("INSERT INTO chat_triage_candidates VALUES (?,?,?,?,?,?,?,?,?)",
                        ("single", "l", "pi", "a", 0, 0, 0, encoded, digest))
        candidate = {"candidate_id": "single", "log_id": "l", "source_id": "a", "message_ids": ids}
        cases = (
            ("", None, True, True, 0, 512, True),
            ("z" * 600, None, True, True, 0, 600, False),
            ("日" * 200, 15, True, False, 1000, None, False),
            ("f" * 600, None, False, False, 512, None, False),
            ("o" * 600, 200000, True, False, 512, None, True),
        )
        for response, usage, known, exempt, daily_limit, estimate, pending in cases:
            with self.subTest(response_bytes=len(response.encode("utf-8")), usage=usage, provider_known=known):
                self.db.execute("DELETE FROM chat_candidate_nodes WHERE candidate_id='single'")
                self.db.execute("DELETE FROM chat_summary_usage")
                self.db.execute("DELETE FROM chat_summary_estimated_usage")
                calls = []
                def summarize(children):
                    calls.append(children)
                    return SummaryResult(response, usage, provider_known=known, budget_exempt=exempt)
                summarize.budget_exempt = exempt
                view = build_candidate_view(self.db, candidate, budget=1000, summarize=summarize,
                                            reserve_tokens=lambda children: 512, daily_token_limit=daily_limit)
                day = date.today().isoformat()
                self.assertEqual("fold_pending" in view["warnings"], pending)
                if response and not pending:
                    self.assertIn("…[省略]", view["text"])
                    self.assertLessEqual(max(len(row[0].encode("utf-8")) for row in self.db.execute(
                        "SELECT text FROM chat_candidate_nodes WHERE candidate_id='single' AND method LIKE 'summary%'")), 512)
                    self.assertNotIn(response, view["text"])
                daily = self.db.execute("SELECT tokens FROM chat_summary_usage WHERE usage_date=?", (day,)).fetchone()[0]
                expected_daily = (200000 if usage == 200000 else 512 if not known and response else 15 * len(calls) if usage == 15 else 0)
                self.assertEqual(daily, expected_daily)
                recorded_estimate = self.db.execute("SELECT tokens FROM chat_summary_estimated_usage WHERE usage_date=?", (day,)).fetchone()
                if estimate is None:
                    self.assertIsNone(recorded_estimate)
                else:
                    self.assertEqual(recorded_estimate[0], estimate * len(calls))

    def test_local_fm_unknown_usage_is_exempt_and_estimate_is_separate(self):
        from datetime import date
        from cos_memory.chat.view import SummaryResult
        candidate = self._four_message_candidate()
        calls = []
        def summarize(children):
            calls.append(children)
            return SummaryResult(f"local-{len(calls)}", None, provider_known=True, budget_exempt=True)
        summarize.budget_exempt = True
        result = build_candidate_view(self.db, candidate, budget=300, summarize=summarize,
                                     reserve_tokens=lambda children: 12, daily_token_limit=0)
        day = date.today().isoformat()
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.db.execute("SELECT tokens FROM chat_summary_usage WHERE usage_date=?", (day,)).fetchone()[0], 0)
        self.assertEqual(self.db.execute("SELECT tokens FROM chat_summary_estimated_usage WHERE usage_date=?", (day,)).fetchone()[0], 512 * len(calls))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM chat_candidate_nodes WHERE method='summary_fm_estimated'").fetchone()[0], 2)
        self.assertIn("summary_usage_local_fm_exempt", result["warnings"])
        self.assertNotIn("actual_summary_usage_exceeded_budget", result["warnings"])

    def test_fallback_usage_known_remains_in_subscription_daily_budget(self):
        from datetime import date
        from cos_memory.chat.view import SummaryResult
        candidate = self._four_message_candidate()
        calls = []
        def summarize(children):
            calls.append(children)
            return SummaryResult(f"fallback-{len(calls)}", 15, provider_known=True, budget_exempt=False)
        summarize.budget_exempt = True
        build_candidate_view(self.db, candidate, budget=300, summarize=summarize,
                             reserve_tokens=lambda children: 10, daily_token_limit=100)
        self.assertEqual(len(calls), 2)
        day = date.today().isoformat()
        self.assertEqual(self.db.execute("SELECT tokens FROM chat_summary_usage WHERE usage_date=?", (day,)).fetchone()[0], 30)
        self.assertIsNone(self.db.execute("SELECT tokens FROM chat_summary_estimated_usage WHERE usage_date=?", (day,)).fetchone())

    def test_explicit_zero_success_usage_settles_to_zero(self):
        from datetime import date
        calls = []
        def unknown_usage(children):
            calls.append(children)
            return ("summary with unknown usage", 0)
        build_candidate_view(self.db, self.candidate(), budget=300, summarize=unknown_usage,
                             reserve_tokens=lambda children: 1, daily_token_limit=100)
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.db.execute("SELECT tokens FROM chat_summary_usage WHERE usage_date=?",
                                        (date.today().isoformat(),)).fetchone()[0], 0)
        self.assertEqual(self.db.execute("SELECT method FROM chat_candidate_nodes WHERE method='summary' LIMIT 1").fetchone()[0], "summary")
        self.assertEqual(self.db.execute("SELECT usage_state FROM chat_summary_attempts LIMIT 1").fetchone()[0], "known")

    def test_provider_not_invoked_releases_reservation(self):
        from datetime import date
        from cos_memory.chat.view import SummaryNotInvoked
        calls = []
        def unavailable(children):
            calls.append(children)
            raise SummaryNotInvoked()
        result = build_candidate_view(self.db, self.candidate(), budget=300, summarize=unavailable,
                                      reserve_tokens=lambda children: 1, daily_token_limit=100)
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.db.execute("SELECT tokens FROM chat_summary_usage WHERE usage_date=?",
                                        (date.today().isoformat(),)).fetchone()[0], 0)
        self.assertIn("summary_provider_unavailable", result["warnings"])
        self.assertNotIn("failed_summary_usage_unknown_reserved", result["warnings"])

    def test_shared_daily_budget_exhaustion_prevents_provider_call(self):
        from cos_memory.chat.view import ensure_schema as ensure_view_schema
        ensure_view_schema(self.db)
        from datetime import date
        self.db.execute("INSERT INTO chat_summary_usage VALUES (?,?)", (date.today().isoformat(), 100))
        calls=[]
        result=build_candidate_view(self.db,self.candidate(),budget=300,summarize=lambda children: calls.append(children),
                                   reserve_tokens=lambda children: 1,daily_token_limit=100)
        self.assertEqual(calls, [])
        self.assertIn('daily_summary_budget_insufficient_for_reservation',result['warnings'])

    def test_candidate_usage_is_shared_with_session_view_budget(self):
        from cos_memory.chat.view import build_view, ensure_schema as ensure_view_schema
        from datetime import date
        ensure_view_schema(self.db)
        calls=[]
        def summary(children):
            calls.append(children)
            return ('candidate summary', 120)
        build_candidate_view(self.db,self.candidate(),budget=300,summarize=summary,
                             reserve_tokens=lambda children: 1,daily_token_limit=100)
        # The established session-view API sees the same usage row and cannot spend again.
        calls.clear()
        build_view(self.db,'l',100,summarize=lambda children: calls.append(children),
                   reserve_tokens=lambda children: 1,daily_token_limit=100)
        self.assertEqual(calls, [])
        self.assertGreaterEqual(self.db.execute("SELECT tokens FROM chat_summary_usage WHERE usage_date=?",(date.today().isoformat(),)).fetchone()[0],100)

    def test_last_call_overage_is_recorded_and_stops_later_calls(self):
        from datetime import date
        calls=[]
        def overrun(children):
            calls.append(children)
            return ('summary',150)
        kwargs=dict(budget=300,summarize=overrun,reserve_tokens=lambda children: 1,daily_token_limit=100)
        first=build_candidate_view(self.db,self.candidate(),**kwargs)
        second=build_candidate_view(self.db,self.candidate(),**kwargs)
        self.assertEqual(len(calls),1)
        self.assertIn('actual_summary_usage_exceeded_budget',first['warnings'])
        self.assertEqual(self.db.execute("SELECT tokens FROM chat_summary_usage WHERE usage_date=?",(date.today().isoformat(),)).fetchone()[0],150)
        self.assertEqual(len(calls),1)

    def test_reservation_survives_crash_and_prevents_duplicate_provider_call(self):
        from datetime import date
        class SimulatedCrash(BaseException):
            pass
        calls=[]
        def crash(children):
            calls.append(children)
            raise SimulatedCrash()
        kwargs=dict(budget=300,summarize=crash,reserve_tokens=lambda children: 1,daily_token_limit=100)
        with self.assertRaises(SimulatedCrash):
            build_candidate_view(self.db,self.candidate(),**kwargs)
        self.assertEqual(self.db.execute("SELECT tokens FROM chat_summary_usage WHERE usage_date=?",(date.today().isoformat(),)).fetchone()[0],100)
        result=build_candidate_view(self.db,self.candidate(),**kwargs)
        self.assertEqual(len(calls),1)
        self.assertIn('daily_summary_budget_insufficient_for_reservation',result['warnings'])

    def test_provider_failure_keeps_reservation_across_retry(self):
        from datetime import date
        calls=[]
        def fail(children):
            calls.append(children)
            raise RuntimeError('synthetic failure')
        kwargs=dict(budget=300,summarize=fail,reserve_tokens=lambda children: 1,daily_token_limit=100)
        first=build_candidate_view(self.db,self.candidate(),**kwargs)
        second=build_candidate_view(self.db,self.candidate(),**kwargs)
        self.assertIn('summary_provider_failed',first['warnings'])
        self.assertIn('failed_summary_usage_unknown_reserved', first['warnings'])
        self.assertEqual(len(calls),1)
        self.assertEqual(self.db.execute("SELECT tokens FROM chat_summary_usage WHERE usage_date=?",(date.today().isoformat(),)).fetchone()[0],100)


class ChatSummaryCallbackTests(unittest.TestCase):
    def setUp(self):
        from cos_memory.conversation.apple_fm import AppleFmError
        self.apple_error = AppleFmError
        self.selection = SimpleNamespace(provider="apple-fm", model="fm/system", effort="off")

    def test_local_apple_fm_is_explicitly_exempt(self):
        class LocalFm:
            name, model, effort = "apple-fm", "fm/system", "off"
            last_model = last_usage = None
            def complete(self, prompt):
                return "local summary"
        class Pi:
            name, model, effort = "pi", "gpt-test", "low"
            last_model, last_usage = None, (2, 1)
            def complete(self, prompt):
                raise AssertionError("fallback must not be called")
        with (mock.patch("cos_memory.function_select.select_function", return_value=self.selection),
              mock.patch("cos_memory.conversation.apple_fm.AppleFmProvider", LocalFm),
              mock.patch("cos_memory.review.provider.make_provider", return_value=Pi())):
            from cos_memory.cli import _chat_summary_callbacks
            summarize, reserve = _chat_summary_callbacks(SimpleNamespace())
            result = summarize(["synthetic input"])
        prompt = ("Summarize these adjacent conversation lines in Japanese or their original language. "
                  "Preserve useful facts, be concise, and keep the result within 512 UTF-8 bytes.\nsynthetic input")
        self.assertEqual(reserve(["synthetic input"]), len(prompt.encode("utf-8")) + 512)
        self.assertTrue(summarize.budget_exempt)
        self.assertTrue(result.provider_known)
        self.assertTrue(result.budget_exempt)
        self.assertIsNone(result.usage_tokens)

    def test_fallback_pi_usage_is_not_marked_exempt(self):
        class LocalFm:
            name, model, effort = "apple-fm", "fm/system", "off"
            last_model = last_usage = None
            def complete(self, prompt):
                raise self_error("synthetic local FM failure")
        class Pi:
            name, model, effort = "pi", "gpt-test", "low"
            last_model, last_usage = None, (5, 2)
            def complete(self, prompt):
                self.last_usage = (5, 2)
                return "pi fallback summary"
        self_error = self.apple_error
        pi = Pi()
        with (mock.patch("cos_memory.function_select.select_function", return_value=self.selection),
              mock.patch("cos_memory.conversation.apple_fm.AppleFmProvider", LocalFm),
              mock.patch("cos_memory.review.provider.make_provider", return_value=pi)):
            from cos_memory.cli import _chat_summary_callbacks
            summarize, _ = _chat_summary_callbacks(SimpleNamespace())
            summarize.fallback_allowed = True
            result = summarize(["synthetic input"])
        self.assertFalse(result.budget_exempt)
        self.assertTrue(result.provider_known)
        self.assertEqual(result.usage_tokens, 7)


if __name__ == '__main__':
    unittest.main()
