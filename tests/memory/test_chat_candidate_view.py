import sqlite3
import unittest

from cos_memory.chat.candidate_view import build_candidate_view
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

    def test_message_change_invalidates_or_rejects_cache(self):
        changed=self.candidate(); changed['message_ids']=['m0','m1']
        with self.assertRaises(ValueError):
            build_candidate_view(self.db,changed)

    def test_view_limit_is_hard_capped(self):
        with self.assertRaises(ValueError):
            build_candidate_view(self.db,self.candidate(),budget=4001)


if __name__ == '__main__':
    unittest.main()
