"""Review job の claim/lease/retry、fencing と skill_patch 安全境界。"""

from datetime import datetime
import json
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import helpers
from ai_companion import orchestrator
from ai_companion.orchestrator import process_next_review
from ai_companion.review.provider import FakeProvider
from ai_companion.review.skill_patch import (
    SkillPatchBaseUnavailable,
    SkillPatchInputTooLarge,
    make_skill_patch_candidate,
    make_skill_patch_context,
)
from ai_companion.store import db
from ai_companion.store.migrate import ensure_schema
from ai_companion.normalize.redact import Redactor

from ai_companion.store.review_jobs import (
    StaleSkillPatch,
    CandidateSensitiveData,
    InvalidEvidenceRefs,
    claim_review_job,
    fail_review_job,
    finish_review_job,
    prepare_skill_patch_context,
    read_current_skill,
    renew_review_lease,
    save_skill_patch_candidate,
)

NOW = "2026-01-01T00:00:00.000Z"


class ReviewJobTest(unittest.TestCase):
    def setUp(self):
        self.nice_state = mock.patch.object(orchestrator, "_nice_applied", False)
        self.nice_state.start()
        self.addCleanup(self.nice_state.stop)
        self.nice_call = mock.patch.object(orchestrator.os, "nice", return_value=0)
        self.nice_call.start()
        self.addCleanup(self.nice_call.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "review.sqlite3"
        self.conn = db.connect(self.path)
        ensure_schema(self.conn)
        self.addCleanup(self.conn.close)
        with db.write_transaction(self.conn):
            self.conn.execute("INSERT INTO projects VALUES ('p', '[\"/p\"]', 'project', ?)", (NOW,))
            self.conn.execute(
                "INSERT INTO sessions(session_id,agent_kind,native_session_id,project_id,first_seen_at,last_seen_at) "
                "VALUES ('s','codex','native','p',?,?)", (NOW, NOW))
            self.conn.execute(
                "INSERT INTO digests(digest_id,session_id,project_id,first_event_id,last_event_id,triage_score,"
                "triage_reasons,safe_digest,policy_version,created_at) VALUES ('d','s','p','e1','e2',1,'[]','{}','1',?)",
                (NOW,))

    def add_job(self, *, state="queued", next_attempt_at=None, lease_until=None, attempt=0):
        with db.write_transaction(self.conn):
            cursor = self.conn.execute(
                """INSERT INTO review_jobs(idempotency_key,digest_id,tier,priority,state,attempt,lease_until,
                       next_attempt_at,created_at,updated_at)
                   VALUES (?, 'd','review',10,?,?,?, ?,?,?)""",
                (f"job-key-{time.time_ns()}", state, attempt, lease_until, next_attempt_at, NOW, NOW),
            )
            return int(cursor.lastrowid)

    def test_claims_one_job_and_prevents_duplicate_claim(self):
        self.add_job()
        claimed = claim_review_job(self.conn, now=NOW, token_factory=lambda: "token-a")
        self.assertEqual(claimed.lease_token, "token-a")
        self.assertEqual(claimed.lease_until, "2026-01-01T00:10:00.000Z")
        self.assertIsNone(claim_review_job(self.conn, now=NOW))

    def test_two_connections_racing_for_one_job_claim_only_once(self):
        self.add_job()
        barrier = threading.Barrier(2)
        results = []

        def claim(token):
            other = db.connect(self.path, create=False)
            try:
                barrier.wait()
                results.append(claim_review_job(other, now=NOW, token_factory=lambda: token))
            finally:
                other.close()

        threads = [threading.Thread(target=claim, args=(token,)) for token in ("one", "two")]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sum(result is not None for result in results), 1)

    def test_only_due_retry_and_expired_lease_can_be_reclaimed(self):
        future_id = self.add_job(state="retry_wait", next_attempt_at="2026-01-01T00:03:00.000Z")
        retry_id = self.add_job(state="retry_wait", next_attempt_at="2026-01-01T00:00:00.000Z")
        self.assertEqual(claim_review_job(self.conn, now=NOW).job_id, retry_id)
        self.assertIsNone(claim_review_job(self.conn, now="2026-01-01T00:02:59.000Z"))
        with db.write_transaction(self.conn):
            self.conn.execute("UPDATE review_jobs SET state='completed', lease_token=NULL, lease_until=NULL WHERE job_id=?", (retry_id,))
        self.assertEqual(claim_review_job(self.conn, now="2026-01-01T00:03:00.000Z").job_id, future_id)

    def test_expired_lease_gets_new_token_and_old_worker_is_fenced(self):
        job_id = self.add_job()
        old = claim_review_job(self.conn, now=NOW, token_factory=lambda: "old")
        new = claim_review_job(self.conn, now="2026-01-01T00:10:00.000Z", token_factory=lambda: "new")
        self.assertEqual(new.job_id, job_id)
        self.assertNotEqual(old.lease_token, new.lease_token)
        writes = []
        self.assertFalse(finish_review_job(self.conn, old, lambda _conn: writes.append(1), now="2026-01-01T00:10:01.000Z"))
        self.assertEqual(writes, [])

    def test_retry_backoff_and_fifth_failure_quarantine(self):
        self.add_job()
        first = claim_review_job(self.conn, now=NOW)
        self.assertEqual(fail_review_job(self.conn, first, error_code="ProviderError", now=NOW), "retry_wait")
        row = self.conn.execute("SELECT attempt,next_attempt_at FROM review_jobs WHERE job_id=?", (first.job_id,)).fetchone()
        self.assertEqual(row["attempt"], 1)
        self.assertEqual(row["next_attempt_at"], "2026-01-01T00:02:00.000Z")
        self.assertIsNone(claim_review_job(self.conn, now="2026-01-01T00:01:59.999Z"))
        now = "2026-01-01T00:02:00.000Z"
        for expected_attempt in range(2, 6):
            job = claim_review_job(self.conn, now=now)
            state = fail_review_job(self.conn, job, error_code="ProviderError", now=now)
            self.assertEqual(state, "quarantined" if expected_attempt == 5 else "retry_wait")
            row = self.conn.execute("SELECT attempt,next_attempt_at FROM review_jobs WHERE job_id=?", (job.job_id,)).fetchone()
            self.assertEqual(row["attempt"], expected_attempt)
            if state == "retry_wait":
                now = row["next_attempt_at"]

    def test_provider_failure_keeps_retrying_with_capped_backoff(self):     # AIDD-055
        self.add_job()
        now, waits = NOW, []
        for _ in range(9):
            job = claim_review_job(self.conn, now=now)
            self.assertEqual(fail_review_job(self.conn, job, error_code="PiExit", now=now, quarantine=False), "retry_wait")
            after = self.conn.execute("SELECT next_attempt_at FROM review_jobs").fetchone()[0]
            parse = lambda v: datetime.fromisoformat(v.replace("Z", "+00:00"))
            waits.append(int((parse(after) - parse(now)).total_seconds()))
            now = after
        self.assertEqual(waits, [120, 240, 480, 960, 86400, 2 * 86400, 4 * 86400, 7 * 86400, 7 * 86400])

    def test_lease_renewal_requires_current_unexpired_token(self):
        self.add_job()
        job = claim_review_job(self.conn, now=NOW)
        self.assertTrue(renew_review_lease(self.conn, job, now="2026-01-01T00:01:00.000Z"))
        self.assertFalse(renew_review_lease(self.conn, job, now="2026-01-01T00:20:00.000Z"))

    def test_orchestrator_calls_provider_without_holding_database_write_lock(self):
        self.add_job()
        called = threading.Event()

        class WriterProvider:
            def complete(inner_self, prompt):
                other = db.connect(self.path, create=False)
                try:
                    with db.write_transaction(other):
                        other.execute("INSERT INTO meta(key,value) VALUES ('provider_write','ok')")
                finally:
                    other.close()
                called.set()
                return prompt

        def persist(conn, job, value):
            self.assertTrue(conn.in_transaction)
            conn.execute("UPDATE review_jobs SET result=? WHERE job_id=?", (value, job.job_id))

        result = process_next_review(self.path, WriterProvider(), lambda _job: "payload", lambda text: text,
                                     persist, nice=5, heartbeat_seconds=0.1)
        self.assertEqual(result.state, "completed")
        self.assertTrue(called.is_set())
        self.assertEqual(self.conn.execute("SELECT value FROM meta WHERE key='provider_write'").fetchone()[0], "ok")

    def test_provider_none_does_not_claim_job(self):
        job_id = self.add_job()
        result = process_next_review(self.path, None, lambda _job: "", lambda text: text,
                                     lambda *_args: None, nice=5)
        self.assertEqual(result.state, "pending")
        state = self.conn.execute("SELECT state FROM review_jobs WHERE job_id=?", (job_id,)).fetchone()[0]
        self.assertEqual(state, "queued")

    def test_provider_failure_schedules_retry_without_storing_exception_text(self):
        self.add_job()

        class FailedProvider:
            def complete(self, _prompt):
                raise RuntimeError("secret response content")

        result = process_next_review(self.path, FailedProvider(), lambda _job: "payload", lambda text: text,
                                     lambda *_args: None, nice=5, heartbeat_seconds=0.1)
        self.assertEqual(result.state, "retry_wait")
        row = self.conn.execute("SELECT attempt,error FROM review_jobs WHERE job_id=?", (result.job_id,)).fetchone()
        self.assertEqual((row["attempt"], row["error"]), (1, "RuntimeError"))

    def test_output_validation_failures_quarantine_instead_of_retrying(self):
        failures = (
            json.JSONDecodeError("invalid", "{bad", 1),
            KeyError("unknown response key"),
            TypeError("wrong response field type"),
        )
        persisted = []
        for index, failure in enumerate(failures):
            with self.subTest(failure=type(failure).__name__):
                job_id = self.add_job()

                def invalid(_raw, exc=failure):
                    raise exc

                result = process_next_review(
                    self.path, FakeProvider("raw response"), lambda _job: "prompt", invalid,
                    lambda *_args: persisted.append(index), nice=5, heartbeat_seconds=0.1)
                self.assertEqual((result.state, result.job_id), ("quarantined", job_id))
                row = self.conn.execute("SELECT attempt,error FROM review_jobs WHERE job_id=?", (job_id,)).fetchone()
                self.assertEqual(row["attempt"], 0)
                self.assertEqual(row["error"], f"OutputValidation:{type(failure).__name__}")
        self.assertEqual(persisted, [])

    def test_missing_skill_base_retries_without_calling_provider_or_logging_body(self):
        self.add_job()
        calls = []

        class NoCallProvider:
            def complete(self, _prompt):
                calls.append("provider")
                return "unexpected"

        def missing_base(_job):
            raise SkillPatchBaseUnavailable("secret skill text")

        result = process_next_review(self.path, NoCallProvider(),
                                     missing_base,
                                     lambda text: text, lambda *_args: None, nice=5, heartbeat_seconds=0.1)
        self.assertEqual((result.state, calls), ("retry_wait", []))
        row = self.conn.execute("SELECT attempt,error FROM review_jobs WHERE job_id=?", (result.job_id,)).fetchone()
        self.assertEqual((row["attempt"], row["error"]), (1, "SkillPatchBaseUnavailable"))
        self.assertNotIn("secret", row["error"])

    def test_permanently_oversized_skill_input_quarantines_without_provider(self):
        self.add_job()
        calls = []

        class NoCallProvider:
            def complete(self, _prompt):
                calls.append("provider")
                return "unexpected"

        def oversized(_job):
            raise SkillPatchInputTooLarge("private content")

        result = process_next_review(self.path, NoCallProvider(),
                                     oversized,
                                     lambda text: text, lambda *_args: None, nice=5, heartbeat_seconds=0.1)
        self.assertEqual((result.state, calls), ("quarantined", []))
        row = self.conn.execute("SELECT attempt,error FROM review_jobs WHERE job_id=?", (result.job_id,)).fetchone()
        self.assertEqual((row["attempt"], row["error"]), (0, "SkillPatchInputTooLarge"))
        self.assertNotIn("private", row["error"])

    def test_lease_is_renewed_while_provider_runs(self):
        self.add_job()
        extended = []

        class SlowProvider:
            def complete(inner_self, _prompt):
                time.sleep(0.18)
                row = self.conn.execute("SELECT lease_until FROM review_jobs").fetchone()
                extended.append(row[0])
                return "ok"

        result = process_next_review(self.path, SlowProvider(), lambda _job: "prompt", lambda text: text,
                                     lambda *_args: None, nice=5, lease_seconds=2, heartbeat_seconds=0.04)
        self.assertEqual(result.state, "completed")
        self.assertTrue(extended[0] > "2026-01-01T00:00:02.000Z")

    def test_skill_patch_context_keeps_complete_base_and_obeys_input_budget(self):
        text = "全" * 8000
        context = make_skill_patch_context("skill-a", 4, text, "review this", max_input_tokens=4000)
        self.assertIsNotNone(context)
        self.assertEqual(context.base_text, text)
        self.assertIn(text, context.prompt)
        self.assertIsNone(make_skill_patch_context("skill-a", 4, text, "review this", max_input_tokens=100))
        self.assertIsNone(make_skill_patch_context("skill-a", 4, text + "x", "review this", max_input_tokens=4000))
        candidate = make_skill_patch_candidate(context, "完成版")
        self.assertEqual((candidate.target_id, candidate.base_version, candidate.candidate_text), ("skill-a", 4, "完成版"))
        with self.assertRaises(ValueError):
            make_skill_patch_candidate(context, "x" * 8001)

    def test_store_prepares_skill_patch_from_current_published_text_only(self):
        with db.write_transaction(self.conn):
            self.conn.execute("INSERT INTO skills(skill_id,name,scope) VALUES ('skill-a','A','p')")
            self.conn.execute("INSERT INTO skill_versions VALUES ('skill-a',2,'current full text','hash','published',?)", (NOW,))
            self.conn.execute("INSERT INTO skill_versions VALUES ('skill-a',1,'old text','hash-old','superseded',?)", (NOW,))
        context = prepare_skill_patch_context(self.conn, target_id="skill-a", prompt="revise",
                                              max_input_tokens=100)
        self.assertEqual(context.base_version, 2)
        self.assertEqual(context.base_text, "current full text")
        self.assertIn("current full text", context.prompt)
        with self.assertRaises(SkillPatchBaseUnavailable):
            prepare_skill_patch_context(self.conn, target_id="missing", prompt="revise", max_input_tokens=100)
        with db.write_transaction(self.conn):
            self.conn.execute("UPDATE skill_versions SET content=? WHERE skill_id='skill-a' AND version=2",
                              ("x" * 8001,))
        with self.assertRaises(SkillPatchInputTooLarge):
            prepare_skill_patch_context(self.conn, target_id="skill-a", prompt="revise", max_input_tokens=4000)

    def test_secret_skill_patch_candidate_is_rejected_before_proposal_persistence(self):
        job_id = self.add_job()
        with db.write_transaction(self.conn):
            self.conn.execute("INSERT INTO skills(skill_id,name,scope) VALUES ('secret-skill','A','p')")
            self.conn.execute("INSERT INTO skill_versions VALUES ('secret-skill',1,'base','hash','published',?)", (NOW,))
            with self.assertRaises(CandidateSensitiveData):
                save_skill_patch_candidate(self.conn, job_id=job_id, target_id='secret-skill', base_version=1,
                    candidate_text='token=secretvalue123', scope='p', summary='update', evidence_refs=('d',),
                    redactor=Redactor(b"test-key-for-knowledge-redaction"), created_at=NOW)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM knowledge_proposals").fetchone()[0], 0)

    def test_skill_patch_rejects_evidence_ref_outside_input_digest(self):
        self.add_job()
        with db.write_transaction(self.conn):
            self.conn.execute("INSERT INTO skills(skill_id,name,scope) VALUES ('evidence-skill','A','p')")
            self.conn.execute("INSERT INTO skill_versions VALUES ('evidence-skill',1,'base','hash','published',?)", (NOW,))
            job_id = self.conn.execute("SELECT job_id FROM review_jobs ORDER BY job_id DESC LIMIT 1").fetchone()[0]
            with self.assertRaises(InvalidEvidenceRefs):
                save_skill_patch_candidate(self.conn, job_id=job_id, target_id='evidence-skill', base_version=1,
                    candidate_text='candidate', scope='p', summary='update', evidence_refs=('digest:other',),
                    redactor=Redactor(b"test-key-for-knowledge-redaction"), created_at=NOW)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM knowledge_proposals").fetchone()[0], 0)

    def test_skill_patch_save_rechecks_base_version_inside_atomic_store_path(self):
        self.add_job()
        job = claim_review_job(self.conn, now=NOW)
        with db.write_transaction(self.conn):
            self.conn.execute("INSERT INTO skills(skill_id,name,scope) VALUES ('skill-a','A','p')")
            self.conn.execute("INSERT INTO skill_versions VALUES ('skill-a',1,'base','hash','published',?)", (NOW,))
        self.assertEqual(read_current_skill(self.conn, "skill-a").version, 1)

        def save_old_version(conn, the_job):
            save_skill_patch_candidate(conn, job_id=the_job.job_id, target_id="skill-a", base_version=1,
                                       candidate_text="candidate", scope="p", summary="update",
                                       evidence_refs=("d",), redactor=Redactor(b"test-key-for-knowledge-redaction"), created_at=NOW)

        self.assertTrue(finish_review_job(self.conn, job, lambda conn: save_old_version(conn, job), now=NOW, redactor=Redactor(b"test-key-for-knowledge-redaction")))
        proposal = self.conn.execute("SELECT * FROM knowledge_proposals").fetchone()
        self.assertEqual((proposal["type"], proposal["base_version"], proposal["candidate_text"]),
                         ("skill_patch", 1, "candidate"))
        self.assertEqual(json.loads(proposal["evidence_json"])["digest_id"], "d")

        self.add_job()
        job2 = claim_review_job(self.conn, now=NOW)
        with db.write_transaction(self.conn):
            self.conn.execute("UPDATE skill_versions SET status='superseded' WHERE skill_id='skill-a' AND version=2")
            self.conn.execute("INSERT INTO skill_versions VALUES ('skill-a',3,'new base','hash3','published',?)", (NOW,))
        with self.assertRaises(StaleSkillPatch):
            finish_review_job(self.conn, job2, lambda conn: save_old_version(conn, job2), now=NOW)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM knowledge_proposals").fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
