"""Synthetic regression checks for conservative global eligibility and project isolation."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import helpers  # noqa: F401
from ai_companion.distribute import generate
from ai_companion.normalize.redact import Redactor
from ai_companion.store import db, migrate
from ai_companion.store.knowledge import publish_proposal


class GlobalQuarantineRegressionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.conn = db.connect(Path(self.tmp.name) / "synthetic.sqlite3")
        self.addCleanup(self.conn.close)
        migrate.ensure_schema(self.conn)
        c = self.conn
        c.execute("INSERT INTO projects VALUES('project-a','[]','project','now')")
        c.execute("INSERT INTO projects VALUES('project-b','[]','project','now')")
        c.execute("INSERT INTO sessions(session_id,agent_kind,native_session_id,project_id,first_seen_at,last_seen_at) VALUES('session-a','codex','native-a','project-a','now','now')")
        c.execute("INSERT INTO sessions(session_id,agent_kind,native_session_id,project_id,first_seen_at,last_seen_at) VALUES('session-b','codex','native-b','project-b','now','now')")
        c.execute("INSERT INTO digests VALUES('digest-a','session-a','project-a','event-a1','event-a2',1,'[]','{}','v1','now')")
        c.execute("INSERT INTO digests VALUES('digest-b','session-b','project-b','event-b1','event-b2',1,'[]','{}','v1','now')")
        c.execute("INSERT INTO review_jobs(idempotency_key,digest_id,tier,priority,state,created_at,updated_at) VALUES('job-a','digest-a','review',1,'completed','now','now')")
        self._proposal()
        self.redactor = Redactor(b"synthetic-regression-key-32-bytes!")

    def _proposal(self, *, scope="global", evidence=None, text="A synthetic generic-looking fact"):
        encoded_evidence = json.dumps(evidence or {"digest_id": "digest-a", "evidence_refs": ["digest-a"]})
        if self.conn.execute("SELECT 1 FROM knowledge_proposals WHERE proposal_id='proposal-a'").fetchone():
            self.conn.execute("UPDATE knowledge_proposals SET scope=?,candidate_text=?,evidence_json=? WHERE proposal_id='proposal-a'",
                              (scope, text, encoded_evidence))
        else:
            self.conn.execute(
                "INSERT INTO knowledge_proposals VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                ("proposal-a", 1, "memory", None, None, scope, "synthetic", text,
                 encoded_evidence, "[]", "draft", "now"),
            )

    def test_global_candidate_without_checker_is_quarantined_even_with_clean_text(self):
        self.assertEqual(publish_proposal(self.conn, "proposal-a", redactor=self.redactor), "quarantined")
        self.assertEqual(
            self.conn.execute("SELECT reason FROM knowledge_quarantine WHERE proposal_id='proposal-a'").fetchone()[0],
            "global_eligibility_unverified",
        )
        self.assertEqual(self.conn.execute("SELECT count(*) FROM memory_entries").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM approvals").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM provenance").fetchone()[0], 0)

    def test_global_false_or_failing_checker_is_quarantined_and_not_retried_into_publication(self):
        for checker in (lambda **_: False, lambda **_: (_ for _ in ()).throw(RuntimeError("synthetic"))):
            self.assertEqual(publish_proposal(self.conn, "proposal-a", redactor=self.redactor,
                                              shared_eligibility=checker), "quarantined")
            self.assertEqual(self.conn.execute("SELECT count(*) FROM memory_entries").fetchone()[0], 0)
        self.assertEqual(publish_proposal(self.conn, "proposal-a", redactor=self.redactor,
                                          shared_eligibility=lambda **_: True), "quarantined")

    def test_two_project_refs_are_not_misrepresented_as_supported_evidence(self):
        # A second synthetic project's digest exists, but current publication API
        # accepts only exactly the input digest; it does not validate independence.
        self._proposal(evidence={"digest_id": "digest-a", "evidence_refs": ["digest-a", "digest-b"]})
        self.assertEqual(publish_proposal(self.conn, "proposal-a", redactor=self.redactor), "rejected")
        self.assertEqual(self.conn.execute("SELECT count(*) FROM memory_entries").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM provenance").fetchone()[0], 0)

    def test_redacted_secret_candidate_is_rejected_and_never_distributed(self):
        self._proposal(text="token=syntheticSecretValue123")
        self.assertEqual(publish_proposal(self.conn, "proposal-a", redactor=self.redactor), "rejected")
        self.assertEqual(self.conn.execute("SELECT count(*) FROM memory_entries").fetchone()[0], 0)
        for project_id in ("project-a", "project-b"):
            files = generate(self.conn, project_id)
            self.assertNotIn(b"syntheticSecretValue123", files["CONTEXT.md"])
            self.assertNotIn(b"A synthetic generic-looking fact", files["CONTEXT.md"])

    def test_project_distribution_does_not_cross_project_or_include_global(self):
        c = self.conn
        c.execute("INSERT INTO memory_entries VALUES('a-only',1,'project-a','A-only synthetic note','published','now')")
        c.execute("INSERT INTO memory_entries VALUES('b-only',1,'project-b','B-only synthetic note','published','now')")
        c.execute("INSERT INTO memory_entries VALUES('global-only',1,'global','Global synthetic note','published','now')")
        a = generate(c, "project-a")["CONTEXT.md"]
        b = generate(c, "project-b")["CONTEXT.md"]
        self.assertIn(b"A-only synthetic note", a)
        self.assertNotIn(b"B-only synthetic note", a)
        self.assertNotIn(b"Global synthetic note", a)
        self.assertIn(b"B-only synthetic note", b)
        self.assertNotIn(b"A-only synthetic note", b)
        self.assertNotIn(b"Global synthetic note", b)


if __name__ == "__main__":
    unittest.main()
