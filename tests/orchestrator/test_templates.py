"""The public template is a standalone copy of the packaged home files."""

import os
import shutil
import subprocess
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


class MigrationSkillTests(unittest.TestCase):
    def test_migration_skill_exists_where_the_docs_point(self):
        skill = ROOT / "skills" / "cos-rules-migration" / "SKILL.md"
        text = skill.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("---\nname: cos-rules-migration\n"))
        for must in ("絶対にコピーしない", "ln -sfn", "cos status", "ls -l", "backups/rules-migration-",
                     "本ファイルは編集不可の製品ルール", "AGENTS.cos.md"):
            self.assertIn(must, text)
        for doc in ("docs/requirements.md", "docs/orchestrator/cos-orchestrator-setup.md"):
            with self.subTest(doc=doc):
                self.assertIn("skills/cos-rules-migration/SKILL.md", (ROOT / doc).read_text(encoding="utf-8"))


def manual_link_script() -> str:
    """The shell block of the migration skill's §5 B, exactly as an agent would run it."""
    text = (ROOT / "skills" / "cos-rules-migration" / "SKILL.md").read_text(encoding="utf-8")
    section = text.split("### B.", 1)[1]
    return section.split("```sh\n", 1)[1].split("```", 1)[0]


class ManualLinkScriptTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / ".cos"  # distinct names: macOS file systems ignore case
        self.workspace = self.root / "workspace"
        self.home.mkdir()
        for name in ("AGENTS.global.md", "AGENTS.project.md", "AGENTS.common.md"):
            (self.home / name).write_bytes((SOURCE / name).read_bytes())
        self.project = self.workspace / "projects" / "alpha"
        self.project.mkdir(parents=True)
        (self.project / "project.md").write_text("# Alpha\n", encoding="utf-8")
        (self.workspace / "AGENTS.global.md").write_bytes((SOURCE / "AGENTS.global.md").read_bytes())

    def run_script(self, shell: str):
        env = {**os.environ, "COS_HOME": str(self.home), "COS_WORKSPACE": str(self.workspace)}
        return subprocess.run([shell, "-c", manual_link_script()], env=env, text=True, capture_output=True)

    def shells(self):
        return [shell for shell in ("bash", "zsh", "sh") if shutil.which(shell)]

    def test_edited_file_survives_an_existing_backup(self):
        for shell in self.shells():
            with self.subTest(shell=shell):
                edited = self.project / "AGENTS.common.md"
                for leftover in self.project.glob("AGENTS.*.md*"):
                    leftover.unlink()
                edited.write_text("# owner edit\n", encoding="utf-8")
                (self.project / "AGENTS.common.md.bak").write_text("# earlier backup\n", encoding="utf-8")
                done = self.run_script(shell)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                self.assertTrue(edited.is_symlink())
                self.assertEqual(os.readlink(edited), str(self.home / "AGENTS.common.md"))
                self.assertEqual((self.project / "AGENTS.common.md.bak").read_text(encoding="utf-8"), "# earlier backup\n")
                self.assertEqual((self.project / "AGENTS.common.md.bak.2").read_text(encoding="utf-8"), "# owner edit\n")
                for name in ("AGENTS.project.md",):
                    self.assertEqual(os.readlink(self.project / name), str(self.home / name))
                self.assertEqual(os.readlink(self.workspace / "AGENTS.global.md"), str(self.home / "AGENTS.global.md"))
                again = self.run_script(shell)
                self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
                self.assertFalse((self.project / "AGENTS.common.md.bak.3").exists())

    def test_backup_failure_stops_before_linking(self):
        edited = self.project / "AGENTS.common.md"
        edited.write_text("# owner edit\n", encoding="utf-8")
        # Every backup name is taken, so no backup can be made.
        (self.project / "AGENTS.common.md.bak").write_text("b1", encoding="utf-8")
        for number in range(2, 101):
            (self.project / f"AGENTS.common.md.bak.{number}").write_text("bN", encoding="utf-8")
        done = self.run_script("bash")
        self.assertNotEqual(done.returncode, 0)
        self.assertFalse(edited.is_symlink())
        self.assertEqual(edited.read_text(encoding="utf-8"), "# owner edit\n")

    def test_symlinked_project_workspace_is_not_written(self):
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "project.md").write_text("# Beta\n", encoding="utf-8")
        (self.workspace / "projects" / "beta").symlink_to(outside)
        done = self.run_script("bash")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("シンボリックリンク", done.stdout)
        self.assertEqual(sorted(p.name for p in outside.iterdir()), ["project.md"])
