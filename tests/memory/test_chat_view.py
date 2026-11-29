import sqlite3
import unittest

from cos_memory.chat import store
from cos_memory.chat.view import build_view, ensure_schema


class ChatViewTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        store.ensure_schema(self.db)
        ensure_schema(self.db)
        now = store.now()
        self.db.execute("INSERT INTO logs(log_id,agent,created_at,updated_at,total) VALUES ('session:pi:test','pi',?,?,0)", (now, now))

    def tearDown(self):
        self.db.close()

    def add(self, body):
        seq = self.db.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        bid = store.put_body(self.db, body)
        self.db.execute("INSERT INTO messages VALUES (?,?,?,?,?,?,?,?,?)", ('session:pi:test',seq,'talk',None,'source',str(seq),str(seq),bid,len(body.encode())))
        self.db.execute("UPDATE logs SET total=total+1 WHERE log_id='session:pi:test'")
        from cos_memory.chat.view import _leaf, _persist
        _persist(self.db, 'session:pi:test', 0, seq, _leaf(body), 'original')

    def test_view_covers_all_and_never_reads_body_during_draw(self):
        for i in range(1000):
            self.add(f"synthetic message {i} " + ("x" * 490))
        self.db.commit()
        self.db.execute("DROP TABLE message_bodies")
        view = build_view(self.db, 'session:pi:test', 4096)
        self.assertLessEqual(view['bytes'], 4096)
        self.assertEqual(view['bytes'],len(view['text'].encode('utf-8')))
        covered = []
        for level, index in view['nodes']:
            covered.extend(range(index * 2**level, (index+1) * 2**level))
        self.assertEqual(covered, list(range(1000)))

    def test_single_long_message_small_budget_keeps_real_range(self):
        self.add('x' * 500)
        with self.assertRaisesRegex(ValueError, 'minimum is .* UTF-8 bytes'):
            build_view(self.db, 'session:pi:test', 1)
        view = build_view(self.db, 'session:pi:test', 128)
        self.assertEqual(view['nodes'], [(0, 0)])
        self.assertIn('0+1|', view['text'])
        self.assertEqual(view['bytes'], len(view['text'].encode('utf-8')))
        self.assertLessEqual(view['bytes'], 128)

    def test_complete_output_budget_for_japanese_and_empty_log(self):
        for body in ('日本語の短い会話です。', '二つ目の発言です。', '三つ目の発言です。'):
            self.add(body)
        roomy=build_view(self.db,'session:pi:test',4096)
        exact=len(roomy['text'].encode('utf-8'))
        boundary=build_view(self.db,'session:pi:test',exact)
        self.assertEqual(boundary['bytes'],exact)
        self.assertEqual(boundary['bytes'],len(boundary['text'].encode('utf-8')))
        self.assertIn(f"bytes={boundary['bytes']}>",boundary['text'])
        self.assertLessEqual(boundary['bytes'],exact)
        covered=[]
        for level,index in boundary['nodes']:
            covered.extend(range(index*2**level,(index+1)*2**level))
        self.assertEqual(covered,[0,1,2])

        now=store.now()
        self.db.execute("INSERT INTO logs(log_id,agent,created_at,updated_at,total) VALUES ('session:pi:empty','pi',?,?,0)",(now,now))
        empty=build_view(self.db,'session:pi:empty',256)
        self.assertEqual(empty['nodes'],[])
        self.assertEqual(empty['bytes'],len(empty['text'].encode('utf-8')))
        self.assertLessEqual(empty['bytes'],256)
        with self.assertRaises(ValueError):
            build_view(self.db,'session:pi:empty',1)

    def test_interval_view_folds_only_nodes_inside_requested_range(self):
        for i in range(6):
            self.add(f"message-{i}-" + ('x' * 700))
        calls=[]
        view=build_view(self.db,'session:pi:test',850,interval=(2,3),
                        summarize=lambda children: calls.append(tuple(children)) or ('in-range summary',20),
                        reserve_tokens=lambda children:100)
        self.assertEqual(view['nodes'],[(1,1)])
        self.assertEqual(len(calls),1)
        self.assertIsNone(self.db.execute("SELECT 1 FROM chat_nodes WHERE level=1 AND node_index IN (0,2)").fetchone())

    def test_under_budget_does_not_call_summarizer(self):
        self.add('short one')
        self.add('short two')
        calls = []
        result = build_view(self.db, 'session:pi:test', 2048, summarize=lambda lines: calls.append(lines))
        self.assertEqual(calls, [])
        self.assertEqual(result['nodes'], [(0, 0), (0, 1)])

    def test_unknown_nonexempt_usage_keeps_full_daily_reservation(self):
        from cos_memory.chat.view import SummaryResult
        from datetime import date
        for i in range(4):
            self.add("x" * 500 + str(i))
        calls = []
        def summarize(children):
            calls.append(children)
            return SummaryResult("fallback summary", None, provider_known=False, budget_exempt=False)
        view = build_view(self.db, "session:pi:test", 1000,
            summarize=summarize,
            reserve_tokens=lambda children: 10, daily_token_limit=30)
        day = date.today().isoformat()
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.db.execute("SELECT tokens FROM chat_summary_usage WHERE usage_date=?", (day,)).fetchone()[0], 30)
        self.assertIsNone(self.db.execute("SELECT tokens FROM chat_summary_estimated_usage WHERE usage_date=?", (day,)).fetchone())
        self.assertIn("summary_usage_unknown_reserved", view["summary_warnings"])

    def test_fallback_actual_usage_settles_to_provider_usage(self):
        from cos_memory.chat.view import SummaryResult
        from datetime import date
        for i in range(4):
            self.add("x" * 500 + str(i))
        calls = []
        def summarize(children):
            calls.append(children)
            return SummaryResult("pi fallback", 15, provider_known=True, budget_exempt=False)
        summarize.budget_exempt = True
        view = build_view(self.db, "session:pi:test", 1000, summarize=summarize,
                          reserve_tokens=lambda children: 10, daily_token_limit=100)
        day = date.today().isoformat()
        self.assertTrue(calls)
        self.assertIn("pi fallback", view["text"])
        self.assertEqual(self.db.execute("SELECT tokens FROM chat_summary_usage WHERE usage_date=?", (day,)).fetchone()[0], 15 * len(calls))
        self.assertIsNone(self.db.execute("SELECT tokens FROM chat_summary_estimated_usage WHERE usage_date=?", (day,)).fetchone())

    def test_explicit_zero_success_usage_settles_to_zero(self):
        from datetime import date
        from cos_memory.chat.view import SummaryResult
        for i in range(4):
            self.add("x" * 500 + str(i))
        calls = []
        def summarize(children):
            calls.append(children)
            return SummaryResult(f"zero-{len(calls)}", 0, provider_known=True, budget_exempt=False)
        build_view(self.db, "session:pi:test", 1000, summarize=summarize,
                   reserve_tokens=lambda children: 10, daily_token_limit=100)
        self.assertTrue(calls)
        self.assertEqual(self.db.execute("SELECT tokens FROM chat_summary_usage WHERE usage_date=?",
                                         (date.today().isoformat(),)).fetchone()[0], 0)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM chat_summary_attempts WHERE usage_state='known' AND input_tokens=0").fetchone()[0], len(calls))

    def test_failed_fallback_with_known_usage_settles_reservation(self):
        from datetime import date
        for i in range(4):
            self.add("x" * 500 + str(i))
        class Failed(Exception):
            usage = (4, 3)
        def summarize(children):
            summarize.last_usage = (999, 999)
            raise Failed("secret must not be persisted")
        summarize.budget_exempt = True
        view = build_view(self.db, "session:pi:test", 1000, summarize=summarize,
                          reserve_tokens=lambda children: 10, daily_token_limit=100)
        self.assertIn("fold_pending", view["summary_warnings"])
        self.assertEqual(self.db.execute("SELECT tokens FROM chat_summary_usage WHERE usage_date=?",
                                         (date.today().isoformat(),)).fetchone()[0], 14)

    def test_callback_usage_settles_failed_call_and_does_not_reuse_stale_value(self):
        from datetime import date
        for i in range(2):
            self.add("x" * 700 + str(i))
        calls = []
        class Failed(Exception):
            pass
        def summarize(children):
            self.assertIsNone(summarize.last_usage)
            calls.append(children)
            summarize.last_usage = (7, 0)
            raise Failed("not persisted")
        summarize.last_usage = (999, 999)
        build_view(self.db, "session:pi:test", 500, summarize=summarize,
                   reserve_tokens=lambda children: 10, daily_token_limit=100)
        day = date.today().isoformat()
        self.assertEqual(self.db.execute("SELECT tokens FROM chat_summary_usage WHERE usage_date=?", (day,)).fetchone()[0], 7 * len(calls))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM chat_summary_attempts WHERE usage_state='known' AND input_tokens=7 AND output_tokens=0").fetchone()[0], len(calls))

    def test_summary_attempt_audit_is_secret_free_and_survives_reopen(self):
        import os, tempfile
        fd, path = tempfile.mkstemp()
        os.close(fd)
        self.addCleanup(lambda: os.path.exists(path) and os.unlink(path))
        self.db.close()
        self.db = sqlite3.connect(path)
        store.ensure_schema(self.db)
        ensure_schema(self.db)
        now = store.now()
        self.db.execute("INSERT INTO logs(log_id,agent,created_at,updated_at,total) VALUES ('session:pi:test','pi',?,?,0)", (now, now))
        for i in range(4):
            self.add("x" * 500 + str(i))
        class Failure(Exception):
            usage = (5, 2)
        def fail(children):
            raise Failure("secret prompt and response")
        fail.last_fm_failure_kind = "timeout"
        build_view(self.db, "session:pi:test", 1000, summarize=fail,
                   reserve_tokens=lambda children: 10, daily_token_limit=100)
        self.db.close()
        self.db = sqlite3.connect(path)
        row = self.db.execute("SELECT scope,scope_id,interval_start,interval_end,outcome,failure_kind,usage_state,input_tokens,output_tokens FROM chat_summary_attempts LIMIT 1").fetchone()
        self.assertEqual(row, ("session", "session:pi:test", 0, 3, "failure", "timeout", "known", 5, 2))
        schema = " ".join(r[1] for r in self.db.execute("PRAGMA table_info(chat_summary_attempts)"))
        self.assertNotIn("prompt", schema.lower())
        self.assertNotIn("response", schema.lower())

    def test_old_v2_schema_migrates_audit_table_idempotently(self):
        self.db.execute("DROP TABLE chat_summary_attempts")
        ensure_schema(self.db)
        ensure_schema(self.db)
        self.assertIsNotNone(self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_summary_attempts'").fetchone())

    def test_local_provider_crash_keeps_reservation_and_daily_limit_blocks_retry(self):
        from datetime import date
        for i in range(4):
            self.add("x" * 500 + str(i))
        calls = []
        def local_crash(children):
            calls.append(children)
            local_crash.budget_exempt = False  # retry would now use the subscription-backed fallback
            raise RuntimeError("synthetic local FM crash")
        local_crash.budget_exempt = True
        kwargs = dict(summarize=local_crash, reserve_tokens=lambda children: 30, daily_token_limit=30)
        first = build_view(self.db, "session:pi:test", 1000, **kwargs)
        second = build_view(self.db, "session:pi:test", 1000, **kwargs)
        day = date.today().isoformat()
        self.assertEqual(len(calls), 1)
        self.assertIn("summary_provider_failed", first["summary_warnings"])
        self.assertIn("failed_summary_usage_unknown_reserved", first["summary_warnings"])
        self.assertIn("daily_summary_budget_insufficient_for_reservation", second["summary_warnings"])
        self.assertEqual(self.db.execute("SELECT tokens FROM chat_summary_usage WHERE usage_date=?", (day,)).fetchone()[0], 30)

    def test_local_fm_invalid_success_is_exempt_but_pending(self):
        from cos_memory.chat.view import SummaryResult
        from datetime import date
        for i in range(4):
            self.add("x" * 500 + str(i))
        responses = (("", 512, True), ("z" * 600, 600, False), ("日" * 200, 600, False))
        calls = []
        current = {"response": ""}
        def summarize(children):
            calls.append(children)
            return SummaryResult(current["response"], None, provider_known=True, budget_exempt=True)
        summarize.budget_exempt = True
        for response, estimate, pending in responses:
            with self.subTest(response_bytes=len(response.encode("utf-8"))):
                current["response"] = response
                self.db.execute("DELETE FROM chat_nodes WHERE log_id='session:pi:test'")
                self.db.execute("DELETE FROM chat_summary_usage")
                self.db.execute("DELETE FROM chat_summary_estimated_usage")
                calls_before = len(calls)
                view = build_view(self.db, "session:pi:test", 1000, summarize=summarize,
                                  reserve_tokens=lambda children: 512, daily_token_limit=0)
                call_delta = len(calls) - calls_before
                day = date.today().isoformat()
                self.assertIn("summary_usage_local_fm_exempt", view["summary_warnings"])
                self.assertNotIn("summary_usage_unknown_reserved", view["summary_warnings"])
                has_pending = self.db.execute("SELECT 1 FROM chat_nodes WHERE log_id='session:pi:test' AND method='provisional' LIMIT 1").fetchone() is not None
                self.assertEqual(has_pending, pending)
                if response:
                    self.assertIn("…[省略]", view["text"])
                    self.assertNotIn(response, view["text"])
                    self.assertLessEqual(max(len(row[0].encode("utf-8")) for row in self.db.execute(
                        "SELECT text FROM chat_nodes WHERE log_id='session:pi:test' AND method LIKE 'summary_fm%'")), 512)
                self.assertEqual(self.db.execute("SELECT tokens FROM chat_summary_usage WHERE usage_date=?", (day,)).fetchone()[0], 0)
                self.assertEqual(self.db.execute("SELECT tokens FROM chat_summary_estimated_usage WHERE usage_date=?", (day,)).fetchone()[0], estimate * call_delta)
        self.assertTrue(calls)

    def test_local_fm_summary_is_exempt_and_estimate_is_separate(self):
        from cos_memory.chat.view import SummaryResult
        from datetime import date
        for i in range(4):
            self.add("x" * 500 + str(i))
        calls = []
        def summarize(children):
            calls.append(children)
            return SummaryResult("local summary", None, provider_known=True, budget_exempt=True)
        summarize.budget_exempt = True
        view = build_view(self.db, "session:pi:test", 1000, summarize=summarize,
                          reserve_tokens=lambda children: 20, daily_token_limit=0)
        day = date.today().isoformat()
        self.assertTrue(calls)
        self.assertEqual(self.db.execute("SELECT tokens FROM chat_summary_usage WHERE usage_date=?", (day,)).fetchone()[0], 0)
        self.assertEqual(self.db.execute("SELECT tokens FROM chat_summary_estimated_usage WHERE usage_date=?", (day,)).fetchone()[0], 512 * len(calls))
        self.assertIn("summary_usage_local_fm_exempt", view["summary_warnings"])

    def test_missing_summary_falls_back_and_quota_is_separate(self):
        for i in range(4):
            self.add('x' * 500 + str(i))
        calls = []
        view = build_view(self.db, 'session:pi:test', 1024, summarize=lambda lines: calls.append(lines) or ('summary', 200001))
        self.assertTrue(calls)
        self.assertIn('未要約', view['text'])
        self.assertEqual(self.db.execute('SELECT tokens FROM chat_summary_usage').fetchone()[0],200001)


if __name__ == '__main__':
    unittest.main()
