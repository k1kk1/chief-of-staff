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
        expected_line_11 = ("- 既存の変更を保護し、同じファイルの同時編集を避ける。"
                            "破壊的操作・外部公開・課金・データ消去などの不可逆な操作は利用者の事前承認を得る。")
        priority = ("作業場所の固有（`<COS_WORKSPACE>/projects/<slug>/AGENTS.cos.md`） > "
                    "リポジトリの固有（`<project_root>/AGENTS.cos.md`） > "
                    "共通（`<COS_WORKSPACE>/AGENTS.cos.md`）")
        for scope in ("global", "project"):
            text = (SOURCE / f"AGENTS.{scope}.md").read_text(encoding="utf-8")
            lines = text.splitlines()
            with self.subTest(scope=scope):
                self.assertEqual(len(lines), 11)
                self.assertEqual(lines[10], expected_line_11)
                self.assertIn(priority, text)
                self.assertIn("`cos knowledge list` / `cos knowledge search`", text)
                self.assertIn("`cos knowledge revoke`", text)
                self.assertIn("<COS_WORKSPACE>/local/", text)
                for tool_name in ("memory_view", "memory_logs", "memory_search",
                                  "memory_zoom", "memory_date", "memory_origin"):
                    self.assertIn(tool_name, text)
        cos_text = (SOURCE / "AGENTS.cos.md").read_text(encoding="utf-8")
        self.assertIn(priority, cos_text)


if __name__ == "__main__":
    unittest.main()
