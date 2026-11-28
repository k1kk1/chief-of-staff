from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import helpers  # noqa: F401
from cos_memory.project_projection import publish
from cos_memory.store import db, migrate
from cos_memory.store.digests import triage_events
from cos_memory.store.knowledge import publish_proposal
from cos_memory.config import load_config
from cos_memory.normalize.redact import Redactor


class ProjectProjectionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        # Resolve macOS /var -> /private/var and any temp-root aliases so the
        # fixture itself has no symlink ancestors.
        base = Path(self.tmp.name).resolve()
        self.conn = db.connect(base / "synthetic.sqlite3")
        self.addCleanup(self.conn.close)
        migrate.ensure_schema(self.conn)
        self.conn.execute("INSERT INTO projects VALUES('project-a','[]','project','now')")
        self.conn.execute("INSERT INTO projects VALUES('project-b','[]','project','now')")
        self.conn.execute("INSERT INTO memory_entries VALUES('a',1,'project-a','Synthetic A','published','now')")
        self.conn.execute("INSERT INTO memory_entries VALUES('b',1,'project-b','Synthetic B','published','now')")
        self.conn.execute("INSERT INTO memory_entries VALUES('g',1,'global','Synthetic global','published','now')")
        self.conn.execute("INSERT INTO sessions(session_id,agent_kind,native_session_id,project_id,first_seen_at,last_seen_at) VALUES('session-a','codex','native-a','project-a','now','now')")
        self.conn.execute("INSERT INTO digests VALUES('digest-a','session-a','project-a','event-a','event-a',1,'[]',?, 'v1','now')", ('{\"goal\":\"synthetic\",\"evidence_refs\":[\"safe#1\"]}',))
        self.conn.execute("INSERT INTO provenance VALUES('a',1,'digest-a','candidate')")
        self.root = base / "managed"
        self.root.mkdir()

    def test_cross_process_reads_current_and_rebuild_drops_revoked_knowledge(self):
        current = publish(self.conn, "project-a", self.root)
        script = "import json; from pathlib import Path; p=Path(r'''" + str(current) + "'''); print((p/'CONTEXT.md').read_text()); print((p/'manifest.json').read_text()); print((p/'evidence.json').read_text())"
        result = subprocess.run([sys.executable, "-c", script], check=True, capture_output=True, text=True,
                                env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[2] / "src")})
        self.assertIn("Synthetic A", result.stdout)
        self.assertNotIn("Synthetic B", result.stdout)
        self.assertNotIn("Synthetic global", result.stdout)
        evidence = json.loads((current / "evidence.json").read_text())
        manifest = json.loads((current / "manifest.json").read_text())
        self.assertEqual(evidence, {"a": [{"knowledge_version": 1, "digest_id": "digest-a", "evidence_refs": ["safe#1"]}]})
        self.assertIn("evidence.json", manifest["files"])
        self.assertNotIn("digest-b", json.dumps(evidence))
        self.assertNotIn("global", json.dumps(evidence))
        self.conn.execute("UPDATE memory_entries SET status='revoked' WHERE memory_id='a'")
        publish(self.conn, "project-a", self.root)
        self.assertNotIn("Synthetic A", current.joinpath("CONTEXT.md").read_text())

    def test_projection_recovery_accepts_duplicate_provenance_refs(self):
        self.conn.execute("UPDATE digests SET safe_digest=? WHERE digest_id='digest-a'",
                          ('{"evidence_refs":["safe#1","safe#1","safe#2"]}',))
        current = publish(self.conn, "project-a", self.root)
        evidence = json.loads((current / "evidence.json").read_text(encoding="utf-8"))
        self.assertEqual(evidence["a"][0]["evidence_refs"], ["safe#1", "safe#2"])

    def test_rejects_symlink_in_management_root_ancestor(self):
        actual = Path(self.tmp.name).resolve() / "actual"
        actual.mkdir()
        root = actual / "managed"
        root.mkdir()
        alias = actual.parent / "managed-alias"
        alias.symlink_to(actual, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "symlink component"):
            publish(self.conn, "project-a", alias / "managed")
        self.assertFalse((root / "project-a").exists())

    def test_rejects_traversal_symlink_and_existing_current_file(self):
        for project in ("../escape", "global", ""):
            with self.assertRaises(ValueError):
                publish(self.conn, project, self.root)
        (self.root / "project-a").symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(ValueError):
            publish(self.conn, "project-a", self.root)
        (self.root / "project-a").unlink()
        (self.root / "project-a").mkdir()
        (self.root / "project-a" / "current").write_text("unmanaged")
        with self.assertRaises(FileExistsError):
            publish(self.conn, "project-a", self.root)

    def test_rejects_symlink_in_release_and_preserves_current(self):
        current = publish(self.conn, "project-a", self.root)
        old_link = os.readlink(current)
        release = current.resolve()
        outside = self.root / "outside"
        outside.mkdir()
        (release / "escape").symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "symlinks are not allowed"):
            publish(self.conn, "project-a", self.root)
        self.assertEqual(os.readlink(current), old_link)

    def test_current_replace_failure_preserves_old_current(self):
        current = publish(self.conn, "project-a", self.root)
        old_link = os.readlink(current)
        self.conn.execute("UPDATE memory_entries SET statement='Synthetic A updated' WHERE memory_id='a'")
        with patch("cos_memory.project_projection.os.replace", side_effect=OSError("synthetic replace failure")):
            with self.assertRaisesRegex(OSError, "synthetic replace failure"):
                publish(self.conn, "project-a", self.root)
        self.assertEqual(os.readlink(current), old_link)
        self.assertIn("Synthetic A", current.joinpath("CONTEXT.md").read_text())

    def test_invalid_evidence_preserves_old_current(self):
        current = publish(self.conn, "project-a", self.root)
        old_link = os.readlink(current)
        self.conn.execute("UPDATE digests SET safe_digest='not-json' WHERE digest_id='digest-a'")
        with self.assertRaisesRegex(ValueError, "invalid safe_digest JSON"):
            publish(self.conn, "project-a", self.root)
        self.assertEqual(os.readlink(current), old_link)
        self.assertIn("Synthetic A", (current / "CONTEXT.md").read_text())

    def test_empty_evidence_refs_preserves_old_current(self):
        current = publish(self.conn, "project-a", self.root)
        old_link = os.readlink(current)
        self.conn.execute("UPDATE digests SET safe_digest='{}' WHERE digest_id='digest-a'")
        with self.assertRaisesRegex(ValueError, "invalid safe_digest evidence_refs"):
            publish(self.conn, "project-a", self.root)
        self.assertEqual(os.readlink(current), old_link)
        self.assertIn("Synthetic A", (current / "CONTEXT.md").read_text())

    def test_memory_skill_knowledge_id_collision_preserves_old_current(self):
        current = publish(self.conn, "project-a", self.root)
        old_link = os.readlink(current)
        self.conn.execute("INSERT INTO skills(skill_id,name,scope) VALUES('a','Collision','project-a')")
        self.conn.execute("INSERT INTO skill_versions VALUES('a',1,?,'hash','published','now')",
                          ("---\nname: Collision\ndescription: Reusable steps\n---\nbody\n",))
        with self.assertRaisesRegex(ValueError, "knowledge_id collision"):
            publish(self.conn, "project-a", self.root)
        self.assertEqual(os.readlink(current), old_link)
        self.assertIn("Synthetic A", (current / "CONTEXT.md").read_text())

    def test_failed_generation_preserves_old_current(self):
        current = publish(self.conn, "project-a", self.root)
        old_link = os.readlink(current)
        self.conn.execute("INSERT INTO memory_entries VALUES('huge',1,'project-a',?,'published','now')", ("x" * 17000,))
        with self.assertRaises(ValueError):
            publish(self.conn, "project-a", self.root)
        self.assertEqual(os.readlink(current), old_link)
        self.assertIn("Synthetic A", current.joinpath("CONTEXT.md").read_text())


