"""The public template is a standalone copy of the packaged home files."""

import shutil
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "src" / "cos_orchestrator" / "home"
TEMPLATE = ROOT / "template"


class TemplateCopyTests(unittest.TestCase):
    def test_standalone_copy_matches_packaged_source(self):
        expected = {Path(f"AGENTS.{scope}.md") for scope in ("global", "project", "cos")}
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

    def test_product_and_personal_rule_invariants(self):
        expected_last_line = ("- 既存の変更を保護し、同じファイルの同時編集を避ける。"
                              "破壊的操作・外部公開・課金・データ消去などの不可逆な操作は利用者の事前承認を得る。")
        priority = "作業場所の固有 > リポジトリの固有 > 共通"
        forbidden_subcommands = (
            "cos knowledge list",
            "cos knowledge search",
            "cos knowledge revoke",
            "memory_view",
            "memory_logs",
            "memory_search",
            "memory_zoom",
            "memory_date",
            "memory_origin",
        )
        expected_refs = {
            "global": (
                "./AGENTS.cos.md",
                "./projects/<slug>/project.md",
                "./projects/<slug>/AGENTS.cos.md",
                "<project_root>/AGENTS.cos.md",
                "./tasks/",
                "./local/",
            ),
            "project": (
                "./project.md",
                "../../AGENTS.cos.md",
                "./AGENTS.cos.md",
                "<project_root>/AGENTS.cos.md",
                "../../tasks/",
                "../../local/",
            ),
        }
        for scope in ("global", "project"):
            text = (SOURCE / f"AGENTS.{scope}.md").read_text(encoding="utf-8")
            lines = text.splitlines()
            with self.subTest(scope=scope):
                self.assertLessEqual(len(lines), 15)
                self.assertEqual(lines[-1], expected_last_line)
                self.assertNotIn("秘密情報", lines[-1])
                self.assertIn(priority, text)
                self.assertIn("cos --help", text)
                self.assertIn("仕様書", text)
                self.assertIn("memory_*", text)
                self.assertIn("必ず読む", text)
                self.assertIn("AGENTS.md", text)
                self.assertIn("CLAUDE.md", text)
                self.assertIn("断定しない", text)
                self.assertIn("オーナー指示", text)
                for ref in expected_refs[scope]:
                    self.assertIn(ref, text)
                for forbidden in forbidden_subcommands:
                    self.assertNotIn(forbidden, text)

        cos_text = (SOURCE / "AGENTS.cos.md").read_text(encoding="utf-8")
        cos_lines = cos_text.splitlines()
        self.assertLessEqual(len(cos_lines), 10)
        self.assertIn("AGENTS.md", cos_text)
        self.assertIn("同じルート", cos_text)
        for forbidden in forbidden_subcommands:
            self.assertNotIn(forbidden, cos_text)


if __name__ == "__main__":
    unittest.main()
