from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from cos_memory.skill_delivery import setup, synchronize


class SkillDeliveryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.managed = self.root / "managed"
        self.managed.mkdir()
        self.project = (self.root / "project").resolve()
        self.project.mkdir()
        self.base = self.managed / "project-a"
        releases = self.base / "releases"
        releases.mkdir(parents=True)
        self.current = self.base / "current"
        release = releases / "r1"
        (release / "skills" / "skill-a").mkdir(parents=True)
        (release / "skills" / "skill-a" / "SKILL.md").write_text("first")
        self.current.symlink_to("releases/r1", target_is_directory=True)

    def test_explicit_setup_links_codex_and_claude_to_managed_current(self):
        links = setup(self.project, self.current)
        self.assertEqual(len(links), 2)
        for consumer in (".agents/skills", ".claude/skills"):
            link = self.project / consumer / "skill-a"
            self.assertTrue(link.is_symlink())
            self.assertEqual((link / "SKILL.md").read_text(), "first")
        with self.assertRaises(FileExistsError):
            setup(self.project, self.current)
        self.assertEqual((self.project / ".agents/skills/skill-a/SKILL.md").read_text(), "first")

    def test_synchronize_adds_new_and_removes_only_managed_revoked_links(self):
        setup(self.project, self.current)
        codex = self.project / ".agents/skills"
        (codex / "user-skill").mkdir()
        release2 = self.base / "releases" / "r2"
        (release2 / "skills" / "skill-b").mkdir(parents=True)
        (release2 / "skills" / "skill-b" / "SKILL.md").write_text("second")
        temporary = self.base / ".current-new"
        temporary.symlink_to("releases/r2", target_is_directory=True)
        temporary.replace(self.current)

        changed = synchronize(self.project, self.current)
        self.assertIn(codex / "skill-a", changed)
        self.assertIn(codex / "skill-b", changed)
        self.assertFalse((codex / "skill-a").is_symlink())
        self.assertEqual((codex / "skill-b/SKILL.md").read_text(), "second")
        self.assertTrue((codex / "user-skill").is_dir())

    def test_setup_does_not_overwrite_existing_skill_or_skill_directory(self):
        agents = self.project / ".agents/skills"
        agents.mkdir(parents=True)
        existing = agents / "skill-a"
        existing.write_text("user-owned")
        with self.assertRaises(FileExistsError):
            setup(self.project, self.current, consumers=("codex",))
        self.assertEqual(existing.read_text(), "user-owned")


if __name__ == "__main__":
    unittest.main()
