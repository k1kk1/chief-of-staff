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
        source_files = {p.relative_to(SOURCE) for p in SOURCE.rglob("*") if p.is_file()}
        expected = source_files | {Path("hermes.md")}
        entries = list(TEMPLATE.rglob("*"))
        self.assertFalse([p for p in entries if p.is_symlink()])
        self.assertFalse([p for p in entries if p.name.startswith(".")])
        self.assertEqual({p.relative_to(TEMPLATE) for p in entries if p.is_file()}, expected)

        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "template"
            shutil.copytree(TEMPLATE, copy, symlinks=True)
            for relative in expected:
                with self.subTest(path=str(relative)):
                    original = SOURCE / ("AGENTS.md" if relative == Path("hermes.md") else relative)
                    self.assertEqual((copy / relative).read_bytes(), original.read_bytes())


if __name__ == "__main__":
    unittest.main()
