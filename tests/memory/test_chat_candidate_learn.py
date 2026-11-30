import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from cos_memory.learn import run_chat_candidate_learn
from cos_memory.chat.segment import ensure_schema as ensure_chat_schema
from cos_memory.chat.store import put_body
from cos_memory.normalize.redact import Redactor
from cos_memory.review.provider import FakeProvider
from cos_memory.store.db import connect
from cos_memory.store.migrate import ensure_schema


class ChatCandidateLearnTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "synthetic.db"
        with connect(self.path) as db:
            ensure_schema(db)
            ensure_chat_schema(db)
            db.execute("INSERT INTO projects VALUES ('p','[]','project','now')")
            db.execute("INSERT INTO logs(log_id,agent,project,title,created_at,updated_at,total) VALUES ('log','pi','p','fixture','now','now',4)")
            db.execute("INSERT INTO chat_sources(log_id,source_id,source_path) VALUES ('log','source','/synthetic/source')")
            identities = ["source-a", "source-b", "source-c"]
            for seq, identity in enumerate(identities):
                body_id = put_body(db, f"message {seq}")
                db.execute("INSERT INTO messages VALUES ('log',?,'user',NULL,'source',?,?,?,?)",
                           (seq, str(seq), identity, body_id, len(f"message {seq}")))
            encoded = json.dumps(identities, separators=(",", ":"))
            from cos_memory.util import sha256_hex
            self.message_ids_hash = sha256_hex(encoded)
            db.execute("CREATE TABLE chat_candidate_views(candidate_id TEXT PRIMARY KEY,message_ids_hash TEXT NOT NULL,rendered_view_hash TEXT NOT NULL,source_content_hash TEXT NOT NULL DEFAULT '')")
            self.view = "only candidate messages"
            self.view_hash = sha256_hex(self.view)
            self.source_content_hash = sha256_hex(json.dumps([f"message {i}" for i in range(3)], separators=(",", ":")))
            db.execute("INSERT INTO chat_candidate_views VALUES (?,?,?,?)",
                       ("chat-candidate:synthetic", self.message_ids_hash, self.view_hash, self.source_content_hash))
            db.execute("INSERT INTO chat_triage_candidates VALUES (?,?,?,?,?,?,?,?,?)",
                       ("chat-candidate:synthetic", "log", "pi", "source", 0, 0, 2, encoded, self.message_ids_hash))
        self.cfg = SimpleNamespace(review=SimpleNamespace(review_max_input_tokens=10000, daily_token_budget=100000), timezone="UTC")
        self.redactor = Redactor(b"x" * 32)
        self.candidate_id = "chat-candidate:synthetic"

    def response(self):
        return json.dumps({"action":"propose_memory", "proposals":[{"type":"memory", "target_id":None,
            "scope":"p", "summary":"fact", "candidate_text":"Synthetic exact-source fact.",
            "evidence_refs":[self.candidate_id], "uncertainties":[]}], "needs_evidence":[]})

    def run_candidate(self, provider):
        return run_chat_candidate_learn(self.path, self.cfg, provider, self.redactor,
            candidate_id=self.candidate_id, log_id="log", message_ids=["source-a", "source-b", "source-c"],
            start_seq=0, end_seq=2, rendered_view=self.view,
            view_candidate_id=self.candidate_id, view_message_ids_hash=self.message_ids_hash)

    def test_noncontiguous_identities_publish_atomically_without_false_range_and_retry_is_idempotent(self):
        provider = FakeProvider(self.response())
        self.assertEqual(self.run_candidate(provider).published, 1)
        self.assertIn("candidate_id: " + self.candidate_id, provider.prompts[0])
        self.assertIn("only candidate messages", provider.prompts[0])
        with connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_learn_jobs").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_learn_proposals").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_knowledge_origins").fetchone()[0], 0)
            origin = db.execute("SELECT log_id,start_seq,end_seq,message_ids_json FROM chat_origin_history").fetchone()
            self.assertEqual(tuple(origin), ("log", 0, 2, '["source-a","source-b","source-c"]'))
        self.assertEqual(self.run_candidate(FakeProvider(self.response())).stopped, "idle")

    def test_publication_failure_rolls_back_then_recovers_and_preserves_existing_origins(self):
        with connect(self.path) as db:
            db.execute("INSERT INTO chat_knowledge_origins VALUES ('existing',1,'other-log',4,5)")
            db.execute("CREATE TRIGGER fail_candidate_origin BEFORE INSERT ON chat_origin_history BEGIN SELECT RAISE(ABORT,'synthetic failure'); END")
        failed = self.run_candidate(FakeProvider(self.response()))
        self.assertEqual(failed.failed, 1)
        with connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM memory_entries").fetchone()[0], 0)
            audit = db.execute("SELECT job_ref,input_tokens,recorded_at FROM audit_metrics WHERE job_kind='learn'").fetchone()
            self.assertEqual(audit['job_ref'], 'candidate:' + self.candidate_id + ':failed')
            self.assertGreater(audit['input_tokens'], 0)
            self.assertTrue(audit['recorded_at'])
            self.assertEqual(failed.input_tokens, audit['input_tokens'])
            self.assertEqual(tuple(db.execute("SELECT knowledge_id,version,log_id,start_seq,end_seq FROM chat_knowledge_origins").fetchone()),
                             ('existing',1,'other-log',4,5))
            db.execute("DROP TRIGGER fail_candidate_origin")
        recovered = self.run_candidate(FakeProvider(self.response()))
        self.assertEqual(recovered.published, 1)
        with connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_origin_history").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_knowledge_origins").fetchone()[0], 1)

    def test_backup_evidence_recovers_pruned_candidate_and_executes(self):
        from cos_memory.chat.requeue import enqueue
        from cos_memory.chat.requeue_preview import preview
        self.run_candidate(FakeProvider('{"action":"learn_none","proposals":[],"needs_evidence":[]}'))
        backup = Path(self.tmp.name) / 'backup.db'
        with connect(self.path) as db:
            with sqlite3.connect(backup) as target:
                db.backup(target)
            db.execute('DELETE FROM chat_triage_candidates')
            db.execute('DROP TRIGGER chat_candidate_evidence_no_delete')
            db.execute('DELETE FROM chat_candidate_execution_evidence')
        selection = preview(self.path, 'no_learn', '2000-01-01T00:00:00Z', backup)
        self.assertEqual(selection['matched'], 1)
        with connect(self.path) as db:
            original = tuple(db.execute('SELECT * FROM chat_learn_jobs').fetchone())
            self.assertEqual(enqueue(db, selection, 'no_learn'), 1)
            self.assertEqual(enqueue(db, selection, 'no_learn'), 0)
            request = db.execute('SELECT request_id FROM chat_retry_requests').fetchone()[0]
        result = run_chat_candidate_learn(self.path, self.cfg, FakeProvider(self.response()), self.redactor,
            candidate_id=self.candidate_id, log_id='log', message_ids=['source-a','source-b','source-c'],
            start_seq=0, end_seq=2, rendered_view=self.view, view_candidate_id=self.candidate_id,
            view_message_ids_hash=self.message_ids_hash, retry_request_id=request)
        self.assertEqual(result.published, 1)
        with connect(self.path) as db:
            self.assertEqual(tuple(db.execute('SELECT * FROM chat_learn_jobs').fetchone()), original)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_retry_attempts WHERE outcome='completed'").fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM chat_origin_history').fetchone()[0], 1)

    def test_pruned_execution_evidence_refuses_changed_source_or_project(self):
        from cos_memory.chat.requeue_preview import preview
        from cos_memory.chat.requeue import enqueue
        self.run_candidate(FakeProvider('{"action":"learn_none","proposals":[],"needs_evidence":[]}'))
        with connect(self.path) as db:
            db.execute('DELETE FROM chat_triage_candidates')
        selection = preview(self.path, 'no_learn', '2000-01-01T00:00:00Z')
        self.assertEqual(selection['matched'], 1)
        with connect(self.path) as db:
            db.execute("UPDATE logs SET project='other' WHERE log_id='log'")
        self.assertEqual(preview(self.path, 'no_learn', '2000-01-01T00:00:00Z')['matched'], 0)
        with connect(self.path) as db:
            self.assertEqual(enqueue(db, selection, 'no_learn'), 0)
            db.execute("UPDATE logs SET project='p' WHERE log_id='log'")
            db.execute("UPDATE message_bodies SET body='changed' WHERE body_id=(SELECT body_id FROM messages WHERE seq=0 AND log_id='log')")
        self.assertEqual(preview(self.path, 'no_learn', '2000-01-01T00:00:00Z')['matched'], 0)
        with connect(self.path) as db:
            self.assertEqual(enqueue(db, selection, 'no_learn'), 0)

    def test_pruned_without_historical_evidence_is_not_guessed(self):
        from cos_memory.chat.requeue_preview import preview
        self.run_candidate(FakeProvider('{"action":"learn_none","proposals":[],"needs_evidence":[]}'))
        with connect(self.path) as db:
            db.execute('DELETE FROM chat_triage_candidates')
            db.execute('DROP TRIGGER chat_candidate_evidence_no_delete')
            db.execute('DELETE FROM chat_candidate_execution_evidence')
        self.assertEqual(preview(self.path, 'no_learn', '2000-01-01T00:00:00Z')['matched'], 0)

    def test_retry_preserves_original_and_audit_and_is_idempotent(self):
        from cos_memory.chat.requeue import enqueue
        from cos_memory.chat.requeue_preview import preview
        self.run_candidate(FakeProvider('{"action":"learn_none","proposals":[],"needs_evidence":[]}'))
        selection = preview(self.path, 'no_learn', '2000-01-01T00:00:00Z')
        self.assertEqual(selection['matched'], 1)
        with connect(self.path) as db:
            original = tuple(db.execute('SELECT * FROM chat_learn_jobs').fetchone())
            self.assertEqual(enqueue(db, selection, 'no_learn'), 1)
            self.assertEqual(enqueue(db, selection, 'no_learn'), 0)
            request = db.execute('SELECT request_id FROM chat_retry_requests').fetchone()[0]
        result = run_chat_candidate_learn(self.path, self.cfg, FakeProvider(self.response()), self.redactor,
            candidate_id=self.candidate_id, log_id='log', message_ids=['source-a','source-b','source-c'],
            start_seq=0, end_seq=2, rendered_view=self.view, view_candidate_id=self.candidate_id,
            view_message_ids_hash=self.message_ids_hash, retry_request_id=request)
        self.assertEqual(result.published, 1)
        with connect(self.path) as db:
            self.assertEqual(tuple(db.execute('SELECT * FROM chat_learn_jobs').fetchone()), original)
            self.assertEqual(db.execute('SELECT state FROM chat_retry_requests').fetchone()[0], 'completed')
            attempt = db.execute('SELECT outcome,result FROM chat_retry_attempts').fetchone()
            self.assertEqual(attempt['outcome'], 'completed')
            self.assertEqual(json.loads(attempt['result']), {'action':'propose_memory','published':1,'duplicate':0,'failed':0})
            self.assertEqual(db.execute('SELECT COUNT(*) FROM chat_origin_history').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM audit_metrics WHERE job_kind=\'learn\'').fetchone()[0], 2)
        self.assertEqual(self.run_candidate(FakeProvider(self.response())).stopped, 'idle')
        provider = FakeProvider(self.response())
        duplicate = run_chat_candidate_learn(self.path, self.cfg, provider, self.redactor,
            candidate_id=self.candidate_id, log_id='log', message_ids=['source-a','source-b','source-c'],
            start_seq=0, end_seq=2, rendered_view=self.view, view_candidate_id=self.candidate_id,
            view_message_ids_hash=self.message_ids_hash, retry_request_id=request)
        self.assertEqual(duplicate.stopped, 'invalid_retry_source')
        self.assertEqual(provider.prompts, [])

    def test_old_retry_schema_migrates_without_losing_attempts(self):
        from cos_memory.chat.requeue import enqueue, ensure_schema
        from cos_memory.chat.requeue_preview import preview
        self.run_candidate(FakeProvider('{"action":"learn_none","proposals":[],"needs_evidence":[]}'))
        with connect(self.path) as db:
            enqueue(db, preview(self.path, 'no_learn', '2000-01-01T00:00:00Z'), 'no_learn')
            row = tuple(db.execute('SELECT * FROM chat_retry_requests').fetchone())
            db.execute('DROP TABLE chat_retry_evidence')
            db.execute('DROP TABLE chat_retry_attempts')
            db.execute('DROP TABLE chat_retry_requests')
            db.execute('''CREATE TABLE chat_retry_requests(request_id INTEGER PRIMARY KEY,job_id INTEGER NOT NULL REFERENCES chat_learn_jobs(job_id),metric_id INTEGER NOT NULL REFERENCES audit_metrics(metric_id),outcome TEXT NOT NULL,source_binding TEXT NOT NULL,source_identity TEXT NOT NULL UNIQUE,failed_time_unknown INTEGER NOT NULL,requested_at TEXT NOT NULL,state TEXT NOT NULL DEFAULT 'pending',UNIQUE(job_id,metric_id))''')
            db.execute('''CREATE TABLE chat_retry_attempts(attempt_id INTEGER PRIMARY KEY,request_id INTEGER NOT NULL REFERENCES chat_retry_requests(request_id),outcome TEXT NOT NULL,result TEXT,recorded_at TEXT NOT NULL)''')
            db.execute('INSERT INTO chat_retry_requests VALUES(?,?,?,?,?,?,?,?,?)', row)
            db.execute("INSERT INTO chat_retry_attempts VALUES(17,?,'failed','synthetic','now')", (row[0],))
            ensure_schema(db)
            self.assertEqual(tuple(db.execute('SELECT * FROM chat_retry_requests').fetchone()), row)
            self.assertEqual(tuple(db.execute('SELECT * FROM chat_retry_attempts').fetchone()), (17,row[0],'failed','synthetic','now'))
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(), [])

    def test_three_generations_are_requeueable_but_each_attempt_only_once(self):
        from cos_memory.chat.requeue import enqueue
        from cos_memory.chat.requeue_preview import preview
        response = '{"action":"learn_none","proposals":[],"needs_evidence":[]}'
        self.run_candidate(FakeProvider(response))
        previous_metric = None
        for generation in range(3):
            selection = preview(self.path, 'no_learn', '2000-01-01T00:00:00Z')
            self.assertEqual(selection['matched'], 1)
            metric = next(iter(selection['job_metrics'].values()))
            self.assertNotEqual(metric, previous_metric)
            previous_metric = metric
            with connect(self.path) as db:
                self.assertEqual(enqueue(db, selection, 'no_learn'), 1)
                self.assertEqual(enqueue(db, selection, 'no_learn'), 0)
                request = db.execute('SELECT max(request_id) FROM chat_retry_requests').fetchone()[0]
            result = run_chat_candidate_learn(self.path, self.cfg, FakeProvider(response), self.redactor,
                candidate_id=self.candidate_id, log_id='log', message_ids=['source-a','source-b','source-c'],
                start_seq=0, end_seq=2, rendered_view=self.view, view_candidate_id=self.candidate_id,
                view_message_ids_hash=self.message_ids_hash, retry_request_id=request)
            self.assertEqual(result.no_learn, 1)
        with connect(self.path) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM chat_retry_attempts').fetchone()[0], 3)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM chat_retry_requests').fetchone()[0], 3)

    def test_failed_retry_is_selectable_by_its_own_audit(self):
        from cos_memory.chat.requeue import enqueue
        from cos_memory.chat.requeue_preview import preview
        self.run_candidate(FakeProvider('{"action":"learn_none","proposals":[],"needs_evidence":[]}'))
        with connect(self.path) as db:
            enqueue(db, preview(self.path, 'no_learn', '2000-01-01T00:00:00Z'), 'no_learn')
            request = db.execute('SELECT request_id FROM chat_retry_requests').fetchone()[0]
        result = run_chat_candidate_learn(self.path, self.cfg, FakeProvider('invalid'), self.redactor,
            candidate_id=self.candidate_id, log_id='log', message_ids=['source-a','source-b','source-c'],
            start_seq=0, end_seq=2, rendered_view=self.view, view_candidate_id=self.candidate_id,
            view_message_ids_hash=self.message_ids_hash, retry_request_id=request)
        self.assertEqual(result.failed, 1)
        self.assertEqual(preview(self.path, 'no_learn', '2000-01-01T00:00:00Z')['matched'], 0)
        selection = preview(self.path, 'failed', '2000-01-01T00:00:00Z')
        self.assertEqual(selection['matched'], 1)
        with connect(self.path) as db:
            self.assertEqual(enqueue(db, selection, 'failed'), 1)
            self.assertEqual(enqueue(db, selection, 'failed'), 0)

    def test_same_messages_in_interval_and_candidate_are_queued_only_once(self):
        from cos_memory.chat.requeue import enqueue
        from cos_memory.chat.requeue_preview import preview
        from cos_memory.util import now_iso
        self.run_candidate(FakeProvider('{"action":"learn_none","proposals":[],"needs_evidence":[]}'))
        with connect(self.path) as db:
            cur = db.execute("INSERT INTO chat_learn_jobs(log_id,start_seq,end_seq,state,result,created_at) VALUES('log',0,2,'completed','learn_none',?)", (now_iso(),))
            db.execute("INSERT INTO audit_metrics(job_kind,job_ref,recorded_at) VALUES('learn',?,?)", (f'chat-job:{cur.lastrowid}',now_iso()))
            selection = preview(self.path, 'no_learn', '2000-01-01T00:00:00Z')
            self.assertEqual(selection['matched'], 2)
            self.assertEqual(enqueue(db, selection, 'no_learn'), 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM chat_retry_requests').fetchone()[0], 1)

    def test_retry_budget_and_publication_rollback_survive_restart(self):
        from cos_memory.chat.requeue import enqueue
        from cos_memory.chat.requeue_preview import preview
        self.run_candidate(FakeProvider('{"action":"learn_none","proposals":[],"needs_evidence":[]}'))
        selection = preview(self.path, 'no_learn', '2000-01-01T00:00:00Z')
        with connect(self.path) as db:
            enqueue(db, selection, 'no_learn')
            request = db.execute('SELECT request_id FROM chat_retry_requests').fetchone()[0]
        def retry():
            return run_chat_candidate_learn(self.path, self.cfg, FakeProvider(self.response()), self.redactor,
                candidate_id=self.candidate_id, log_id='log', message_ids=['source-a','source-b','source-c'],
                start_seq=0, end_seq=2, rendered_view=self.view, view_candidate_id=self.candidate_id,
                view_message_ids_hash=self.message_ids_hash, retry_request_id=request)
        self.cfg.review.daily_token_budget = 0
        self.assertEqual(retry().stopped, 'budget')
        self.cfg.review.daily_token_budget = 100000
        with connect(self.path) as db:
            self.assertEqual(db.execute('SELECT state FROM chat_retry_requests').fetchone()[0], 'pending')
            db.execute("CREATE TRIGGER fail_attempt BEFORE INSERT ON chat_retry_attempts BEGIN SELECT RAISE(ABORT,'forced'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            retry()
        with connect(self.path) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM memory_entries').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM chat_retry_attempts').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT state FROM chat_retry_requests').fetchone()[0], 'pending')
            db.execute('DROP TRIGGER fail_attempt')
        self.assertEqual(retry().published, 1)
        with connect(self.path) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM chat_retry_attempts').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM chat_origin_history').fetchone()[0], 1)

    def test_timeout_is_recorded_and_can_be_requeued_after_restart(self):
        from cos_memory.chat.requeue import enqueue
        from cos_memory.chat.requeue_preview import preview
        from cos_memory.review.provider import ProviderTimeout
        class Timeout(FakeProvider):
            def complete(self, prompt):
                raise ProviderTimeout('timeout')
        self.run_candidate(FakeProvider('{"action":"learn_none","proposals":[],"needs_evidence":[]}'))
        with connect(self.path) as db:
            enqueue(db, preview(self.path, 'no_learn', '2000-01-01T00:00:00Z'), 'no_learn')
            request = db.execute('SELECT request_id FROM chat_retry_requests').fetchone()[0]
        def retry(provider, request):
            return run_chat_candidate_learn(self.path, self.cfg, provider, self.redactor,
                candidate_id=self.candidate_id, log_id='log', message_ids=['source-a','source-b','source-c'],
                start_seq=0, end_seq=2, rendered_view=self.view, view_candidate_id=self.candidate_id,
                view_message_ids_hash=self.message_ids_hash, retry_request_id=request)
        self.assertEqual(retry(Timeout(''), request).stopped, 'provider_error')
        with connect(self.path) as db:
            self.assertEqual(db.execute('SELECT result FROM chat_retry_attempts').fetchone()[0], 'ProviderTimeout')
            self.assertEqual(enqueue(db, preview(self.path, 'failed', '2000-01-01T00:00:00Z'), 'failed'), 1)
            request = db.execute('SELECT max(request_id) FROM chat_retry_requests').fetchone()[0]
        self.assertEqual(retry(FakeProvider(self.response()), request).published, 1)

    def test_retry_source_change_leaves_request_pending_without_provider(self):
        from cos_memory.chat.requeue import enqueue
        from cos_memory.chat.requeue_preview import preview
        self.run_candidate(FakeProvider('{"action":"learn_none","proposals":[],"needs_evidence":[]}'))
        with connect(self.path) as db:
            enqueue(db, preview(self.path, 'no_learn', '2000-01-01T00:00:00Z'), 'no_learn')
            request = db.execute('SELECT request_id FROM chat_retry_requests').fetchone()[0]
            db.execute("UPDATE message_bodies SET body='changed' WHERE body_id=(SELECT body_id FROM messages WHERE source_uid='source-a')")
        provider = FakeProvider(self.response())
        result = run_chat_candidate_learn(self.path, self.cfg, provider, self.redactor,
            candidate_id=self.candidate_id, log_id='log', message_ids=['source-a','source-b','source-c'],
            start_seq=0, end_seq=2, rendered_view=self.view, view_candidate_id=self.candidate_id,
            view_message_ids_hash=self.message_ids_hash, retry_request_id=request)
        self.assertEqual(result.stopped, 'invalid_candidate')
        self.assertEqual(provider.prompts, [])
        with connect(self.path) as db:
            self.assertEqual(db.execute('SELECT state FROM chat_retry_requests').fetchone()[0], 'pending')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM chat_retry_attempts').fetchone()[0], 0)

    def test_source_body_change_after_view_binding_is_rejected(self):
        with connect(self.path) as db:
            body_id = db.execute("SELECT body_id FROM messages WHERE log_id='log' AND source_id='source' AND source_uid='source-a'").fetchone()[0]
            db.execute("UPDATE message_bodies SET body='changed after candidate view' WHERE body_id=?", (body_id,))
        provider = FakeProvider(self.response())
        result = self.run_candidate(provider)
        self.assertEqual(result.stopped, 'invalid_candidate')
        self.assertEqual(provider.prompts, [])

    def test_duplicate_candidate_message_ids_are_rejected(self):
        provider = FakeProvider(self.response())
        with self.assertRaises(ValueError):
            run_chat_candidate_learn(self.path, self.cfg, provider, self.redactor,
                candidate_id=self.candidate_id, log_id='log', message_ids=['source-a','source-a'],
                start_seq=0, end_seq=2, rendered_view=self.view,
                view_candidate_id=self.candidate_id, view_message_ids_hash=self.message_ids_hash)
        self.assertEqual(provider.prompts, [])

    def test_candidate_mismatch_is_rejected_before_provider_or_persistence(self):
        provider = FakeProvider(self.response())
        with self.assertRaises(ValueError):
            run_chat_candidate_learn(self.path, self.cfg, provider, self.redactor,
                candidate_id=self.candidate_id, log_id="log", message_ids=["source-a", "source-c"],
                start_seq=0, end_seq=2, rendered_view="swapped candidate view",
                view_candidate_id="chat-candidate:other", view_message_ids_hash=self.message_ids_hash)
        self.assertEqual(provider.prompts, [])
        result = run_chat_candidate_learn(self.path, self.cfg, provider, self.redactor,
            candidate_id=self.candidate_id, log_id="log", message_ids=["source-a", "source-c"],
            start_seq=0, end_seq=2, rendered_view="view of mismatched IDs",
            view_candidate_id=self.candidate_id, view_message_ids_hash=self.message_ids_hash)
        self.assertEqual(result.stopped, "invalid_candidate")
        with connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_learn_jobs").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM memory_entries").fetchone()[0], 0)

    def test_rendered_view_body_must_match_persisted_hash(self):
        provider = FakeProvider(self.response())
        result = run_chat_candidate_learn(self.path, self.cfg, provider, self.redactor,
            candidate_id=self.candidate_id, log_id="log", message_ids=["source-a", "source-b", "source-c"],
            start_seq=0, end_seq=2, rendered_view="swapped view with the same candidate metadata",
            view_candidate_id=self.candidate_id, view_message_ids_hash=self.message_ids_hash)
        self.assertEqual(result.stopped, "invalid_candidate")
        self.assertEqual(provider.prompts, [])
        with connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_learn_jobs").fetchone()[0], 0)

    def test_rendered_view_limit_is_enforced_before_provider(self):
        with self.assertRaises(ValueError):
            run_chat_candidate_learn(self.path, self.cfg, FakeProvider(self.response()), self.redactor,
                candidate_id=self.candidate_id, log_id="log", message_ids=["a"], start_seq=0, end_seq=0,
                rendered_view="x" * 4001, view_candidate_id=self.candidate_id,
                view_message_ids_hash=self.message_ids_hash)


if __name__ == "__main__":
    unittest.main()
