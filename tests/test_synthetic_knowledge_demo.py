import json
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from scripts import synthetic_knowledge_demo as demo


class SyntheticKnowledgeDemoTests(unittest.TestCase):
    def test_candidate_saved_with_synthetic_digest_and_project_scope(self):
        result = {}
        def observe(db, status):
            conn = sqlite3.connect(db)
            result["proposal"] = conn.execute("SELECT scope,candidate_text,evidence_json,state FROM knowledge_proposals").fetchone()
            result["memory_count"] = conn.execute("SELECT count(*) FROM memory_entries").fetchone()[0]
            conn.close()
            result["status"] = status
        output = demo.persist("再起動要否を確認する", "project", _observe=observe)
        self.assertIn("CONTEXT.md", output)
        self.assertIn("再起動要否を確認する", output)
        self.assertIn("EVIDENCE", output)
        self.assertIn("evidence_refs:", output)
        self.assertEqual(tuple(result["proposal"])[0:2], ("synthetic-project", "再起動要否を確認する"))
        evidence = json.loads(result["proposal"][2])
        self.assertTrue(evidence["digest_id"].startswith("digest:"))
        self.assertEqual(evidence["evidence_refs"], [evidence["digest_id"]])
        self.assertEqual(result["proposal"][3], "approved")
        self.assertEqual(result["status"], "approved")
        self.assertEqual(result["memory_count"], 1)

    def test_sensitive_candidate_rejected(self):
        result = {}
        def observe(db, status):
            conn = sqlite3.connect(db)
            result["state"] = conn.execute("SELECT state FROM knowledge_proposals").fetchone()[0]
            result["candidate"] = conn.execute("SELECT candidate_text FROM knowledge_proposals").fetchone()[0]
            result["memory_count"] = conn.execute("SELECT count(*) FROM memory_entries").fetchone()[0]
            conn.close()
            result["status"] = status
        with self.assertRaises(ValueError):
            demo.persist("api_key=abcdefghijklmnop", "project", _observe=observe)
        self.assertEqual(result["status"], "rejected")
        self.assertEqual(result["state"], "rejected")
        self.assertNotIn("abcdefghijklmnop", result["candidate"])
        self.assertEqual(result["memory_count"], 0)

    def test_existing_arbitrary_database_and_symlink_parent_are_unreachable(self):
        with tempfile.TemporaryDirectory() as temp:
            parent = Path(temp) / "ordinary"
            parent.mkdir()
            db = parent / "protected.sqlite3"
            conn = sqlite3.connect(db)
            conn.execute("CREATE TABLE protected(value TEXT)")
            conn.execute("INSERT INTO protected VALUES('preserve')")
            conn.commit()
            conn.close()
            before = db.read_bytes()
            link = Path(temp) / "synthetic-knowledge-link"
            link.symlink_to(parent, target_is_directory=True)
            with self.assertRaises(TypeError):
                demo.persist("candidate", "project", db)
            self.assertEqual(db.read_bytes(), before)
            self.assertTrue(link.is_symlink())
            class SymlinkTemp:
                def __enter__(self): return str(link)
                def __exit__(self, *args): return False
            with patch.object(demo.tempfile, "TemporaryDirectory", return_value=SymlinkTemp()):
                with self.assertRaises(RuntimeError):
                    demo.persist("candidate", "project")
            self.assertEqual(db.read_bytes(), before)

    def test_database_creation_collision_fails_without_overwrite(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            db = root / "synthetic.sqlite3"
            db.write_bytes(b"protected")
            class ExistingTemp:
                def __enter__(self): return str(root)
                def __exit__(self, *args): return False
            with patch.object(demo.tempfile, "TemporaryDirectory", return_value=ExistingTemp()):
                with self.assertRaises(FileExistsError):
                    demo.persist("candidate", "project")
            self.assertEqual(db.read_bytes(), b"protected")

    def test_bad_scope_fails_before_directory_creation(self):
        with patch.object(demo.tempfile, "TemporaryDirectory") as create_temp:
            with self.assertRaises(ValueError):
                demo.persist("candidate", "global")
            create_temp.assert_not_called()

    def test_generator_failure_fails_closed(self):
        with patch.object(demo.subprocess, "run", side_effect=OSError("unavailable")):
            with self.assertRaises(OSError):
                demo.run()


if __name__ == "__main__":
    unittest.main()
