"""The Hermes-to-Pi launcher selects one style and carries a four-part brief."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
LAUNCHER = SRC / "cos_orchestrator" / "pi_delegate.py"


class PiDelegationTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        directory = Path(temp.name)
        self.directory = directory
        self.capture = directory / "argv.json"
        orca = directory / "orca"
        orca.write_text(
            f"#!{sys.executable}\n"
            "import json, os, sys\n"
            "from pathlib import Path\n"
            "Path(os.environ['ORCA_CAPTURE']).write_text(json.dumps(sys.argv[1:]))\n"
            "print('synthetic launch')\n",
            encoding="utf-8",
        )
        orca.chmod(0o755)
        git = directory / "git"
        git.write_text(
            f"#!{sys.executable}\n"
            "import sys\n"
            "assert sys.argv[1:] == ['status', '--short', '--untracked-files=all']\n"
            "print(' M tests/memory/test_cli.py')\n",
            encoding="utf-8",
        )
        git.chmod(0o755)
        self.env = {**os.environ, "PATH": f"{directory}:{os.environ['PATH']}",
                    "ORCA_CAPTURE": str(self.capture), "COS_HOME": str(directory / "cos")}

    def launch(self, *args, src=SRC):
        return subprocess.run([sys.executable, "-m", "cos_orchestrator.pi_delegate", *args],
                              cwd=ROOT, env={**self.env, "PYTHONPATH": str(src)}, text=True, capture_output=True)

    def isolated_launcher(self, style_text, skill: str | None = "alternate-review"):
        root = self.directory / "isolated"
        package = root / "src" / "cos_orchestrator"
        package.mkdir(parents=True)
        for module in LAUNCHER.parent.glob("*.py"):
            (package / module.name).write_bytes(module.read_bytes())
        shutil.copytree(SRC / "cos_command", root / "src" / "cos_command",
                        ignore=shutil.ignore_patterns("__pycache__"))  # config imports cos_command.functions
        style = root / ".hermes" / "styles" / "review.md"
        style.parent.mkdir(parents=True)
        style.write_text(style_text, encoding="utf-8")
        if skill:
            skill_file = root / ".pi" / "skills" / skill / "SKILL.md"
            skill_file.parent.mkdir(parents=True)
            skill_file.write_text("# Review\n", encoding="utf-8")
        return root / "src"

    def brief(self, style):
        return ("--style", style, "--goal", "対象の結果", "--context", "仕様と差分",
                "--constraints", "既存変更を保全", "--done-when", "結果と検証を報告")

    def test_each_style_starts_pi_with_its_own_skill_and_four_part_brief(self):
        skills = {"development": "pi-management-dev", "review": "pi-review",
                  "research": "pi-research"}
        for style, skill in skills.items():
            with self.subTest(style=style):
                result = self.launch(*self.brief(style))
                self.assertEqual(result.returncode, 0, result.stderr)
                argv = json.loads(self.capture.read_text(encoding="utf-8"))
                self.assertEqual(argv[:4], ["agent", "launch", "--agent", "pi"])
                self.assertIn("--worktree", argv)
                prompt = argv[argv.index("--prompt") + 1]
                self.assertTrue(prompt.startswith(f"/skill:{skill}\n"), prompt)
                for field in ("Goal", "Context", "Constraints", "Done when"):
                    self.assertIn(f'"{field}"', prompt)
                self.assertIn(f".hermes/styles/{style}.md", prompt)
                self.assertIn(".pi/skills/task-brief/SKILL.md", prompt)
                self.assertIn("tests/memory/test_cli.py", prompt)  # captured dirty baseline

    def test_style_can_select_any_existing_project_skill(self):
        launcher = self.isolated_launcher("---\npi_skill: aidd-dev-pi\n---\n", skill="aidd-dev-pi")
        result = self.launch(*self.brief("review"), src=launcher)
        self.assertEqual(result.returncode, 0, result.stderr)
        argv = json.loads(self.capture.read_text(encoding="utf-8"))
        self.assertTrue(argv[argv.index("--prompt") + 1].startswith("/skill:aidd-dev-pi\n"))

    def test_missing_or_blank_brief_does_not_start_orca(self):
        for args in (("--style", "review", "--goal", "look"),
                     ("--style", "research", "--goal", " ", "--context", "c",
                      "--constraints", "x", "--done-when", "d")):
            with self.subTest(args=args):
                result = self.launch(*args)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(self.capture.exists())

    def test_unknown_style_does_not_fall_back_to_development(self):
        result = self.launch(*self.brief("other"))
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.capture.exists())

    def test_style_metadata_selects_the_pi_skill(self):
        launcher = self.isolated_launcher(
            "---\npi_skill: alternate-review\n---\n# レビュー\n")
        result = self.launch(*self.brief("review"), src=launcher)
        self.assertEqual(result.returncode, 0, result.stderr)
        argv = json.loads(self.capture.read_text(encoding="utf-8"))
        prompt = argv[argv.index("--prompt") + 1]
        self.assertTrue(prompt.startswith("/skill:alternate-review\n"), prompt)
        self.assertIn(".hermes/styles/review.md", prompt)

    def test_missing_style_does_not_start_orca(self):
        launcher = self.isolated_launcher("---\npi_skill: alternate-review\n---\n")
        (launcher.parent / ".hermes" / "styles" / "review.md").unlink()
        result = self.launch(*self.brief("review"), src=launcher)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.capture.exists())

    def test_missing_pi_skill_does_not_start_orca(self):
        launcher = self.isolated_launcher("---\npi_skill: absent\n---\n", skill=None)
        result = self.launch(*self.brief("review"), src=launcher)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.capture.exists())

    def test_invalid_pi_skill_name_does_not_start_orca(self):
        launcher = self.isolated_launcher("---\npi_skill: ../../outside\n---\n", skill=None)
        result = self.launch(*self.brief("review"), src=launcher)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.capture.exists())

    def test_multiline_brief_is_passed_as_one_argument_without_shell_expansion(self):
        result = self.launch("--style", "research", "--goal", "A\nB; $(touch /tmp/no)",
                             "--context", "C", "--constraints", "D", "--done-when", "E")
        self.assertEqual(result.returncode, 0, result.stderr)
        argv = json.loads(self.capture.read_text(encoding="utf-8"))
        prompt = argv[argv.index("--prompt") + 1]
        self.assertIn("A\\nB; $(touch /tmp/no)", prompt)
        self.assertNotIn("A\nB;", prompt)


if __name__ == "__main__":
    unittest.main()
