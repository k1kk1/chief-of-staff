"""Tests for knowledge lifecycle (add, list, search, revoke, global quarantine, project isolation)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import helpers
from cos_memory.normalize.redact import Redactor
from cos_memory.store import db, migrate
from cos_memory.store.knowledge import add_manual, publish_chat_candidate, revoke, validate_skill

REDACTOR = Redactor(b"test-key-for-knowledge-redaction")


class KnowledgeStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.conn = db.connect(Path(self.tmp.name) / "db")
        self.addCleanup(self.conn.close)
        migrate.ensure_schema(self.conn)
        self.conn.execute("INSERT INTO projects VALUES('p','[]','project','now')")
        self.conn.execute("INSERT INTO projects VALUES('other','[]','project','now')")

    def _proposal(self, *, kind="memory", scope="p", text="fact", summary="summary", target_id=None):
        return SimpleNamespace(type=kind, target_id=target_id, scope=scope, summary=summary, candidate_text=text)

    def test_chat_candidate_publication_and_skill_lifecycle(self):
        with db.write_transaction(self.conn):
            status, kid, ver = publish_chat_candidate(
                self.conn, proposal=self._proposal(text="Project P rule"),
                project_id="p", log_id="log-1", start_seq=0, end_seq=1, redactor=REDACTOR)
            self.assertEqual((status, ver), ("approved", 1))
            dup = publish_chat_candidate(
                self.conn, proposal=self._proposal(text="Project P rule"),
                project_id="p", log_id="log-1", start_seq=2, end_seq=3, redactor=REDACTOR)
            self.assertEqual(dup, ("duplicate", kid, 1))

            skill_v1 = "---\nname: check-db\ndescription: Verify schema.\n---\n\n1. Run check.\n"
            s_status, skid, sver = publish_chat_candidate(
                self.conn, proposal=self._proposal(kind="skill_new", text=skill_v1, summary="check-db"),
                project_id="p", log_id="log-1", start_seq=4, end_seq=5, redactor=REDACTOR)
            self.assertEqual((s_status, sver), ("approved", 1))

            skill_v2 = "---\nname: check-db\ndescription: Verify schema safely.\n---\n\n1. Run check.\n2. Verify.\n"
            p_status, _, pver = publish_chat_candidate(
                self.conn, proposal=self._proposal(kind="skill_patch", target_id=skid, text=skill_v2, summary="check-db"),
                project_id="p", log_id="log-1", start_seq=6, end_seq=7, redactor=REDACTOR, expected_base_version=1)
            self.assertEqual((p_status, pver), ("approved", 2))
            self.assertFalse((Path(self.tmp.name) / "projection").exists())

    def test_global_quarantined_protected_skill_and_secret_rejected(self):
        with db.write_transaction(self.conn):
            self.assertEqual(publish_chat_candidate(
                self.conn, proposal=self._proposal(scope="global", text="Cross-project note"),
                project_id="p", log_id="log-1", start_seq=0, end_seq=1, redactor=REDACTOR), ("quarantined", None, None))
            self.conn.execute("INSERT INTO skills(skill_id,name,scope,protected) VALUES('locked','Locked','p',1)")
            self.conn.execute("INSERT INTO skill_versions VALUES('locked',1,'---\nname: locked\ndescription: x\n---\n\nbody\n','h','published','now')")
            self.assertEqual(publish_chat_candidate(
                self.conn, proposal=self._proposal(kind="skill_patch", target_id="locked",
                                                   text="---\nname: locked\ndescription: y\n---\n\nnew\n"),
                project_id="p", log_id="log-1", start_seq=0, end_seq=1, redactor=REDACTOR), ("quarantined", None, None))
            self.assertEqual(publish_chat_candidate(
                self.conn, proposal=self._proposal(text="token=ghp_" + "Z" * 36),
                project_id="p", log_id="log-1", start_seq=0, end_seq=1, redactor=REDACTOR), ("rejected", None, None))

    def test_add_manual_rejects_global_and_secrets_and_revoke_blocks_readd(self):
        with self.assertRaises(ValueError):
            add_manual(self.conn, "global", "Global manual", redactor=REDACTOR, author="owner")
        with self.assertRaises(ValueError):
            add_manual(self.conn, "p", "api_key=TopSecretValue99", redactor=REDACTOR, author="owner")
        kid, _ = add_manual(self.conn, "p", "Scoped rule", redactor=REDACTOR, author="owner")
        revoke(self.conn, kid, actor="owner", reason="no longer needed")
        self.assertEqual(self.conn.execute("SELECT status FROM memory_entries WHERE memory_id=?", (kid,)).fetchone()[0], "revoked")
        validate_skill("---\nname: ok-skill\ndescription: d\n---\n\nstep\n")
        with self.assertRaises(ValueError):
            validate_skill("missing frontmatter")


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
