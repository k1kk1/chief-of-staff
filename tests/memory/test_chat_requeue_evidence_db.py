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

    def prepare_legacy_native_backup(self):
        with sqlite3.connect(self.backup) as old:
            candidates = old.execute('SELECT * FROM chat_triage_candidates').fetchall()
        with connect(self.db) as db:
            db.executemany('INSERT INTO chat_triage_candidates VALUES (?,?,?,?,?,?,?,?,?)', candidates)
            db.execute("UPDATE logs SET agent='codex' WHERE log_id='log'")
            db.execute("UPDATE chat_triage_candidates SET agent='codex',generation=1")
            db.execute("UPDATE chat_sources SET fingerprint='source-fingerprint' WHERE log_id='log'")
            db.execute("INSERT INTO sessions(session_id,agent_kind,native_session_id,project_id,first_seen_at,last_seen_at) VALUES ('session','codex','log','p','now','now')")
            db.execute("INSERT INTO log_sources(source_id,agent_kind,path,session_id) VALUES ('native','codex','/synthetic/source','session')")
            db.execute("INSERT INTO watermarks VALUES ('native',1,'inode','dev',64,?,1000,'v1','now')", ('a'*64,))
            db.execute("INSERT INTO chat_source_generation_state VALUES ('source',1)")
            db.execute("INSERT INTO chat_source_generation_proofs VALUES ('source','native',1,1000,'source-fingerprint')")
            for i in range(27):
                start, end = 10*i, 10*i+10
                db.execute("INSERT INTO chat_message_offsets VALUES ('log','source',?,?,?)", (f'msg-{i}',start,end))
                db.execute("INSERT INTO chat_message_generations VALUES ('log','source',?,1)", (f'msg-{i}',))
                db.execute("INSERT INTO events VALUES (?,'session','native',1,?,?,'user_message','now','{}',0,'1','v1')", (f'event-{i}',start,end))
            with sqlite3.connect(self.backup) as target:
                db.backup(target)
            db.execute('DELETE FROM chat_triage_candidates')
        db.close()
        with sqlite3.connect(self.backup) as db:
            db.execute('DROP TABLE chat_message_generations')
            db.execute('DROP TABLE chat_source_generation_state')
            db.execute('DROP TABLE chat_source_generation_proofs')

    def test_legacy_native_backup_proves_27_and_rolls_back(self):
        self.prepare_legacy_native_backup()
        before = self.backup.read_bytes()
        result = self.select(self.backup)
        self.assertEqual((result['matched'], result['evidence_mismatch']), (27, 0))
        self.assertEqual(before, self.backup.read_bytes())
        with connect(self.db) as db:
            with self.assertRaisesRegex(RuntimeError, 'rollback'):
                with write_transaction(db):
                    self.assertEqual(enqueue(db, result, 'no_learn'), 27)
                    raise RuntimeError('rollback')
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='chat_retry_requests'").fetchone())
            with write_transaction(db):
                self.assertEqual(enqueue(db, result, 'no_learn'), 27)
                self.assertEqual(enqueue(db, result, 'no_learn'), 0)
                snap = json.loads(db.execute('SELECT snapshot_json FROM chat_retry_evidence LIMIT 1').fetchone()[0])
                self.assertEqual(snap['candidate']['generation'], 1)
                self.assertEqual(snap['messages'][0][3], 1)
        self.assertEqual(before, self.backup.read_bytes())

    def test_legacy_resequences_27_candidates_without_changing_identity(self):
        self.prepare_legacy_native_backup()
        with connect(self.db) as db:
            db.execute('UPDATE messages SET seq=seq+100')
        result = self.select(self.backup)
        self.assertEqual((result['matched'], result['evidence_mismatch']), (27, 0))
        with connect(self.db) as db, write_transaction(db):
            self.assertEqual(enqueue(db, result, 'no_learn'), 27)
            snap = json.loads(db.execute('SELECT snapshot_json FROM chat_retry_evidence WHERE request_id=1').fetchone()[0])
            self.assertEqual(snap['candidate']['candidate_id'], 'candidate-0')
            self.assertEqual((snap['candidate']['start_seq'], snap['messages'][0][0]), (100, 100))
            self.assertEqual(snap['messages'][0][2:4], ['msg-0', 1])
        from cos_memory.chat.candidate_view import build_candidate_view
        from cos_memory.learn import run_chat_candidate_learn
        from cos_memory.normalize.redact import Redactor
        from cos_memory.review.provider import FakeProvider
        candidate = dict(snap['candidate'], message_ids=['msg-0'])
        with connect(self.db) as db:
            view = build_candidate_view(db, candidate)
        cfg = SimpleNamespace(review=SimpleNamespace(review_max_input_tokens=10000, daily_token_budget=100000), timezone='UTC')
        result = run_chat_candidate_learn(self.db, cfg,
            FakeProvider('{"action":"learn_none","proposals":[],"needs_evidence":[]}'), Redactor(b'x' * 32),
            candidate_id=candidate['candidate_id'], log_id='log', message_ids=candidate['message_ids'],
            start_seq=100, end_seq=100, rendered_view=view['text'], view_candidate_id=view['candidate_id'],
            view_message_ids_hash=view['message_ids_hash'], retry_request_id=1)
        self.assertEqual(result.no_learn, 1)
        with connect(self.db) as db:
            self.assertEqual(db.execute('SELECT state FROM chat_retry_requests WHERE request_id=1').fetchone()[0], 'completed')

    def test_legacy_resequence_interleaved_messages_only_exact_uids_are_learned(self):
        self.prepare_legacy_native_backup()
        encoded = json.dumps(['msg-0','msg-1'], separators=(',', ':'))
        with sqlite3.connect(self.backup) as db:
            db.execute("UPDATE chat_triage_candidates SET end_seq=1,message_ids_json=?,message_ids_hash=? WHERE candidate_id='candidate-0'",
                       (encoded, hashlib.sha256(encoded.encode()).hexdigest()))
        with connect(self.db) as db:
            db.execute('UPDATE messages SET seq=100+seq*4')
            body = put_body(db, 'other source synthetic')
            db.execute("INSERT INTO messages VALUES ('log',101,'user',NULL,'other','10','other-id',?,22)", (body,))
        result = self.select(self.backup)
        self.assertEqual((result['matched'], result['evidence_mismatch']), (27, 0))
        evidence = result['backup_evidence'][1]['snapshot']
        self.assertEqual([x[2] for x in evidence['messages']], ['msg-0','msg-1'])
        self.assertEqual([x[0] for x in evidence['messages']], [100,104])
        with connect(self.db) as db:
            db.execute("UPDATE messages SET source_id='source' WHERE source_uid='other-id'")
        result = self.select(self.backup)
        self.assertEqual((result['matched'], result['evidence_mismatch']), (27, 0))
        snap = result['backup_evidence'][1]['snapshot']
        self.assertEqual(snap['candidate']['selection'], 'exact_ids')
        self.assertEqual([x[2] for x in snap['messages']], ['msg-0','msg-1'])
        with connect(self.db) as db, write_transaction(db):
            self.assertEqual(enqueue(db, result, 'no_learn'), 27)
            self.assertEqual(enqueue(db, result, 'no_learn'), 0)
            late = put_body(db, 'late extra synthetic')
            db.execute("INSERT INTO messages VALUES ('log',102,'tool',NULL,'source','12','late-extra',?,20)", (late,))
        from cos_memory.chat.candidate_view import build_candidate_view
        from cos_memory.learn import run_chat_candidate_learn
        from cos_memory.normalize.redact import Redactor
        from cos_memory.review.provider import FakeProvider
        candidate = dict(snap['candidate'], message_ids=['msg-0','msg-1'])
        with connect(self.db) as db:
            view = build_candidate_view(db, candidate)
        self.assertNotIn('other source synthetic', view['text'])
        self.assertNotIn('late extra synthetic', view['text'])
        response = json.dumps({'action':'propose_memory','proposals':[{'type':'memory','target_id':None,
            'scope':'p','summary':'fact','candidate_text':'A synthetic fact from the selected messages.',
            'evidence_refs':[candidate['candidate_id']],'uncertainties':[]}],'needs_evidence':[]})
        cfg = SimpleNamespace(review=SimpleNamespace(review_max_input_tokens=10000, daily_token_budget=100000), timezone='UTC')
        provider = FakeProvider(response)
        learn = lambda: run_chat_candidate_learn(self.db, cfg, provider, Redactor(b'x'*32),
            candidate_id=candidate['candidate_id'], log_id='log', message_ids=candidate['message_ids'],
            start_seq=100, end_seq=104, rendered_view=view['text'], view_candidate_id=view['candidate_id'],
            view_message_ids_hash=view['message_ids_hash'], retry_request_id=1)
        with patch('cos_memory.learn.tokens_used_today', return_value=10**12):
            self.assertEqual(learn().stopped, 'budget')
        self.assertEqual(provider.prompts, [])
        self.assertEqual(learn().published, 1)
        self.assertNotIn('other source synthetic', provider.prompts[0])
        self.assertNotIn('late extra synthetic', provider.prompts[0])
        with connect(self.db) as db:
            origin = db.execute('SELECT message_ids_json FROM chat_origin_history').fetchone()[0]
            self.assertEqual(json.loads(origin), ['msg-0','msg-1'])
            self.assertEqual(db.execute("SELECT state FROM chat_retry_requests WHERE request_id=1").fetchone()[0], 'completed')

    def test_legacy_resequence_rejects_reorder_kind_and_project_changes(self):
        self.prepare_legacy_native_backup()
        encoded = json.dumps(['msg-0','msg-1'], separators=(',', ':'))
        with sqlite3.connect(self.backup) as db:
            db.execute("UPDATE chat_triage_candidates SET end_seq=1,message_ids_json=?,message_ids_hash=? WHERE candidate_id='candidate-0'",
                       (encoded, hashlib.sha256(encoded.encode()).hexdigest()))
        with connect(self.db) as db:
            db.execute('UPDATE messages SET seq=100+seq*2')
            db.execute("UPDATE messages SET seq=99 WHERE source_uid='msg-1'")
            db.execute("UPDATE messages SET kind='tool' WHERE source_uid='msg-2'")
        result = self.select(self.backup)
        self.assertEqual((result['matched'], result['evidence_mismatch']), (25, 2))
        with connect(self.db) as db:
            db.execute("UPDATE logs SET project='other' WHERE log_id='log'")
        result = self.select(self.backup)
        self.assertEqual((result['matched'], result['evidence_mismatch']), (0, 27))

    def test_legacy_current_changes_and_stale_preview_are_rejected(self):
        self.prepare_legacy_native_backup()
        selection = self.select(self.backup)
        self.assertEqual(selection['matched'], 27)
        with connect(self.db) as db:
            db.execute("UPDATE message_bodies SET body='changed' WHERE body_id=(SELECT body_id FROM messages WHERE seq=0)")
            db.execute("DELETE FROM messages WHERE seq=1")
            db.execute("UPDATE audit_metrics SET recorded_at='2026-01-02T11:00:00Z' WHERE metric_id=3")
            with write_transaction(db):
                self.assertEqual(enqueue(db, selection, 'no_learn'), 24)
        # The queue carries current, verified generation snapshots, never an
        # inferred generation from the legacy database.
        with connect(self.db) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM chat_retry_requests').fetchone()[0], 24)

    def test_legacy_requires_offsets_watermark_events_and_current_proof(self):
        self.prepare_legacy_native_backup()
        with sqlite3.connect(self.backup) as db:
            db.execute("DELETE FROM chat_message_offsets WHERE source_uid='msg-0'")
            db.execute("DELETE FROM events WHERE event_id='event-1'")
            db.execute("UPDATE events SET safe_payload='different' WHERE event_id='event-2'")
        result = self.select(self.backup)
        self.assertEqual((result['matched'], result['evidence_mismatch']), (24, 3))
        with connect(self.db) as db:
            db.execute("DELETE FROM chat_source_generation_proofs WHERE source_id='source'")
        result = self.select(self.backup)
        self.assertEqual((result['matched'], result['evidence_mismatch']), (0, 27))
        with connect(self.db) as db:
            db.execute("INSERT INTO chat_source_generation_proofs VALUES ('source','native',1,1000,'source-fingerprint')")
        with sqlite3.connect(self.backup) as db:
            db.execute("UPDATE watermarks SET head_hash=? WHERE source_id='native'", ('b'*64,))
        result = self.select(self.backup)
        self.assertEqual((result['matched'], result['evidence_mismatch']), (0, 27))

    def test_missing_backup_candidate_is_counted(self):
        with sqlite3.connect(self.backup) as db:
            db.execute("DELETE FROM chat_triage_candidates WHERE candidate_id='candidate-0'")
        result = self.select(self.backup)
        self.assertEqual(result['matched'], 26)
        self.assertEqual(result['candidate_unrecoverable'], 1)


if __name__ == '__main__':
    unittest.main()
