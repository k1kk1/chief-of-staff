import json
import re
import sqlite3
import unittest
from unittest import mock

import helpers
from cos_memory.review.provider import FakeProvider


class CandidateProvider(FakeProvider):
    def complete(self, prompt):
        self.prompts.append(prompt)
        candidate_id = re.search(r"candidate_id: (chat-candidate:[^\n]+)", prompt).group(1)
        return json.dumps({"action":"propose_memory", "proposals":[{
            "type":"memory", "target_id":None, "scope":"proj-a",
            "summary":"synthetic source fact", "candidate_text":f"Synthetic exact-source fact {candidate_id[-8:]}.",
            "evidence_refs":[candidate_id], "uncertainties":[]}], "needs_evidence":[]})


class CandidateLearnCliTests(helpers.CompanionCase):
    def setUp(self):
        super().setUp()
        self.force_legacy_learn = False
        self.init(codex=False, claude=False, extra='\n[review]\nprovider = "pi"\n')
        from cos_memory.chat.store import put_body
        from cos_memory.store.db import connect
        from cos_memory.store.migrate import ensure_schema
        db = connect(self.home / 'companion.sqlite3')
        ensure_schema(db)
        from cos_memory.chat.store import ensure_schema as ensure_chat_schema
        ensure_chat_schema(db)
        db.execute("INSERT INTO projects VALUES ('proj-a','[]','project','now')")
        db.execute("INSERT INTO logs(log_id,agent,project,title,created_at,updated_at,total) VALUES ('session:pi:interleaved','pi','proj-a','synthetic','now','now',4)")
        messages = [('user','Please keep this first synthetic setting.'),('talk','I will keep the first setting.'),
                    ('user','Please remember this second synthetic choice.'),('talk','The second choice is noted.')]
        for seq,(kind,text) in enumerate(messages):
            source = 'source-a' if seq < 2 else 'source-b'
            body_id = put_body(db, text)
            db.execute("INSERT INTO messages VALUES ('session:pi:interleaved',?,?,? ,?,?,?, ?,?)",
                       (seq,kind,'2026-01-01T00:00:00Z',source,str(seq),f'msg-{seq}',body_id,len(text.encode())))
            db.execute("INSERT INTO chat_nodes VALUES ('session:pi:interleaved',0,?,?, 'original','now')", (seq,text))
        db.commit()
        db.close()
        self.provider = CandidateProvider('')

    def run_learn(self):
        with mock.patch('cos_memory.chat.ingest.discover_sources', return_value=[]), mock.patch(
                'cos_memory.review.provider.make_provider', return_value=self.provider):
            return self.cli('learn', '--limit', '5')

    def test_interleaved_source_candidate_stops_at_daily_budget(self):
        from cos_memory.store.db import connect
        from cos_memory.util import now_iso
        with connect(self.home / 'companion.sqlite3') as db:
            db.execute("INSERT INTO audit_metrics(job_kind,input_tokens,output_tokens,recorded_at) VALUES ('learn',200000,0,?)", (now_iso(),))
        code, out, err = self.run_learn()
        self.assertEqual(code, 4, err)
        self.assertIn('stopped=budget', out)
        self.assertEqual(self.provider.prompts, [])
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM chat_origin_history').fetchone()[0], 0)

    def test_interleaved_sources_use_candidate_view_and_publish_exact_origins_once(self):
        code, out, err = self.run_learn()
        self.assertEqual(code, 0, err)
        self.assertIn('published=2', out)
        self.assertEqual(len(self.provider.prompts), 2)
        self.assertTrue(all('candidate_id: chat-candidate:' in prompt for prompt in self.provider.prompts))
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            rows = db.execute("SELECT message_ids_json FROM chat_origin_history ORDER BY start_seq").fetchall()
            self.assertEqual([json.loads(row[0]) for row in rows], [['msg-0','msg-1'], ['msg-2','msg-3']])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM chat_candidate_views').fetchone()[0], 2)
        code, out, err = self.run_learn()
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.provider.prompts), 2)
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM chat_origin_history').fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM memory_entries WHERE status='published'").fetchone()[0], 2)
