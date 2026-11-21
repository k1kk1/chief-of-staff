import tempfile
import unittest
from pathlib import Path
import helpers  # noqa
from ai_companion.store import db, migrate
from ai_companion.store.knowledge import publish_proposal, delete, rollback

class KnowledgeTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.conn=db.connect(Path(self.tmp.name)/'db'); self.addCleanup(self.conn.close); migrate.ensure_schema(self.conn)
        c=self.conn
        c.execute("INSERT INTO projects VALUES('p','[]','project','now')")
        c.execute("INSERT INTO sessions(session_id,agent_kind,native_session_id,project_id,first_seen_at,last_seen_at) VALUES('s','codex','n','p','now','now')")
        c.execute("INSERT INTO digests VALUES('d','s','p','e1','e2',1,'[]','{}','v','now')")
        c.execute("INSERT INTO review_jobs(idempotency_key,digest_id,tier,priority,state,created_at,updated_at) VALUES('j','d','review',1,'completed','now','now')")
        c.execute("INSERT INTO knowledge_proposals VALUES('pr',1,'memory',NULL,NULL,'p','summary','fact','{\"digest_id\":\"d\"}','[]','draft','now')")

    def test_publish_and_restore_as_new_version(self):
        self.assertEqual(publish_proposal(self.conn,'pr'), 'approved')
        self.assertEqual(self.conn.execute("SELECT statement FROM memory_entries WHERE status='published'").fetchone()[0], 'fact')
        delete(self.conn,'pr',actor='user',reason='wrong')
        self.assertEqual(self.conn.execute('SELECT count(*) FROM knowledge_tombstones').fetchone()[0],1)

    def test_publish_failure_is_atomic(self):
        self.conn.execute("UPDATE knowledge_proposals SET evidence_json='{}' WHERE proposal_id='pr'")
        self.assertEqual(publish_proposal(self.conn,'pr'), 'rejected')
        self.assertEqual(self.conn.execute('SELECT count(*) FROM memory_entries').fetchone()[0],0)

if __name__ == '__main__': unittest.main()
