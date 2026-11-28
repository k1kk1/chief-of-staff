import importlib
import json
import sys
import unittest

import helpers  # noqa
from cos_memory.store import db, migrate


class DistributeTest(unittest.TestCase):
    def _unload_distributor(self):
        sys.modules.pop("cos_memory.distribute", None)
        package = sys.modules.get("cos_memory")
        if package is not None and hasattr(package, "distribute"):
            delattr(package, "distribute")

    def setUp(self):
        import tempfile
        from pathlib import Path
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        module = importlib.import_module("cos_memory.distribute")
        self.codex_reference_line = module.codex_reference_line
        self.generate = module.generate
        self.addCleanup(self._unload_distributor)
        self.conn = db.connect(Path(self.tmp.name) / "db")
        self.addCleanup(self.conn.close)
        migrate.ensure_schema(self.conn)
        self.conn.execute("INSERT INTO projects VALUES('p','[]','project','now')")
        self.conn.execute("INSERT INTO projects VALUES('q','[]','project','now')")

    def test_deterministic_scope_filtered_and_revocations_take_effect(self):
        c = self.conn
        c.execute("INSERT INTO memory_entries VALUES('m',1,'p','project fact','published','now')")
        c.execute("INSERT INTO memory_entries VALUES('other',1,'q','secret other project','published','now')")
        c.execute("INSERT INTO memory_entries VALUES('g',1,'global','global fact','published','now')")
        c.execute("INSERT INTO memory_entries VALUES('revoked',1,'p','do not show','revoked','now')")
        c.execute("INSERT INTO skills(skill_id,name,scope) VALUES('s','Skill','p')")
        c.execute("INSERT INTO skill_versions VALUES('s',1,?,?, 'published','now')",
                  ("---\nname: Skill\ndescription: Reusable steps\n---\nbody\n", "hash"))
        c.execute("INSERT INTO knowledge_tombstones VALUES('s','now','deleted')")
        c.execute("INSERT INTO skills(skill_id,name,scope) VALUES('live','Live skill','p')")
        skill_content = "---\nname: Live skill\ndescription: Reusable steps\n---\nbody\n"
        c.execute("INSERT INTO skill_versions VALUES('live',1,?,'hash','published','now')", (skill_content,))
        c.commit()
        first = self.generate(c, "p")
        self.assertEqual(first, self.generate(c, "p"))
        text = first["CONTEXT.md"].decode()
        self.assertIn("project fact", text)
        self.assertNotIn("secret other project", text)
        self.assertNotIn("global fact", text)
        self.assertNotIn("do not show", text)
        self.assertNotIn("skills/s", text)
        self.assertIn("Live skill", text)
        self.assertEqual(first["skills/live/SKILL.md"].decode(), skill_content)
        self.assertEqual(json.loads(first["manifest.json"])["files"], ["CONTEXT.md", "skills/live/SKILL.md"])

        # Exercise a new-session-style read from a disposable projection directory.
        from pathlib import Path
        projection = Path(self.tmp.name) / "projection"
        for relative, payload in first.items():
            target = projection / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(payload)
        context = (projection / "CONTEXT.md").read_text(encoding="utf-8")
        self.assertIn("project fact", context)
        # The approved design specifies one AGENTS.md reference line, not its wording.
        # Build it only in this disposable project and resolve the sibling context.
        codex_project = Path(self.tmp.name) / "codex-project"
        codex_project.mkdir()
        (codex_project / "AGENTS.md").write_text(self.codex_reference_line() + "\n", encoding="utf-8")
        (codex_project / "CONTEXT.md").write_bytes(first["CONTEXT.md"])
        agents_text = (codex_project / "AGENTS.md").read_text(encoding="utf-8")
        self.assertEqual(agents_text.splitlines(), ["Read CONTEXT.md for project-specific context."])
        context_ref = codex_project / "CONTEXT.md"
        self.assertIn("project fact", context_ref.read_text(encoding="utf-8"))
        self.assertIn("skills/live/SKILL.md", context)
        self.assertEqual((projection / "skills/live/SKILL.md").read_text(encoding="utf-8"), skill_content)
        # Simulate the Claude Code setup link in the temporary environment only.
        claude_skill = Path(self.tmp.name) / ".claude" / "skills" / "Live"
        claude_skill.parent.mkdir(parents=True, exist_ok=True)
        claude_skill.symlink_to(projection / "skills/live", target_is_directory=True)
        self.assertEqual((claude_skill / "SKILL.md").read_text(encoding="utf-8"), skill_content)

        # A correction adds a published version and supersedes the old; export reflects it.
        c.execute("UPDATE memory_entries SET status='superseded' WHERE memory_id='m'")
        c.execute("INSERT INTO memory_entries VALUES('m',2,'p','corrected fact','published','later')")
        after_correction = self.generate(c, "p")["CONTEXT.md"].decode()
        self.assertIn("corrected fact", after_correction)
        self.assertNotIn("project fact", after_correction)
        c.execute("UPDATE memory_entries SET status='revoked' WHERE memory_id='m' AND status='published'")
        self.assertNotIn("corrected fact", self.generate(c, "p")["CONTEXT.md"].decode())

    def test_projection_deduplicates_repeated_safe_evidence_refs_in_stable_order(self):
        self.conn.execute("INSERT INTO sessions(session_id,agent_kind,native_session_id,project_id,first_seen_at,last_seen_at) VALUES('session-a','codex','native-a','p','now','now')")
        self.conn.execute(
            "INSERT INTO digests VALUES(?,?,?,?,?,?,?,?,?,?)",
            ("digest-a", "session-a", "p", "event-1", "event-2", 1, "[]",
             json.dumps({"evidence_refs": ["ref-a", "ref-a", "ref-b", "ref-a"]}), "v1", "now"),
        )
        self.conn.execute("INSERT INTO memory_entries VALUES('memory-a',1,'p','synthetic','published','now')")
        self.conn.execute("INSERT INTO provenance VALUES('memory-a',1,'digest-a','candidate')")
        files = self.generate(self.conn, "p", include_evidence=True)
        evidence = json.loads(files["evidence.json"])
        self.assertEqual(evidence["memory-a"][0]["evidence_refs"], ["ref-a", "ref-b"])

    def test_context_limit_is_16000_inclusive_and_supports_long_memory_sets(self):
        for index in range(69):
            self.conn.execute("INSERT INTO memory_entries VALUES(?,?,?,'x' || ?, 'published',?)",
                              (f"memory-{index:02d}", 1, "p", "y" * 90, "now"))
        context = self.generate(self.conn, "p")["CONTEXT.md"].decode("utf-8")
        self.assertGreater(len(context), 2000)
        self.assertLessEqual(len(context), 16000)

        self.conn.execute("DELETE FROM memory_entries WHERE scope='p'")
        self.conn.execute("INSERT INTO memory_entries VALUES('boundary',1,'p','x','published','now')")
        baseline = self.generate(self.conn, "p")["CONTEXT.md"].decode("utf-8")
        statement_size = 16000 - len(baseline) + 1
        self.conn.execute("UPDATE memory_entries SET statement=? WHERE memory_id='boundary'", ("x" * statement_size,))
        exact_boundary = self.generate(self.conn, "p")["CONTEXT.md"].decode("utf-8")
        self.assertEqual(len(exact_boundary), 16000)
        self.conn.execute("UPDATE memory_entries SET statement=statement || 'x' WHERE memory_id='boundary'")
        with self.assertRaisesRegex(ValueError, "16,000 characters"):
            self.generate(self.conn, "p")

    def test_rejects_global_as_project_target_and_invalid_skill(self):
        with self.assertRaises(ValueError):
            self.generate(self.conn, "global")
        self.conn.execute("INSERT INTO skills(skill_id,name,scope) VALUES('bad','Bad','p')")
        self.conn.execute("INSERT INTO skill_versions VALUES('bad',1,'not a skill','hash','published','now')")
        with self.assertRaisesRegex(ValueError, "frontmatter"):
            self.generate(self.conn, "p")
    def test_rejects_path_traversal_skill_ids(self):
        self.conn.execute("INSERT INTO skills(skill_id,name,scope) VALUES('../escape','Escape','p')")
        self.conn.execute("INSERT INTO skill_versions VALUES('../escape',1,'---\\nname: Escape\\ndescription: Reusable steps\\n---\\nbody\\n','hash','published','now')")
        with self.assertRaisesRegex(ValueError, "skill_id path component"):
            self.generate(self.conn, "p")

if __name__ == "__main__":
    unittest.main()
