import tempfile
import unittest
from pathlib import Path
import helpers  # noqa
from ai_companion.store import db, migrate
from ai_companion.store.knowledge import publish_proposal, delete, exclude, rollback
from ai_companion.review.reject import judge_knowledge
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

    def test_legacy_pending_migrates_to_quarantine_and_migration_is_idempotent(self):
        self.conn.execute("UPDATE knowledge_proposals SET state='pending_approval' WHERE proposal_id='pr'")
        self.conn.execute("DROP TABLE knowledge_quarantine")
        self.conn.execute("UPDATE meta SET value='5' WHERE key='schema_version'")
        self.assertEqual(migrate.ensure_schema(self.conn), (9, 'migrated'))
        self.assertEqual(self.conn.execute("SELECT reason FROM knowledge_quarantine WHERE proposal_id='pr'").fetchone()[0], 'legacy_pending_approval')
        self.assertEqual(self.conn.execute("SELECT state FROM knowledge_proposals WHERE proposal_id='pr'").fetchone()[0], 'pending_approval')
        # The legacy state alone is not trusted: even a passing checker cannot bypass quarantine.
        self.assertEqual(publish_proposal(self.conn, 'pr', redactor=REDACTOR,
                                          shared_eligibility=lambda **_: True), 'quarantined')
        self.assertEqual(self.conn.execute("SELECT count(*) FROM memory_entries").fetchone()[0], 0)
        self.assertEqual(migrate.ensure_schema(self.conn), (9, 'current'))
        self.assertEqual(self.conn.execute("SELECT count(*) FROM knowledge_proposals").fetchone()[0], 1)

    def test_schema_7_migration_backfills_auto_origins(self):
        self.conn.execute("INSERT INTO memory_entries VALUES('mm',1,'p','x','published','t')")
        self.conn.execute("INSERT INTO skills(skill_id,name,scope) VALUES('sk','n','p')")
        self.conn.execute("INSERT INTO skill_versions VALUES('sk',1,'c','h','published','t')")
        self.conn.execute("DROP TABLE knowledge_origins")
        self.conn.execute("UPDATE meta SET value='6' WHERE key='schema_version'")
        self.assertEqual(migrate.ensure_schema(self.conn), (9, 'migrated'))
        rows = {r[0]: r[1] for r in self.conn.execute("SELECT knowledge_id,origin FROM knowledge_origins")}
        self.assertEqual(rows, {'mm': 'auto', 'sk': 'auto'})
        self.assertEqual(migrate.ensure_schema(self.conn), (9, 'current'))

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
        self.assertEqual(publish_proposal(self.conn, 'pr', redactor=REDACTOR), 'quarantined')
        self.assertEqual(self.conn.execute("SELECT reason FROM knowledge_quarantine WHERE proposal_id='pr'").fetchone()[0], 'global_eligibility_unverified')
        self.conn.execute("DELETE FROM knowledge_quarantine WHERE proposal_id='pr'")
        self.conn.execute("UPDATE knowledge_proposals SET state='draft' WHERE proposal_id='pr'")
        self.assertEqual(publish_proposal(self.conn, 'pr', redactor=REDACTOR, shared_eligibility=lambda **_: True), 'approved')

    def test_protected_patch_is_quarantined_not_approval_requested(self):
        self.conn.execute("INSERT INTO skills(skill_id,name,scope,protected) VALUES('locked','Locked','global',1)")
        self.conn.execute("UPDATE knowledge_proposals SET type='skill_patch',target_id='locked',base_version=1,scope='global' WHERE proposal_id='pr'")
        calls = []
        self.assertEqual(publish_proposal(self.conn, 'pr', redactor=REDACTOR,
                                          shared_eligibility=lambda **_: calls.append(True) or True), 'quarantined')
        self.assertEqual(calls, [])
        self.assertEqual(self.conn.execute("SELECT reason FROM knowledge_quarantine WHERE proposal_id='pr'").fetchone()[0], 'protected_skill_patch')
        self.assertEqual(self.conn.execute("SELECT count(*) FROM skill_versions").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM approvals").fetchone()[0], 0)

    def test_global_checker_failure_is_held(self):
        self.conn.execute("UPDATE knowledge_proposals SET scope='global' WHERE proposal_id='pr'")
        for checker in (lambda **_: False, lambda **_: (_ for _ in ()).throw(RuntimeError())):
            self.conn.execute("DELETE FROM knowledge_quarantine WHERE proposal_id='pr'")
            self.conn.execute("UPDATE knowledge_proposals SET state='draft' WHERE proposal_id='pr'")
            self.assertEqual(publish_proposal(self.conn, 'pr', redactor=REDACTOR, shared_eligibility=checker), 'quarantined')
            self.assertEqual(self.conn.execute('SELECT count(*) FROM memory_entries').fetchone()[0], 0)
        self.assertEqual(publish_proposal(self.conn, 'pr', redactor=REDACTOR, shared_eligibility=lambda **_: True), 'quarantined')

    def test_documented_direct_sql_exclusion_retains_state_and_blocks_revival(self):
        c = self.conn
        c.execute("INSERT INTO memory_entries VALUES('m',1,'p','retained fact','published','now')")
        c.execute("INSERT INTO provenance VALUES('m',1,'d','candidate')")
        c.execute("INSERT INTO projections VALUES('p|all','p','all',0,'old-hash','built','now')")
        c.commit()

        # Execute the documented direct-SQL procedure against this temporary DB.
        c.execute("BEGIN IMMEDIATE")
        rows = c.execute("""SELECT 'memory' AS kind, memory_id AS id, scope FROM memory_entries WHERE memory_id=?
                           UNION ALL SELECT 'skill', skill_id, scope FROM skills WHERE skill_id=?""", ('m', 'm')).fetchall()
        self.assertEqual([tuple(row) for row in rows], [('memory', 'm', 'p')])
        self.assertEqual(c.execute("SELECT 1 FROM knowledge_exclusions WHERE knowledge_id=?", ('m',)).fetchone(), None)
        c.execute("INSERT INTO knowledge_exclusions VALUES(?,?,?,?)", ('m', 'human', 'incorrect', 'later'))
        c.execute("UPDATE memory_entries SET status='revoked' WHERE memory_id=? AND status='published'", ('m',))
        c.execute("UPDATE skill_versions SET status='revoked' WHERE skill_id=? AND status='published'", ('m',))
        c.execute("""INSERT INTO approvals(action, knowledge_id, from_version, to_version, actor, note, decided_at)
                     SELECT 'reject', ?, (SELECT MAX(version) FROM (
                       SELECT version FROM memory_entries WHERE memory_id=?
                       UNION ALL SELECT version FROM skill_versions WHERE skill_id=?
                     )), NULL, ?, ?, ?""", ('m', 'm', 'm', 'human', 'incorrect', 'later'))
        self.assertEqual(c.execute("SELECT changes()").fetchone()[0], 1)
        c.execute("""UPDATE projections SET knowledge_revision=(SELECT MAX(approval_id) FROM approvals),
                     state='planned', applied_at=NULL WHERE target_id=(COALESCE(
                     (SELECT scope FROM memory_entries WHERE memory_id=? LIMIT 1),
                     (SELECT scope FROM skills WHERE skill_id=?)) || '|all')""", ('m', 'm'))
        self.assertEqual(c.execute("SELECT changes()").fetchone()[0], 1)
        c.commit()

        self.assertEqual(tuple(c.execute("SELECT statement,status FROM memory_entries WHERE memory_id='m'").fetchone()), ('retained fact', 'revoked'))
        self.assertEqual(c.execute("SELECT count(*) FROM provenance WHERE knowledge_id='m'").fetchone()[0], 1)
        self.assertEqual(c.execute("SELECT knowledge_revision FROM projections WHERE target_id='p|all'").fetchone()[0], c.execute("SELECT MAX(approval_id) FROM approvals").fetchone()[0])
        c.execute("INSERT INTO knowledge_proposals VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                  ('pr-m', 1, 'memory', 'm', 1, 'p', 'summary', 'replacement',
                   '{"digest_id":"d","evidence_refs":["d"]}', '[]', 'draft', 'now'))
        self.assertEqual(publish_proposal(c, 'pr-m', redactor=REDACTOR), 'rejected')
        with self.assertRaisesRegex(ValueError, 'excluded from republishing'):
            rollback(c, 'm', 1, actor='human', reason='restore')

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

    def test_explicit_ai_judgement_is_validated_and_excludes_atomically(self):
        publish_proposal(self.conn, 'pr', redactor=REDACTOR)
        class Fake:
            calls = 0
            def judge(inner, **kwargs):
                inner.calls += 1
                return {"target_id": kwargs["target_id"], "version": kwargs["version"], "decision": "exclude", "reason": "obsolete"}
        fake = Fake()
        self.assertEqual(judge_knowledge(self.conn, 'pr', fake), 'not_started')
        self.assertEqual(fake.calls, 0)
        self.assertEqual(judge_knowledge(self.conn, 'pr', fake, started=True), 'excluded')
        self.assertEqual(fake.calls, 1)
        self.assertEqual(tuple(self.conn.execute("SELECT actor,reason FROM knowledge_exclusions WHERE knowledge_id='pr'").fetchone()), ('human-ai', 'obsolete'))
        self.assertEqual(self.conn.execute("SELECT status FROM memory_entries WHERE memory_id='pr'").fetchone()[0], 'revoked')
        self.assertEqual(self.conn.execute("SELECT action FROM approvals ORDER BY approval_id DESC LIMIT 1").fetchone()[0], 'reject')

    def test_ai_judgement_bad_stale_and_failed_results_do_not_change_state(self):
        publish_proposal(self.conn, 'pr', redactor=REDACTOR)
        before = self.conn.execute("SELECT count(*) FROM approvals").fetchone()[0]
        class Fake:
            def __init__(self, result=None, fail=False): self.result, self.fail = result, fail
            def judge(self, **kwargs):
                if self.fail: raise RuntimeError('failed')
                return self.result
        invalid = Fake({"target_id":"other", "version":1, "decision":"exclude", "reason":"bad"})
        failed = Fake(fail=True)
        self.assertEqual(judge_knowledge(self.conn, 'pr', invalid, started=True), 'failed')
        self.assertEqual(judge_knowledge(self.conn, 'pr', failed, started=True), 'failed')
        self.assertEqual(judge_knowledge(self.conn, 'missing', invalid, started=True), 'stale')
        self.assertEqual(self.conn.execute("SELECT count(*) FROM approvals").fetchone()[0], before)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM knowledge_exclusions").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT status FROM memory_entries WHERE memory_id='pr'").fetchone()[0], 'published')

    def test_secret_candidate_is_not_published(self):
        self.conn.execute("UPDATE knowledge_proposals SET candidate_text='token=secretvalue123' WHERE proposal_id='pr'")
        self.assertEqual(publish_proposal(self.conn,'pr',redactor=REDACTOR), 'rejected')
        self.assertEqual(self.conn.execute('SELECT count(*) FROM memory_entries').fetchone()[0],0)

if __name__ == '__main__': unittest.main()
