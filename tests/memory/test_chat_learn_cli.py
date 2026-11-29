import json
import sqlite3
import unittest
from unittest import mock

import helpers
from cos_memory.chat.segment import interval_id
from cos_memory.chat.store import put_body
from cos_memory.chat.view import ensure_schema as ensure_view_schema
from cos_memory.review.provider import FakeProvider
from cos_memory.store.db import connect
from cos_memory.store.migrate import ensure_schema


class ChatLearnCommandTest(helpers.CompanionCase):
    def setUp(self):
        super().setUp()
        self.force_legacy_learn = False
        self.init(codex=False, claude=False, extra='\n[review]\nprovider = "pi"\n')
        conn = connect(self.home / 'companion.sqlite3')
        ensure_schema(conn)
        from cos_memory.chat.store import ensure_schema as ensure_chat_schema
        ensure_chat_schema(conn)
        ensure_view_schema(conn)
        conn.execute("INSERT INTO projects VALUES ('proj-a','[]','project','now')")
        conn.execute("INSERT INTO logs(log_id,agent,project,title,created_at,updated_at,total) VALUES ('session:pi:v2','pi','proj-a','synthetic','now','now',1)")
        body_id = put_body(conn, 'A synthetic chat fact.')
        conn.execute("INSERT INTO messages VALUES ('session:pi:v2',0,'user',NULL,'source','0','msg',?,23)", (body_id,))
        conn.execute("INSERT INTO chat_nodes VALUES ('session:pi:v2',0,0,'A synthetic chat fact.','original','now')")
        conn.commit()
        conn.close()
        interval = interval_id('session:pi:v2', 0, 0)
        self.provider = FakeProvider(json.dumps({'action':'propose_memory','proposals':[{'type':'memory','target_id':None,
            'scope':'proj-a','summary':'fact','candidate_text':'Synthetic learned memory.','evidence_refs':[interval],
            'uncertainties':[]}],'needs_evidence':[]}))

    def _run_command(self, *args):
        with mock.patch('cos_memory.chat.ingest.discover_sources', return_value=[]), mock.patch(
                'cos_memory.review.provider.make_provider', return_value=self.provider):
            return self.cli(*args)

    def test_cos_learn_defaults_to_chat_interval_without_digest_creation(self):
        code, out, err = self._run_command('learn', '--limit', '1')
        self.assertEqual(code, 0, err)
        self.assertIn('published=1', out)
        self.assertIn('interval: [0,0]', self.provider.prompts[0])
        call_count = len(self.provider.prompts)
        second_code, second_out, second_err = self._run_command('learn', '--limit', '1')
        self.assertEqual(second_code, 0, second_err)
        self.assertIn('processed=0', second_out)
        self.assertEqual(len(self.provider.prompts), call_count)
        conn = sqlite3.connect(self.home / 'companion.sqlite3')
        try:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM digests').fetchone()[0], 0)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM memory_entries WHERE status="published"').fetchone()[0], 1)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM chat_knowledge_origins').fetchone()[0], 1)
        finally:
            conn.close()

    def test_schedule_run_uses_chat_learn_without_creating_digests(self):
        code, out, err = self._run_command('schedule', 'run', '--limit', '1')
        self.assertEqual(code, 0, err)
        self.assertIn('published=1', out)
        conn = sqlite3.connect(self.home / 'companion.sqlite3')
        try:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM digests').fetchone()[0], 0)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM chat_knowledge_origins').fetchone()[0], 1)
        finally:
            conn.close()
