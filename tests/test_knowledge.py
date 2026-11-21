import tempfile
import unittest
from pathlib import Path
import helpers  # noqa
from ai_companion.store import db, migrate
from ai_companion.store.knowledge import publish_proposal, delete, exclude, rollback
from ai_companion.normalize.redact import Redactor
REDACTOR = Redactor(b"test-key-for-knowledge-redaction")

class KnowledgeTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.conn=db.connect(Path(self.tmp.name)/'db'); self.addCleanup(self.conn.close); migrate.ensure_schema(self.conn)
        c=self.conn
        c.execute("INSERT INTO projects VALUES('p','[]','project','now')")
        c.execute("INSERT INTO sessions(session_id,agent_kind,native_session_id,project_id,first_seen_at,last_seen_at) VALUES('s','codex','n','p','now','now')")
        c.execute("INSERT INTO digests VALUES('d','s','p','e1','e2',1,'[]','{}','v','now')")
        c.execute("INSERT INTO review_jobs(idempotency_key,digest_id,tier,priority,state,created_at,updated_at) VALUES('j','d','review',1,'completed','now','now')")
        c.execute("INSERT INTO knowledge_proposals VALUES('pr',1,'memory',NULL,NULL,'p','summary','fact','{\"digest_id\":\"d\",\"evidence_refs\":[\"d\"]}','[]','draft','now')")

    def test_publish_and_restore_as_new_version(self):
        self.assertEqual(publish_proposal(self.conn,'pr',redactor=REDACTOR), 'approved')
        self.assertEqual(self.conn.execute("SELECT statement FROM memory_entries WHERE status='published'").fetchone()[0], 'fact')
        self.assertEqual(self.conn.execute("SELECT knowledge_revision FROM projections WHERE target_id='p|all'").fetchone()[0], self.conn.execute("SELECT MAX(approval_id) FROM approvals").fetchone()[0])
        self.assertEqual(self.conn.execute("SELECT digest_id FROM provenance WHERE knowledge_id='pr' AND version=1").fetchone()[0], 'd')
        delete(self.conn,'pr',actor='user',reason='wrong')
        self.assertEqual(self.conn.execute('SELECT count(*) FROM knowledge_tombstones').fetchone()[0],1)
        self.assertEqual(self.conn.execute("SELECT state FROM projections WHERE target_id='p|all'").fetchone()[0], 'planned')
        self.assertEqual(self.conn.execute("SELECT knowledge_revision FROM projections WHERE target_id='p|all'").fetchone()[0], self.conn.execute("SELECT MAX(approval_id) FROM approvals").fetchone()[0])

    def test_rollback_creates_version_provenance_and_projection(self):
        self.conn.execute("INSERT INTO memory_entries VALUES('m',1,'p','old','superseded','now')")
        self.conn.execute("INSERT INTO memory_entries VALUES('m',2,'p','current','published','now')")
        self.conn.execute("INSERT INTO provenance VALUES('m',1,'d','candidate')")
        rollback(self.conn,'m',1,actor='user',reason='restore')
        self.assertEqual(self.conn.execute("SELECT statement FROM memory_entries WHERE memory_id='m' AND status='published'").fetchone()[0], 'old')
        self.assertEqual(self.conn.execute("SELECT evidence_kind FROM provenance WHERE knowledge_id='m' AND version=3").fetchone()[0], 'rollback:candidate')
        self.assertEqual(self.conn.execute("SELECT state FROM projections WHERE target_id='p|all'").fetchone()[0], 'planned')
        self.assertEqual(self.conn.execute("SELECT knowledge_revision FROM projections WHERE target_id='p|all'").fetchone()[0], self.conn.execute("SELECT MAX(approval_id) FROM approvals").fetchone()[0])

    def test_publish_failure_is_atomic(self):
        self.conn.execute("UPDATE knowledge_proposals SET evidence_json='{}' WHERE proposal_id='pr'")
        self.assertEqual(publish_proposal(self.conn,'pr',redactor=REDACTOR), 'rejected')
        self.assertEqual(self.conn.execute('SELECT count(*) FROM memory_entries').fetchone()[0],0)

    def test_proposal_rejects_non_input_digest_evidence_reference(self):
        self.conn.execute("UPDATE knowledge_proposals SET evidence_json=? WHERE proposal_id='pr'", ('{\"digest_id\":\"d\",\"evidence_refs\":[\"digest:other\"]}',))
        self.assertEqual(publish_proposal(self.conn,'pr',redactor=REDACTOR), 'rejected')
        self.assertEqual(self.conn.execute('SELECT count(*) FROM provenance').fetchone()[0], 0)

    def test_global_scope_cannot_bypass_project_evidence(self):
        self.conn.execute("UPDATE knowledge_proposals SET scope='global' WHERE proposal_id='pr'")
        self.conn.execute("UPDATE digests SET project_id=NULL WHERE digest_id='d'")
        self.assertEqual(publish_proposal(self.conn,'pr',redactor=REDACTOR), 'rejected')

    def test_global_requires_explicit_checker(self):
        self.conn.execute("UPDATE knowledge_proposals SET scope='global' WHERE proposal_id='pr'")
        self.assertEqual(publish_proposal(self.conn, 'pr', redactor=REDACTOR), 'pending_approval')
        self.conn.execute("UPDATE knowledge_proposals SET state='draft' WHERE proposal_id='pr'")
        self.assertEqual(publish_proposal(self.conn, 'pr', redactor=REDACTOR, shared_eligibility=lambda **_: True), 'approved')

    def test_global_checker_failure_is_held(self):
        self.conn.execute("UPDATE knowledge_proposals SET scope='global' WHERE proposal_id='pr'")
        for checker in (lambda **_: False, lambda **_: (_ for _ in ()).throw(RuntimeError())):
            self.conn.execute("UPDATE knowledge_proposals SET state='draft' WHERE proposal_id='pr'")
            self.assertEqual(publish_proposal(self.conn, 'pr', redactor=REDACTOR, shared_eligibility=checker), 'pending_approval')
            self.assertEqual(self.conn.execute('SELECT count(*) FROM memory_entries').fetchone()[0], 0)

    def test_exclusion_retains_history_and_blocks_republication(self):
        self.assertEqual(publish_proposal(self.conn, 'pr', redactor=REDACTOR), 'approved')
        exclude(self.conn, 'pr', actor='human', reason='not useful')
        self.assertEqual(self.conn.execute("SELECT statement FROM memory_entries WHERE memory_id='pr'").fetchone()[0], 'fact')
        self.conn.execute("INSERT INTO knowledge_proposals VALUES('pr2',1,'memory','pr',1,'p','summary','replacement','{\"digest_id\":\"d\",\"evidence_refs\":[\"d\"]}','[]','draft','now')")
        self.assertEqual(publish_proposal(self.conn, 'pr2', redactor=REDACTOR), 'rejected')
        self.assertEqual(self.conn.execute("SELECT action FROM approvals ORDER BY approval_id DESC LIMIT 1").fetchone()[0], 'reject')
        self.assertEqual(self.conn.execute("SELECT knowledge_revision FROM projections WHERE target_id='p|all'").fetchone()[0], self.conn.execute("SELECT MAX(approval_id) FROM approvals").fetchone()[0])

    def test_rollback_cannot_restore_excluded_knowledge(self):
        self.assertEqual(publish_proposal(self.conn, 'pr', redactor=REDACTOR), 'approved')
        exclude(self.conn, 'pr', actor='human', reason='do not republish')
        before_versions = self.conn.execute("SELECT version, status, statement FROM memory_entries WHERE memory_id='pr' ORDER BY version").fetchall()
        before_approvals = self.conn.execute("SELECT count(*) FROM approvals").fetchone()[0]
        before_projection = self.conn.execute("SELECT knowledge_revision, state FROM projections WHERE target_id='p|all'").fetchone()
        with self.assertRaisesRegex(ValueError, 'excluded from republishing'):
            rollback(self.conn, 'pr', 1, actor='human', reason='restore old version')
        self.assertEqual(self.conn.execute("SELECT version, status, statement FROM memory_entries WHERE memory_id='pr' ORDER BY version").fetchall(), before_versions)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM approvals").fetchone()[0], before_approvals)
        self.assertEqual(self.conn.execute("SELECT knowledge_revision, state FROM projections WHERE target_id='p|all'").fetchone(), before_projection)

    def test_rollback_cannot_restore_tombstoned_knowledge(self):
        self.assertEqual(publish_proposal(self.conn, 'pr', redactor=REDACTOR), 'approved')
        delete(self.conn, 'pr', actor='human', reason='permanently retired')
        self.assertEqual(self.conn.execute("SELECT count(*) FROM knowledge_tombstones WHERE knowledge_id='pr'").fetchone()[0], 1)
        before_versions = self.conn.execute("SELECT version, status, statement FROM memory_entries WHERE memory_id='pr' ORDER BY version").fetchall()
        before_approvals = self.conn.execute("SELECT approval_id, action, knowledge_id, from_version, to_version, actor, note, decided_at FROM approvals ORDER BY approval_id").fetchall()
        before_projection = self.conn.execute("SELECT knowledge_revision, state, content_hash, applied_at FROM projections WHERE target_id='p|all'").fetchone()
        with self.assertRaisesRegex(ValueError, 'excluded from republishing'):
            rollback(self.conn, 'pr', 1, actor='human', reason='restore deleted version')
        self.assertEqual(self.conn.execute("SELECT version, status, statement FROM memory_entries WHERE memory_id='pr' ORDER BY version").fetchall(), before_versions)
        self.assertEqual(self.conn.execute("SELECT approval_id, action, knowledge_id, from_version, to_version, actor, note, decided_at FROM approvals ORDER BY approval_id").fetchall(), before_approvals)
        self.assertEqual(self.conn.execute("SELECT knowledge_revision, state, content_hash, applied_at FROM projections WHERE target_id='p|all'").fetchone(), before_projection)

    def test_secret_candidate_is_not_published(self):
        self.conn.execute("UPDATE knowledge_proposals SET candidate_text='token=secretvalue123' WHERE proposal_id='pr'")
        self.assertEqual(publish_proposal(self.conn,'pr',redactor=REDACTOR), 'rejected')
        self.assertEqual(self.conn.execute('SELECT count(*) FROM memory_entries').fetchone()[0],0)

if __name__ == '__main__': unittest.main()
