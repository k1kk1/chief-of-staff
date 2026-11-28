"""The Pi delegation entry carries a four-part brief and an optional style from $COS_HOME/local."""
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
STYLE_SKILLS = {"development": "pi-management-dev", "review": "pi-review", "research": "pi-research"}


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

        self.local = directory / "cos" / "local"
        self.repo = directory / "repo"
        self.repo.mkdir()
        for skill in STYLE_SKILLS.values():
            self.write_project_skill(skill)
        for style, skill in STYLE_SKILLS.items():
            self.write_style(style, f"---\npi_skill: {skill}\n---\n# {style}\n")
        self.write_skill("task-brief")
        self.env["TEST_REPO"] = str(self.repo)

    def write_project_skill(self, skill):
        path = self.repo / ".pi" / "skills" / skill / "SKILL.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"# {skill}\n", encoding="utf-8")
        return path

    def write_style(self, style, text):
        path = self.local / "styles" / f"{style}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def write_skill(self, skill):
        path = self.local / "skills" / skill / "SKILL.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"# {skill}\n", encoding="utf-8")
        return path

    def launch(self, *args):
        code = ("import os; from pathlib import Path; import cos_orchestrator.delegate as d; "
                "d.ROOT=Path(os.environ['TEST_REPO']); from cos_orchestrator.pi_delegate import main; "
                "raise SystemExit(main())")
        return subprocess.run([sys.executable, "-c", code, *args], cwd=ROOT,
                              env={**self.env, "PYTHONPATH": str(SRC)}, text=True, capture_output=True)

    def brief(self, style=None):
        return (*(("--style", style) if style else ()), "--goal", "対象の結果", "--context", "仕様と差分",
                "--constraints", "既存変更を保全", "--done-when", "結果と検証を報告")

    def prompt(self):
        argv = json.loads(self.capture.read_text(encoding="utf-8"))
        return argv[argv.index("--prompt") + 1]

    def test_each_local_style_starts_pi_with_its_repository_skill_and_four_part_brief(self):
        for style, skill in STYLE_SKILLS.items():
            with self.subTest(style=style):
                result = self.launch(*self.brief(style))
                self.assertEqual(result.returncode, 0, result.stderr)
                argv = json.loads(self.capture.read_text(encoding="utf-8"))
                self.assertEqual(argv[:4], ["agent", "launch", "--agent", "pi"])
                self.assertIn("--worktree", argv)
                prompt = self.prompt()
                self.assertTrue(prompt.startswith(f"/skill:{skill}\n"), prompt)  # this repo has .pi/skills
                for field in ("Goal", "Context", "Constraints", "Done when"):
                    self.assertIn(f'"{field}"', prompt)
                self.assertIn(str(self.local / "styles" / f"{style}.md"), prompt)
                self.assertIn(str(self.local / "skills" / "task-brief" / "SKILL.md"), prompt)
                self.assertIn("tests/memory/test_cli.py", prompt)  # captured dirty baseline

    def test_without_style_or_local_rules_the_prompt_is_brief_and_git_state_only(self):
        shutil.rmtree(self.local)
        result = self.launch(*self.brief())
        self.assertEqual(result.returncode, 0, result.stderr)
        prompt = self.prompt()
        self.assertTrue(prompt.startswith("以下の4要素を着手前に照合し"), prompt)
        self.assertNotIn("スタイル：", prompt)
        self.assertNotIn("task-brief", prompt)
        self.assertIn('"Done when": "結果と検証を報告"', prompt)
        self.assertIn("tests/memory/test_cli.py", prompt)

    def test_style_can_select_any_existing_project_skill(self):
        self.write_style("review", "---\npi_skill: aidd-dev-pi\n---\n")
        self.write_project_skill("aidd-dev-pi")
        self.assertEqual(self.launch(*self.brief("review")).returncode, 0)
        self.assertTrue(self.prompt().startswith("/skill:aidd-dev-pi\n"))

    def test_style_skill_found_only_locally_is_given_as_a_path(self):
        self.write_style("review", "---\npi_skill: alternate-review\n---\n# レビュー\n")
        skill = self.write_skill("alternate-review")
        (self.repo / ".pi" / "skills" / "alternate-review").mkdir(parents=True)
        result = self.launch(*self.brief("review"))
        self.assertEqual(result.returncode, 0, result.stderr)
        prompt = self.prompt()
        self.assertFalse(prompt.startswith("/skill:"), prompt)
        self.assertIn(f"作業の手順：{skill}", prompt)

    def test_style_without_front_matter_needs_no_skill(self):
        self.write_style("plain", "# 手順だけのスタイル\n")
        self.assertEqual(self.launch(*self.brief("plain")).returncode, 0)
        self.assertIn(str(self.local / "styles" / "plain.md"), self.prompt())
        self.assertNotIn("作業の手順", self.prompt())

    def test_agent_independent_style_source_has_no_pi_skill_dependency(self):
        source = ROOT / "config" / "orchestrator" / "styles" / "research.md"
        self.write_style("research", source.read_text(encoding="utf-8"))
        shutil.rmtree(self.repo / ".pi", ignore_errors=True)
        result = self.launch(*self.brief("research"))
        self.assertEqual(result.returncode, 0, result.stderr)
        prompt = self.prompt()
        self.assertIn(str(self.local / "styles" / "research.md"), prompt)
        self.assertNotIn("/skill:", prompt)
        self.assertNotIn("作業の手順", prompt)

    def test_missing_or_blank_brief_does_not_start_orca(self):
        for args in (("--style", "review", "--goal", "look"),
                     ("--style", "research", "--goal", " ", "--context", "c",
                      "--constraints", "x", "--done-when", "d")):
            with self.subTest(args=args):
                result = self.launch(*args)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(self.capture.exists())

    def test_unknown_or_invalid_style_does_not_start_orca(self):
        for style in ("other", "../styles/review"):
            with self.subTest(style=style):
                self.assertNotEqual(self.launch(*self.brief(style)).returncode, 0)
                self.assertFalse(self.capture.exists())

    def test_missing_pi_skill_does_not_start_orca(self):
        self.write_style("review", "---\npi_skill: absent\n---\n")
        self.assertNotEqual(self.launch(*self.brief("review")).returncode, 0)
        self.assertFalse(self.capture.exists())

    def test_invalid_pi_skill_name_does_not_start_orca(self):
        self.write_style("review", "---\npi_skill: ../../outside\n---\n")
        self.assertNotEqual(self.launch(*self.brief("review")).returncode, 0)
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
