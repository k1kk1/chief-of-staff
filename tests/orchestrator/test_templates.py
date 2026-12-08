"""The public template is a standalone copy of the packaged home files."""

import shutil
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "src" / "cos_orchestrator" / "home"
TEMPLATE = ROOT / "template"
PRODUCT = ("global", "project", "common")


class TemplateCopyTests(unittest.TestCase):
    def test_standalone_copy_matches_packaged_source(self):
        expected = {Path("AGENTS.md")} | {Path(f"AGENTS.{scope}.md") for scope in PRODUCT}
        entries = list(TEMPLATE.rglob("*"))
        self.assertFalse([p for p in entries if p.is_symlink()])
        self.assertFalse([p for p in entries if p.name.startswith(".")])
        self.assertEqual({p.relative_to(TEMPLATE) for p in entries if p.is_file()}, expected)

        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "template"
            shutil.copytree(TEMPLATE, copy, symlinks=True)
            for relative in expected:
                with self.subTest(path=str(relative)):
                    original = SOURCE / relative
                    self.assertEqual((copy / relative).read_bytes(), original.read_bytes())

    def test_product_rule_invariants(self):
        for scope in PRODUCT:
            text = (SOURCE / f"AGENTS.{scope}.md").read_text(encoding="utf-8")
            with self.subTest(scope=scope):
                self.assertLessEqual(len(text.splitlines()), 10)
                self.assertIn("編集不可", text)
                self.assertIn("シンボリックリンク", text)
                self.assertIn("~/.cos", text)
                self.assertNotIn("AGENTS.cos.md", text)
        global_text = (SOURCE / "AGENTS.global.md").read_text(encoding="utf-8")
        project_text = (SOURCE / "AGENTS.project.md").read_text(encoding="utf-8")
        common_text = (SOURCE / "AGENTS.common.md").read_text(encoding="utf-8")
        self.assertIn("AGENTS.md", global_text)
        self.assertIn("cos_memory.chat.scope_mcp --scope full", global_text)
        self.assertIn("AGENTS.common.md", project_text)
        self.assertIn("AGENTS.md", project_text)
        self.assertIn("cos_memory.chat.scope_mcp --scope project --project <slug>", project_text)
        self.assertIn("memory_*", common_text)
        self.assertIn("cos --help", common_text)
        self.assertIn("仕様書", common_text)

    def test_user_rule_seed_invariants(self):
        text = (SOURCE / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("編集可", text)
        self.assertIn("AGENTS.global.md", text)
        self.assertIn("AGENTS.project.md", text)
        self.assertNotIn("AGENTS.cos.md", text)


if __name__ == "__main__":
    unittest.main()
