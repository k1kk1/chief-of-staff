"""Verify a test-only synthetic gate without connecting it to runtime publication."""
from __future__ import annotations

import unittest
from dataclasses import replace

from tests.global_gate_fixture import (
    SyntheticCandidate,
    eligible_under_synthetic_premise,
    evidence_for,
)


class SyntheticGateTest(unittest.TestCase):
    def candidate(self):
        return SyntheticCandidate(
            schema_version=1,
            check_id="check.alpha",
            result="pass",
            evidence=(evidence_for("fixture-a"), evidence_for("fixture-b")),
        )

    def test_closed_synthetic_records_allow_deterministic_positive(self):
        self.assertTrue(eligible_under_synthetic_premise(self.candidate()))

    def test_single_or_repeated_project_is_not_independent_evidence(self):
        candidate = self.candidate()
        self.assertFalse(eligible_under_synthetic_premise(replace(candidate, evidence=candidate.evidence[:1])))
        repeated = replace(candidate, evidence=(candidate.evidence[0], replace(candidate.evidence[1], project_id="synthetic-project-a")))
        self.assertFalse(eligible_under_synthetic_premise(repeated))

    def test_forged_locator_record_or_conflicting_claim_fails_closed(self):
        candidate = self.candidate()
        forged = replace(candidate.evidence[1], fixture_id="unknown-fixture")
        self.assertFalse(eligible_under_synthetic_premise(replace(candidate, evidence=(candidate.evidence[0], forged))))
        self.assertFalse(eligible_under_synthetic_premise(replace(candidate, result="fail")))

    def test_free_text_unknown_values_and_schema_mismatch_fail_closed(self):
        candidate = self.candidate()
        self.assertFalse(eligible_under_synthetic_premise(replace(candidate, text="private-derived state")))
        self.assertFalse(eligible_under_synthetic_premise(replace(candidate, result="user-specific")))
        self.assertFalse(eligible_under_synthetic_premise(replace(candidate, schema_version=2)))

    def test_runtime_publication_checker_remains_absent_and_quarantines(self):
        # The synthetic test oracle is not passed to publish_proposal; this is a
        # regression guard that a positive fixture is not mistaken for production.
        import json
        import tempfile
        from pathlib import Path

        import helpers  # noqa: F401
        from ai_companion.normalize.redact import Redactor
        from ai_companion.store import db, migrate
        from ai_companion.store.knowledge import publish_proposal

        with tempfile.TemporaryDirectory() as tmp:
            conn = db.connect(Path(tmp) / "synthetic.sqlite3")
            try:
                migrate.ensure_schema(conn)
                conn.execute("INSERT INTO projects VALUES('p','[]','project','now')")
                conn.execute("INSERT INTO sessions(session_id,agent_kind,native_session_id,project_id,first_seen_at,last_seen_at) VALUES('s','codex','n','p','now','now')")
                conn.execute("INSERT INTO digests VALUES('d','s','p','e1','e2',1,'[]','{}','v1','now')")
                conn.execute("INSERT INTO review_jobs(idempotency_key,digest_id,tier,priority,state,created_at,updated_at) VALUES('j','d','review',1,'completed','now','now')")
                conn.execute("INSERT INTO knowledge_proposals VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (
                    "pr", 1, "memory", None, None, "global", "synthetic", "safe-looking",
                    json.dumps({"digest_id": "d", "evidence_refs": ["d"]}), "[]", "draft", "now",
                ))
                redactor = Redactor(b"synthetic-regression-key-32-bytes!")
                self.assertEqual(publish_proposal(conn, "pr", redactor=redactor), "quarantined")
                self.assertEqual(conn.execute("SELECT count(*) FROM memory_entries").fetchone()[0], 0)
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()
