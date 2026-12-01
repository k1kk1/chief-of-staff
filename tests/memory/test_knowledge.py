"""Tests for knowledge lifecycle (add, list, search, revoke, global quarantine, project isolation)."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import helpers
from cos_memory.normalize.redact import Redactor
from cos_memory.project_projection import generate, publish
from cos_memory.store import db, migrate
from cos_memory.store.knowledge import add_manual, delete, exclude, publish_proposal, revoke, rollback

REDACTOR = Redactor(b"test-key-for-knowledge-redaction")


class KnowledgeStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.conn = db.connect(Path(self.tmp.name) / "db")
        self.addCleanup(self.conn.close)
        migrate.ensure_schema(self.conn)
        c = self.conn
        c.execute("INSERT INTO projects VALUES('p','[]','project','now')")
        c.execute("INSERT INTO projects VALUES('other','[]','project','now')")
        c.execute("INSERT INTO sessions(session_id,agent_kind,native_session_id,project_id,first_seen_at,last_seen_at) VALUES('s','codex','n','p','now','now')")
        c.execute("INSERT INTO digests VALUES('d','s','p','e1','e2',1,'[]','{}','v','now')")
        c.execute("INSERT INTO review_jobs(idempotency_key,digest_id,tier,priority,state,created_at,updated_at) VALUES('j','d','review',1,'completed','now','now')")
        c.execute("INSERT INTO knowledge_proposals VALUES('pr',1,'memory',NULL,NULL,'p','summary','fact','{\"digest_id\":\"d\",\"evidence_refs\":[\"d\"]}','[]','draft','now')")

    def test_publish_rollback_and_exclusion_lifecycle(self):
        self.assertEqual(publish_proposal(self.conn, "pr", redactor=REDACTOR), "approved")
        self.assertEqual(self.conn.execute("SELECT statement FROM memory_entries WHERE status='published'").fetchone()[0], "fact")
        exclude(self.conn, "pr", actor="owner", reason="obsolete")
        self.assertEqual(self.conn.execute("SELECT status FROM memory_entries WHERE memory_id='pr'").fetchone()[0], "revoked")
        with self.assertRaisesRegex(ValueError, "excluded from republishing"):
            rollback(self.conn, "pr", 1, actor="owner", reason="restore")
        self.conn.execute("INSERT INTO knowledge_proposals VALUES('pr2',1,'memory','pr',1,'p','s','new','{\"digest_id\":\"d\",\"evidence_refs\":[\"d\"]}','[]','draft','now')")
        self.assertEqual(publish_proposal(self.conn, "pr2", redactor=REDACTOR), "rejected")

    def test_global_requires_checker_and_never_projects_to_projects(self):
        self.conn.execute("UPDATE knowledge_proposals SET scope='global' WHERE proposal_id='pr'")
        self.assertEqual(publish_proposal(self.conn, "pr", redactor=REDACTOR), "quarantined")
        self.assertEqual(self.conn.execute("SELECT count(*) FROM memory_entries").fetchone()[0], 0)
        for checker in (lambda **_: False, lambda **_: (_ for _ in ()).throw(RuntimeError("boom"))):
            self.assertEqual(publish_proposal(self.conn, "pr", redactor=REDACTOR, shared_eligibility=checker), "quarantined")
        self.assertEqual(self.conn.execute("SELECT count(*) FROM memory_entries").fetchone()[0], 0)

        # Even if global knowledge exists in DB, project projections isolate strictly to the project.
        self.conn.execute("INSERT INTO memory_entries VALUES('g1',1,'global','Global note','published','now')")
        add_manual(self.conn, "p", "Project P fact.", redactor=REDACTOR, author="owner")
        add_manual(self.conn, "other", "Project Other fact.", redactor=REDACTOR, author="owner")
        ctx_p = generate(self.conn, "p")["CONTEXT.md"].decode("utf-8")
        self.assertIn("Project P fact.", ctx_p)
        self.assertNotIn("Project Other fact.", ctx_p)
        self.assertNotIn("Global note", ctx_p)

    def test_protected_skill_patch_quarantined_and_secret_rejected(self):
        self.conn.execute("INSERT INTO skills(skill_id,name,scope,protected) VALUES('locked','Locked','global',1)")
        self.conn.execute("UPDATE knowledge_proposals SET type='skill_patch',target_id='locked',base_version=1,scope='global' WHERE proposal_id='pr'")
        self.assertEqual(publish_proposal(self.conn, "pr", redactor=REDACTOR, shared_eligibility=lambda **_: True), "quarantined")
        self.assertEqual(self.conn.execute("SELECT count(*) FROM skill_versions").fetchone()[0], 0)

        self.conn.execute("INSERT INTO knowledge_proposals VALUES('pr-sec',1,'memory',NULL,NULL,'p','s','token=secretValue123','{\"digest_id\":\"d\",\"evidence_refs\":[\"d\"]}','[]','draft','now')")
        self.assertEqual(publish_proposal(self.conn, "pr-sec", redactor=REDACTOR), "rejected")
        delete(self.conn, "pr", actor="owner", reason="clean") if False else None

    def test_add_manual_rejects_global_and_secrets_and_revoke_blocks_projection(self):
        with self.assertRaises(ValueError):
            add_manual(self.conn, "global", "Global manual", redactor=REDACTOR, author="owner")
        with self.assertRaises(ValueError):
            add_manual(self.conn, "p", "api_key=TopSecretValue99", redactor=REDACTOR, author="owner")
        kid, _ = add_manual(self.conn, "p", "Scoped rule", redactor=REDACTOR, author="owner")
        revoke(self.conn, kid, actor="owner", reason="no longer needed")
        out_root = (Path(self.tmp.name) / "proj").resolve() if False else Path(self.tmp.name).resolve() / "proj"
        out_root.mkdir()
        current = publish(self.conn, "p", out_root)
        self.assertNotIn("Scoped rule", (current / "CONTEXT.md").read_text(encoding="utf-8"))


class KnowledgeCliTest(helpers.MemoryCase):
    def test_knowledge_list_search_add_and_revoke(self):
        self.write_config({"proj-a": [helpers.PROJECT_A], "proj-b": [helpers.PROJECT_B]})
        out = self.ok("knowledge", "add", "Always check migrations before release.", "--project", "proj-a",
                      "--note", "release incident", "--by", "owner")
        self.assertIn("origin=manual", out)
        kid = out.split("id=")[1].split()[0]

        listed = self.ok("knowledge", "list")
        self.assertIn(kid, listed)
        self.assertIn("Always check migrations before release.", listed)
        self.assertIn("knowledge: published=1", listed)

        found_a = self.ok("knowledge", "search", "migrations", "--project", "proj-a")
        found_b = self.ok("knowledge", "search", "migrations", "--project", "proj-b")
        self.assertIn("knowledge search: results=1", found_a)
        self.assertIn("knowledge search: results=0", found_b)

        # Secret rejection on add.
        code, _, err = self.cli("knowledge", "add", "token=ghp_" + "Z" * 36, "--project", "proj-a")
        self.assertEqual(code, 2)
        self.assertIn("秘匿化", err)

        # Empty reason rejected; valid revoke hides from list & search while keeping history.
        self.assertEqual(self.cli("knowledge", "revoke", kid, "--reason", "   ")[0], 2)
        revoked = self.ok("knowledge", "revoke", kid, "--reason", "outdated")
        self.assertIn(f"knowledge revoke: id={kid}", revoked)
        self.assertIn("knowledge: published=0", self.ok("knowledge", "list"))
        self.assertIn("knowledge search: results=0", self.ok("knowledge", "search", "migrations"))
        self.assertEqual(self.scalar("SELECT status FROM memory_entries WHERE memory_id=?", kid), "revoked")


if __name__ == "__main__":
    unittest.main()
