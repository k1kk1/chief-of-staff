import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import helpers  # noqa: F401
from cos_memory.distribute import generate
from cos_memory.store import db, migrate


ROOT = Path(__file__).resolve().parents[2]


class ProjectKnowledgeScriptsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(self.tmp.cleanup)
        self.database = Path(self.tmp.name) / "knowledge.sqlite"
        self.conn = db.connect(self.database)
        self.addCleanup(self.conn.close)
        migrate.ensure_schema(self.conn)
        self.conn.execute("INSERT INTO projects VALUES('p','[]','project','now')")

    def add_long_knowledge(self):
        for index in range(25):
            memory_id = f"m{index:02}"
            self.conn.execute(
                "INSERT INTO memory_entries VALUES(?,1,'p',?,'published','now')",
                (memory_id, f"fact-{index:02}-" + "x" * 100),
            )
            self.conn.execute(
                "INSERT INTO knowledge_origins(knowledge_id,version,origin,author,note,created_at) "
                "VALUES(?,1,'manual','test',NULL,'now')",
                (memory_id,),
            )
        self.conn.commit()

    def run_script(self, action, *args):
        env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
        return subprocess.run(
            [sys.executable, "-m", "cos_memory", "knowledge", action, "--database", str(self.database), "--project", "p", *args],
            cwd=ROOT, env=env, text=True, capture_output=True, check=False,
        )

    def test_scripts_accept_context_over_2000_characters(self):
        self.add_long_knowledge()
        result = self.run_script("context")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertGreater(len(result.stdout), 2000)
        self.assertIn("fact-24", result.stdout)

        result = self.run_script("session", "--consumer", "codex")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertGreater(len(result.stdout), 2000)
        self.assertIn("fact-24", result.stdout)

    def test_default_limit_and_small_input_and_errors_are_preserved(self):
        self.conn.execute("INSERT INTO memory_entries VALUES('too-long',1,'p',?,'published','now')", ("x" * 16000,))
        self.conn.commit()
        with self.assertRaisesRegex(ValueError, "16,000 characters"):
            generate(self.conn, "p")
        self.conn.execute("DELETE FROM memory_entries")
        self.conn.execute("DELETE FROM knowledge_origins")
        self.conn.execute("INSERT INTO memory_entries VALUES('small',1,'p','small fact','published','now')")
        self.conn.execute("INSERT INTO knowledge_origins(knowledge_id,version,origin,author,note,created_at) VALUES('small',1,'manual','test',NULL,'now')")
        self.conn.commit()
        context = self.run_script("context")
        self.assertEqual(context.returncode, 0, context.stderr)
        self.assertIn("small fact", context.stdout)
        session = self.run_script("session", "--consumer", "claude_code")
        self.assertEqual(session.returncode, 0, session.stderr)
        self.assertIn("small fact", session.stdout)

        missing_project = subprocess.run(
            [sys.executable, "-m", "cos_memory", "knowledge", "context",
             "--database", str(self.database), "--project", "missing"],
            cwd=ROOT, env=dict(os.environ, PYTHONPATH=str(ROOT / "src")),
            text=True, capture_output=True, check=False,
        )
        self.assertEqual(missing_project.returncode, 2)
        self.assertIn("project knowledge rejected", missing_project.stderr)

        missing_session_project = subprocess.run(
            [sys.executable, "-m", "cos_memory", "knowledge", "session",
             "--database", str(self.database), "--project", "missing", "--consumer", "codex"],
            cwd=ROOT, env=dict(os.environ, PYTHONPATH=str(ROOT / "src")),
            text=True, capture_output=True, check=False,
        )
        self.assertEqual(missing_session_project.returncode, 2)
        self.assertEqual(missing_session_project.stdout, "")
        self.assertIn("project knowledge session rejected", missing_session_project.stderr)


if __name__ == "__main__":
    unittest.main()
