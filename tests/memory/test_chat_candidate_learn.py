import json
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
