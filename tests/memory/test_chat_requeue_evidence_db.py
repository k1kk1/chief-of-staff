import hashlib
import json
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from cos_memory.chat.requeue import enqueue
from cos_memory.chat.requeue_preview import preview
from cos_memory.chat.segment import ensure_schema as ensure_segment
from cos_memory.chat.store import ensure_schema as ensure_chat, put_body
from cos_memory.cli import main
from cos_memory.store.db import connect, write_transaction
from cos_memory.store.migrate import ensure_schema


class BackupEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = self.root / 'current.sqlite3'
        self.backup = self.root / 'backup.sqlite3'
        with connect(self.db) as db:
            ensure_schema(db)
            ensure_chat(db)
            ensure_segment(db)
            db.execute("INSERT INTO projects VALUES ('p','[]','project','now')")
            db.execute("INSERT INTO logs(log_id,agent,project,title,created_at,updated_at,total) VALUES ('log','pi','p','synthetic','now','now',27)")
            db.execute("INSERT INTO chat_sources(log_id,source_id,source_path) VALUES ('log','source','/synthetic/source')")
            for i in range(27):
                uid, cid, body = f'msg-{i}', f'candidate-{i}', f'synthetic body {i}'
                body_id = put_body(db, body)
                db.execute("INSERT INTO messages VALUES ('log',?,'user',NULL,'source',?,?,?,?)", (i,str(i),uid,body_id,len(body)))
                encoded = json.dumps([uid], separators=(',', ':'))
                digest = hashlib.sha256(encoded.encode()).hexdigest()
                db.execute('INSERT INTO chat_triage_candidates VALUES (?,?,?,?,?,?,?,?,?)', (cid,'log','pi','source',0,i,i,encoded,digest))
                key = 'candidate-job:' + hashlib.sha256(cid.encode()).hexdigest()
                db.execute("INSERT INTO chat_learn_jobs(job_id,log_id,start_seq,end_seq,state,result,created_at) VALUES (?,?,0,0,'completed','learn_none','now')", (i+1,key))
                db.execute("INSERT INTO audit_metrics(metric_id,job_kind,job_ref,recorded_at) VALUES (?,'learn',?,'2026-01-02T10:00:00Z')", (i+1,'candidate:'+cid))
            with sqlite3.connect(self.backup) as target:
                db.backup(target)
            db.execute('DELETE FROM chat_triage_candidates')
        db.close()

    def select(self, evidence=None):
        return preview(self.db, 'no_learn', '2026-01-01T00:00:00Z', evidence)

    def test_pruned_27_preview_requeue_and_rollback(self):
        self.assertEqual(self.select()['candidate_unrecoverable'], 27)
        before_current, before_backup = self.db.read_bytes(), self.backup.read_bytes()
        result = self.select(self.backup)
        self.assertEqual((result['matched'], result['candidate_unrecoverable'], result['evidence_mismatch']), (27,0,0))
        output = StringIO()
        with patch('cos_memory.cli.resolve_paths', return_value=SimpleNamespace(db=self.db)), redirect_stdout(output):
            self.assertEqual(main(['learn','--preview','--requeue','no_learn','--since','2026-01-01T00:00:00Z','--evidence-db',str(self.backup)]), 0)
        self.assertIn('matched=27', output.getvalue())
        self.assertEqual(before_current, self.db.read_bytes())
        self.assertEqual(before_backup, self.backup.read_bytes())
        with connect(self.db) as db:
            with self.assertRaisesRegex(RuntimeError, 'rollback'):
                with write_transaction(db):
                    self.assertEqual(enqueue(db, result, 'no_learn'), 27)
                    raise RuntimeError('rollback')
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='chat_retry_requests'").fetchone())
        paths = SimpleNamespace(db=self.db, lock=self.root / 'writer.lock')
        args = ['learn','--requeue','no_learn','--since','2026-01-01T00:00:00Z','--evidence-db',str(self.backup)]
        with patch('cos_memory.cli.resolve_paths', return_value=paths), patch('cos_memory.cli._require_home'):
            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(main(args), 0)
            self.assertIn('queued=27', output.getvalue())
            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(main(args), 0)
            self.assertIn('queued=0', output.getvalue())
        with connect(self.db) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM chat_retry_evidence').fetchone()[0], 27)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM audit_metrics').fetchone()[0], 27)
        self.assertEqual(before_backup, self.backup.read_bytes())

    def test_changed_missing_and_other_backup_rejected(self):
        with connect(self.db) as db:
            db.execute("UPDATE message_bodies SET body='changed' WHERE body_id=(SELECT body_id FROM messages WHERE seq=0)")
            db.execute("DELETE FROM messages WHERE seq=1")
            db.execute("UPDATE audit_metrics SET recorded_at='2026-01-02T11:00:00Z' WHERE metric_id=3")
        result = self.select(self.backup)
        self.assertEqual(result['matched'], 24)
        self.assertEqual(result['evidence_mismatch'], 3)
        other = self.root / 'other.sqlite3'
        with sqlite3.connect(self.backup) as source, sqlite3.connect(other) as target:
            source.backup(target)
        with sqlite3.connect(other) as db:
            db.execute("UPDATE chat_learn_jobs SET created_at='different'")
        result = self.select(other)
        self.assertEqual(result['matched'], 0)
        self.assertEqual(result['evidence_mismatch'], 27)
        with connect(self.db) as db, write_transaction(db):
            self.assertEqual(enqueue(db, self.select(self.backup), 'no_learn'), 24)

    def test_missing_backup_candidate_is_counted(self):
        with sqlite3.connect(self.backup) as db:
            db.execute("DELETE FROM chat_triage_candidates WHERE candidate_id='candidate-0'")
        result = self.select(self.backup)
        self.assertEqual(result['matched'], 26)
        self.assertEqual(result['candidate_unrecoverable'], 1)


if __name__ == '__main__':
    unittest.main()