class ProjectProjectionLogFlowTest(helpers.CompanionCase):
    def test_synthetic_ingest_triage_publish_and_read_evidence_in_another_process(self):
        self.init({"fixture-project": [helpers.PROJECT_A]})
        self.stage_codex("codex_fix_after_error.jsonl")
        self.ok("run")
        conn = self.db()
        report = triage_events(conn, load_config(self.home / "config.toml").projects)
        self.assertGreater(report["segments"], 0)
        digest = conn.execute("SELECT digest_id,safe_digest FROM digests WHERE project_id='fixture-project'").fetchone()
        self.assertIsNotNone(digest)
        job = conn.execute("SELECT job_id FROM review_jobs WHERE digest_id=? ORDER BY job_id LIMIT 1", (digest["digest_id"],)).fetchone()
        proposal_id = "synthetic-proposal"
        evidence = json.dumps({"digest_id": digest["digest_id"], "evidence_refs": [digest["digest_id"]]})
        conn.execute("INSERT INTO knowledge_proposals(proposal_id,job_id,type,scope,summary,candidate_text,evidence_json,uncertainties,state,created_at) VALUES(?,?,'memory','fixture-project','summary','Synthetic published knowledge',?,'[]','draft','now')", (proposal_id, job["job_id"], evidence))
        self.assertEqual(publish_proposal(conn, proposal_id, redactor=Redactor(b"synthetic-test-key")), "approved")
        root = self.root.resolve() / "managed"
        root.mkdir()
        current = publish(conn, "fixture-project", root)
        script = "import json; from pathlib import Path; p=Path(r'''" + str(current) + "'''); m=json.loads((p/'manifest.json').read_text()); e=json.loads((p/'evidence.json').read_text()); assert 'evidence.json' in m['files']; print(json.dumps({'context':(p/'CONTEXT.md').read_text(),'manifest':m,'evidence':e}))"
        result = subprocess.run([sys.executable, "-c", script], check=True, capture_output=True, text=True,
                                env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[2] / "src")})
        data = json.loads(result.stdout)
        self.assertIn("Synthetic published knowledge", data["context"])
        self.assertEqual(data["evidence"][proposal_id][0]["knowledge_version"], 1)
        self.assertEqual(data["evidence"][proposal_id][0]["digest_id"], digest["digest_id"])
        self.assertEqual(data["evidence"][proposal_id][0]["evidence_refs"], json.loads(digest["safe_digest"])["evidence_refs"])
        self.assertEqual(current.resolve().name, f"r{data['manifest']['knowledge_revision']}-{data['manifest']['content_hash'][:16]}")


if __name__ == "__main__":
    unittest.main()
