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
        view = build_view(self.db, "session:pi:test", 1000,
            summarize=lambda children: calls.append(children) or SummaryResult("fallback summary", None, provider_known=True),
            reserve_tokens=lambda children: 10, daily_token_limit=30)
        day = date.today().isoformat()
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.db.execute("SELECT tokens FROM chat_summary_usage WHERE usage_date=?", (day,)).fetchone()[0], 30)
        self.assertIsNone(self.db.execute("SELECT tokens FROM chat_summary_estimated_usage WHERE usage_date=?", (day,)).fetchone())
        self.assertIn("summary_usage_unknown_reserved", view["summary_warnings"])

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
        self.assertEqual(self.db.execute("SELECT tokens FROM chat_summary_estimated_usage WHERE usage_date=?", (day,)).fetchone()[0], 20 * len(calls))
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
