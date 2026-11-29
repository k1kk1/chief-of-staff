import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO

from cos_memory.chat.requeue_preview import preview
from cos_memory.cli import main


class RequeuePreviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / 'synthetic.db'
        db = sqlite3.connect(self.db)
        self.addCleanup(db.close)
        self.conn = db
        db.executescript('''
          CREATE TABLE chat_learn_jobs(job_id INTEGER PRIMARY KEY,log_id TEXT,start_seq INTEGER,end_seq INTEGER,state TEXT,result TEXT,created_at TEXT);
          CREATE TABLE audit_metrics(metric_id INTEGER PRIMARY KEY,job_kind TEXT,job_ref TEXT,recorded_at TEXT);
          CREATE TABLE chat_triage_candidates(candidate_id TEXT,log_id TEXT,source_id TEXT,start_seq INTEGER,end_seq INTEGER,message_ids_json TEXT,message_ids_hash TEXT);
          CREATE TABLE messages(log_id TEXT,source_id TEXT,source_uid TEXT,seq INTEGER);
        ''')
        db.executemany('INSERT INTO messages VALUES(?,?,?,?)', [('log','s1','a',0),('log','s2','b',1),('log','s1','c',2),('log','s1','d',3)])
        ids = json.dumps(['a','c'], separators=(',', ':'))
        db.execute('INSERT INTO chat_triage_candidates VALUES(?,?,?,?,?,?,?)', ('cand','log','s1',0,2,ids,hashlib.sha256(ids.encode()).hexdigest()))
        key = 'candidate-job:' + hashlib.sha256(b'cand').hexdigest()
        db.executemany('INSERT INTO chat_learn_jobs VALUES(?,?,?,?,?,?,?)', [
            (1,key,0,0,'completed','learn_none','2020-01-01'),
            (2,'log',3,3,'failed','ValueError','2020-01-01'),
            (3,'log',0,2,'completed','learn_none','2020-01-01'),
            (4,'missing',0,0,'failed','ProviderError','2020-01-01'),
            (5,'old',0,0,'completed','learn_none','2020-01-01'),
            (6,'success',0,0,'completed','propose_memory','2020-01-01'),
        ])
        db.executemany('INSERT INTO audit_metrics VALUES(?,?,?,?)', [
            (1,'learn','candidate:cand','2026-01-02T10:00:00+00:00'),
            (2,'learn','chat-job:2:failed','2026-01-02T11:00:00+00:00'),
            (3,'learn','chat-job:3','2026-01-02T11:00:00+00:00'),
            (4,'learn','chat-job:5','2026-01-01T11:00:00+00:00'),
            (5,'learn','chat-job:6','2026-01-02T11:00:00+00:00'),
            (6,'learn','chat-interval:opaque:failed','2026-01-02T11:00:00+00:00'),
        ])
        db.commit()

    def test_exact_audit_and_source_identity_and_unknown_failures(self):
        before = self.db.read_bytes()
        result = preview(self.db, 'no_learn', '2026-01-02T00:00:00Z')
        self.assertEqual(result['job_metrics'], {1: 1})
        self.assertEqual(result['invalid_source'], 1)
        self.assertEqual(result['failed_time_unknown'], 1)
        self.assertEqual(preview(self.db, 'failed', '2026-01-02T00:00:00Z')['job_metrics'], {2: 2})
        self.assertEqual(preview(self.db, 'failed', '2026-01-02T12:00:00Z')['matched'], 0)
        self.assertEqual(before, self.db.read_bytes())

    def test_new_candidate_failure_audit_is_identified_without_rewriting_history(self):
        self.conn.execute("UPDATE chat_learn_jobs SET state='failed',result='ValueError' WHERE job_id=1")
        self.conn.execute("INSERT INTO audit_metrics VALUES(7,'learn','candidate:cand:failed','2026-01-02T12:00:00+00:00')")
        self.conn.commit()
        self.assertEqual(preview(self.db, 'failed', '2026-01-02T00:00:00Z')['job_metrics'], {1: 7, 2: 2})
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM audit_metrics').fetchone()[0], 7)

    def test_changed_candidate_identity_rejected(self):
        self.conn.execute("UPDATE messages SET source_id='other' WHERE source_uid='c'")
        self.conn.commit()
        self.assertEqual(preview(self.db, 'no_learn', '2026-01-02T00:00:00Z')['matched'], 0)

    def test_preview_cli_is_read_only_and_requeue_execution_fails_closed(self):
        paths = SimpleNamespace(db=self.db)
        before = self.db.read_bytes()
        output = StringIO()
        with patch('cos_memory.cli.resolve_paths', return_value=paths), redirect_stdout(output):
            code = main(['learn','--preview','--requeue','no_learn','--since','2026-01-02T00:00:00Z'])
        self.assertEqual(code, 0)
        self.assertIn('matched=1', output.getvalue())
        self.assertIn('未実装', output.getvalue())
        with patch('cos_memory.cli.resolve_paths', return_value=paths), redirect_stderr(StringIO()):
            self.assertEqual(main(['learn','--requeue','no_learn','--since','2026-01-02T00:00:00Z']), 2)
        self.assertEqual(before, self.db.read_bytes())

    def test_timezone_required(self):
        with self.assertRaises(ValueError):
            preview(self.db, 'no_learn', '2026-01-02')


if __name__ == '__main__':
    unittest.main()
