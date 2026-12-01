from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cos_command import dispatcher


class SetupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, {"HOME": str(self.root), "COS_HOME": str(self.root / "cos"),
                                      "COS_MEMORY_HOME": str(self.root / "mem")})
        env.start()
        self.addCleanup(env.stop)
        # never ask a real Orca which agents exist
        probe = patch("cos_orchestrator.setup.installed_agents", return_value=["pi"])  # Orca's default first
        probe.start()
        self.addCleanup(probe.stop)
        self.config = self.root / "cos" / "config.toml"
        self.db = self.root / "mem" / "companion.sqlite3"

    def run_setup(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = dispatcher.main(["setup", "--yes", *args])
        return code, out.getvalue(), err.getvalue()

    def test_recommended_rules_are_placed_without_replacing_existing_files_and_packaged(self):
        import fnmatch
        import tomllib
        from cos_orchestrator import projects

        self.assertEqual(self.run_setup()[0], 0)
        home = self.root / "cos"
        recommended = home / "RECOMMENDED.md"
        local = home / "AGENTS.cos.md"
        rules = (home / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("Done when", local.read_text(encoding="utf-8"))
        self.assertFalse(recommended.exists())
        for name in ("AGENTS.global.md", "AGENTS.project.md"):
            self.assertTrue((home / name).is_file())
        for name in ("memory_logs", "memory_search", "memory_zoom", "memory_origin", "AGENTS.cos.md"):
            self.assertIn(name, rules)
        for phrase in ("既存の変更を保護", "同時編集を避ける", "事前承認"):
            self.assertIn(phrase, rules)
        self.assertNotIn("~/.cos/", rules + local.read_text(encoding="utf-8"))
        self.assertNotIn("cos delegate", rules + local.read_text(encoding="utf-8"))
        project = tomllib.loads((Path(__file__).resolve().parents[2] / "pyproject.toml").read_text())
        patterns = project["tool"]["setuptools"]["package-data"]["cos_orchestrator"]
        for name in ("RECOMMENDED.md", "AGENTS.global.md", "AGENTS.project.md", "AGENTS.cos.template.md"):
            self.assertTrue(any(fnmatch.fnmatch(f"home/{name}", p) for p in patterns))
        recommended.write_text("personal recommendation", encoding="utf-8")
        (home / "AGENTS.cos.md").write_text("personal rules", encoding="utf-8")
        self.assertEqual(self.run_setup()[0], 0)
        self.assertEqual(recommended.read_text(), "personal recommendation")
        self.assertEqual((home / "AGENTS.cos.md").read_text(), "personal rules")
        recommended.unlink()
        self.assertEqual(self.run_setup()[0], 0)
        self.assertFalse(recommended.exists())
        self.assertEqual((home / "AGENTS.md").read_text(), rules)
        self.assertEqual((home / "AGENTS.cos.md").read_text(), "personal rules")
        existing = self.root / "existing"
        existing.mkdir()
        (existing / "AGENTS.md").write_text("existing rules")
        (existing / "AGENTS.cos.md").write_text("local rules")
        with patch.dict(os.environ, {"COS_HOME": str(existing)}):
            self.assertEqual(self.run_setup()[0], 0)
        self.assertEqual((existing / "AGENTS.md").read_text(), "existing rules")
        self.assertEqual((existing / "AGENTS.cos.md").read_text(), "local rules")
        self.assertFalse((existing / "RECOMMENDED.md").exists())
        self.assertTrue((existing / "AGENTS.global.md").is_file())
        self.assertTrue((existing / "AGENTS.project.md").is_file())

    def test_existing_empty_and_broken_links_are_preserved(self):
        from cos_orchestrator import projects
        home = self.root / "old"
        home.mkdir()
        (home / "AGENTS.cos.md").write_text("")
        (home / "AGENTS.local.md").write_text("legacy personal rules")
        (home / "AGENTS.global.md").symlink_to("missing")
        (home / "AGENTS.project.md").write_text("custom")
        projects.place_rules(home, new_home=True)
        self.assertEqual((home / "AGENTS.cos.md").read_text(), "")
        self.assertEqual((home / "AGENTS.local.md").read_text(), "legacy personal rules")
        self.assertTrue((home / "AGENTS.global.md").is_symlink())
        self.assertEqual((home / "AGENTS.project.md").read_text(), "custom")
        for name in ("AGENTS.global.md", "AGENTS.project.md"):
            copy = Path(__file__).resolve().parents[2] / "template" / name
            self.assertFalse(copy.is_symlink())
            self.assertEqual(copy.read_bytes(), (projects.HOME_TEMPLATE / name).read_bytes())

    def test_symlinked_cos_home_setup_keeps_rules_and_supplies_recommendations(self):
        from cos_orchestrator import projects

        repo = self.root / "checkout"
        templates = repo / "src" / "cos_orchestrator" / "home"
        templates.mkdir(parents=True)
        for name in ("AGENTS.md", "RECOMMENDED.md"):
            (templates / name).write_bytes((projects.HOME_TEMPLATE / name).read_bytes())
        cos = repo / ".cos"
        cos.mkdir()
        (cos / "AGENTS.md").symlink_to("../src/cos_orchestrator/home/AGENTS.md")
        (cos / "RECOMMENDED.md").symlink_to("../src/cos_orchestrator/home/RECOMMENDED.md")
        (cos / "AGENTS.local.md").write_text("legacy personal rules")
        before = (templates / "AGENTS.md").read_bytes()
        linked_home = self.root / "linked-cos"
        linked_home.symlink_to(cos, target_is_directory=True)
        with patch.dict(os.environ, {"COS_HOME": str(linked_home)}):
            self.assertEqual(self.run_setup()[0], 0)
        self.assertTrue((cos / "AGENTS.md").is_symlink())
        self.assertTrue((cos / "RECOMMENDED.md").is_symlink())
        self.assertEqual((templates / "AGENTS.md").read_bytes(), before)
        self.assertFalse((cos / "AGENTS.cos.md").exists())
        self.assertEqual((cos / "AGENTS.local.md").read_text(), "legacy personal rules")
        self.assertIn("Done when", (cos / "RECOMMENDED.md").read_text())
        from cos_orchestrator import start
        prompt = start.target(linked_home, None, {}, env=dict(os.environ), print_mode=True)[2]
        old_paths = [str(linked_home / name) for name in ("RECOMMENDED.md", "AGENTS.local.md", "AGENTS.cos.md")]
        self.assertEqual(sorted(old_paths, key=prompt.index), old_paths)
        (cos / "AGENTS.cos.md").write_text("new personal rules")
        prompt = start.target(linked_home, None, {}, env=dict(os.environ), print_mode=True)[2]
        self.assertEqual(sorted(old_paths, key=prompt.index), old_paths)
        self.assertEqual((cos / "AGENTS.local.md").read_text(), "legacy personal rules")
        source_copy = Path(__file__).resolve().parents[2] / "template" / "RECOMMENDED.md"
        self.assertFalse(source_copy.is_symlink())
        self.assertEqual(source_copy.read_bytes(), (projects.HOME_TEMPLATE / "RECOMMENDED.md").read_bytes())

    def test_root_gitignore_protects_cos_data_without_nested_gitignore(self):
        repo = self.root / "ignore-test"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        original = Path(__file__).resolve().parents[2] / ".gitignore"
        (repo / ".gitignore").write_bytes(original.read_bytes())
        for name in (".gitignore", "project.toml", "projects/p.md", "config.toml",
                     "AGENTS.local.md", "AGENTS.cos.md", "local/skill.md", "state/data",
                     "nested/config.toml"):
            subprocess.run(["git", "-C", str(repo), "check-ignore", "-q", f".cos/{name}"], check=True)

    def test_template_files_are_visible_and_standalone(self):
        template = Path(__file__).resolve().parents[2] / "template"
        rules = (template / "AGENTS.md").read_bytes()
        self.assertEqual((template / "hermes.md").read_bytes(), rules)
        self.assertEqual((Path(__file__).resolve().parents[2] / "src/cos_orchestrator/home/AGENTS.md").read_bytes(), rules)
        self.assertIn("登録ルート基準の相対パス", rules.decode("utf-8"))
        for path in template.rglob("*"):
            self.assertFalse(path.name.startswith("."), path)
            self.assertFalse(path.is_symlink(), path)

    def test_fresh_setup_creates_both_and_rerun_changes_nothing(self):
        code, _, _ = self.run_setup()
        self.assertEqual(code, 0)
        self.assertTrue(self.config.is_file() and self.db.is_file())
        before = (self.config.read_bytes(), (self.root / "mem" / "config.toml").read_bytes(),
                  (self.root / "mem" / "redact.key").read_bytes())
        code, out, _ = self.run_setup()
        self.assertEqual(code, 0)
        self.assertIn("config kept", out)
        self.assertEqual(before, (self.config.read_bytes(), (self.root / "mem" / "config.toml").read_bytes(),
                                  (self.root / "mem" / "redact.key").read_bytes()))

    def test_hook_install_is_opt_in_from_setup(self):
        code, out, err = self.run_setup("--hook-agent", "pi")
        self.assertEqual(code, 0, err)
        settings = self.root / ".pi/agent/settings.json"
        data = json.loads(settings.read_text())
        self.assertEqual(len(data["extensions"]), 1)
        self.assertTrue(data["extensions"][0].endswith("cos-memory.ts"))
        self.assertIn("hook install: agent=pi", out)
        # A normal setup run does not install or rewrite any hook configuration.
        before = settings.read_bytes()
        self.assertEqual(self.run_setup()[0], 0)
        self.assertEqual(settings.read_bytes(), before)

    def test_setup_selects_new_claude_hook_without_replacing_legacy_project_file(self):
        legacy = self.root / ".claude/settings.local.json"
        legacy.parent.mkdir(parents=True)
        legacy.write_text('{"hooks":{"SessionStart":[]},"permissions":{"allow":["keep"]}}')
        code, out, err = self.run_setup("--hook-agent", "claude")
        self.assertEqual(code, 0, err)
        self.assertTrue((self.root / ".claude/settings.json").is_file())
        self.assertEqual(json.loads(legacy.read_text()), {
            "hooks": {"SessionStart": []}, "permissions": {"allow": ["keep"]}})
        self.assertIn("hook install: agent=claude", out)

    def test_codex_hook_is_rejected_before_setup_changes(self):
        code, _, err = self.run_setup("--hook-agent", "codex")
        self.assertEqual(code, 2)
        self.assertIn("unsupported", err)
        self.assertFalse(self.config.exists())
        self.assertFalse(self.db.exists())

    def test_existing_config_is_not_replaced(self):
        self.config.parent.mkdir(parents=True)
        self.config.write_text("# mine\n", encoding="utf-8")
        code, _, _ = self.run_setup("--agent", "claude")
        self.assertEqual(code, 0)
        self.assertEqual(self.config.read_text(encoding="utf-8"), "# mine\n")
        self.assertTrue(self.db.is_file())

    def test_force_is_not_accepted(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            dispatcher.main(["setup", "--force"])

    def test_memory_init_failure_names_stage_and_resumes(self):
        with patch("cos_memory.cli.main", return_value=2) as init:
            code, _, err = self.run_setup()
        init.assert_called_once_with(["init"])
        self.assertEqual(code, 2)
        self.assertIn("memory-init", err)
        self.assertTrue(self.config.is_file())  # finished stage is kept
        self.assertFalse(self.db.exists())
        text = self.config.read_bytes()
        code, out, _ = self.run_setup()  # resume
        self.assertEqual(code, 0)
        self.assertIn("config kept", out)
        self.assertEqual(text, self.config.read_bytes())
        self.assertTrue(self.db.is_file())

    def test_end_of_input_in_questions_stops_with_guidance(self):
        class EmptyTerminal(io.StringIO):
            def isatty(self):
                return True
        out, err = io.StringIO(), io.StringIO()
        with patch("sys.stdin", EmptyTerminal("")), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = dispatcher.main(["setup", "--agent", "pi"])
        self.assertEqual(code, 1)
        self.assertIn("入力が終わったため中断した", err.getvalue())
        self.assertNotIn("Traceback", err.getvalue())
        self.assertTrue(self.config.is_file())  # finished stages are kept

    def test_public_setup_default_home_permissions(self):
        import subprocess
        import sys
        fake_bin = self.root / "bin"
        fake_bin.mkdir()
        orca = fake_bin / "orca"
        orca.write_text('#!/bin/sh\nprintf \'%s\\n\' \'{"result":{"agents":[{"id":"pi","default":true}]}}\'\n')
        orca.chmod(0o700)
        env = {"PATH": f"{fake_bin}:/usr/bin:/bin", "HOME": str(self.root),
               "PYTHONPATH": str(Path(__file__).resolve().parents[2] / "src")}
        command = [sys.executable, "-m", "cos_command", "setup", "--yes"]
        result = subprocess.run(command, env=env, capture_output=True, text=True,
                                timeout=60, preexec_fn=lambda: os.umask(0o022))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        home = self.root / ".cos"
        self.assertEqual(home.stat().st_mode & 0o777, 0o700)
        self.assertTrue((home / "cos.sqlite3").is_file())

    def test_public_setup_keeps_existing_home_permissions(self):
        import subprocess
        import sys
        home = self.root / ".cos"
        home.mkdir(mode=0o755)
        home.chmod(0o755)
        env = {"PATH": "/usr/bin:/bin", "HOME": str(self.root),
               "PYTHONPATH": str(Path(__file__).resolve().parents[2] / "src")}
        result = subprocess.run([sys.executable, "-m", "cos_command", "setup", "--yes", "--agent", "pi"],
                                env=env, capture_output=True, text=True, timeout=60)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("memory-init", result.stderr)
        self.assertEqual(home.stat().st_mode & 0o777, 0o755)

    def test_stage_failure_is_the_last_line_when_output_is_piped(self):
        import subprocess
        import sys
        (self.root / "memfile").write_text("", encoding="utf-8")  # COS_MEMORY_HOME must be a directory
        env = {"PATH": "/usr/bin:/bin", "HOME": str(self.root), "COS_HOME": str(self.root / "cos"),
               "COS_MEMORY_HOME": str(self.root / "memfile"), "PYTHONPATH": str(Path(__file__).resolve().parents[2] / "src")}
        proc = subprocess.run([sys.executable, "-m", "cos_command", "setup", "--yes", "--agent", "pi"], env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=60)
        self.assertEqual(proc.returncode, 2)
        lines = proc.stdout.strip().splitlines()
        self.assertIn("stage 'memory-init' failed", lines[-1])
        self.assertLess(next(i for i, line in enumerate(lines) if line.startswith("wrote ")), len(lines) - 1)

    def test_config_failure_stops_before_memory_init(self):
        with patch("cos_orchestrator.setup.main", return_value=3), patch("cos_memory.cli.main") as init:
            code, _, err = self.run_setup()
        self.assertEqual(code, 3)
        self.assertIn("'config'", err)
        init.assert_not_called()

    def test_invalid_legacy_input_exits_nonzero_without_memory_init(self):
        with patch("cos_memory.cli.main") as init:
            code, _, err = self.run_setup("--effort", "high")  # effort without model
        self.assertNotEqual(code, 0)
        init.assert_not_called()
        self.assertFalse(self.config.exists())

    # COS-010: shared rules and the Memory side of project registration
    def memory_projects(self):
        from cos_orchestrator import projects
        return projects.memory_projects()

    def test_setup_places_shared_rules_and_keeps_existing_ones(self):
        home = self.root / "cos"
        home.mkdir()
        (home / "CLAUDE.md").write_text("mine\n", encoding="utf-8")
        code, _, _ = self.run_setup()
        self.assertEqual(code, 0)
        self.assertIn("COS オーケストレーター", (home / "AGENTS.md").read_text(encoding="utf-8"))
        self.assertTrue((home / "skills" / "cos-setup" / "SKILL.md").is_file())
        self.assertEqual(os.readlink(home / ".hermes.md"), "AGENTS.md")
        self.assertEqual((home / "CLAUDE.md").read_text(encoding="utf-8"), "mine\n")

    def test_register_adds_the_project_to_memory_once(self):
        repo = self.root / "work" / "alpha"
        repo.mkdir(parents=True)
        with patch("pathlib.Path.cwd", return_value=repo):
            code, out, _ = self.run_setup("--register")
            self.assertEqual(code, 0, out)
            self.assertTrue((self.root / "cos" / "projects" / "alpha.md").is_file())
            self.assertEqual(self.memory_projects(), [("alpha", (str(repo.resolve()),))])
            code, out, _ = self.run_setup("--register")
        self.assertEqual(code, 0)
        self.assertIn("already registered", out)
        self.assertEqual(self.memory_projects(), [("alpha", (str(repo.resolve()),))])  # no duplicate

    def test_existing_memory_entry_covering_the_root_is_kept(self):
        repo = self.root / "work" / "beta"
        repo.mkdir(parents=True)
        self.run_setup()
        memory_config = self.root / "mem" / "config.toml"
        with open(memory_config, "a", encoding="utf-8") as fh:
            fh.write(f'\n[[projects]]\nid = "mine"\npaths = ["{self.root / "work"}"]\nscope = "project"\n')
        before = memory_config.read_bytes()
        with patch("pathlib.Path.cwd", return_value=repo):
            code, out, _ = self.run_setup("--register")
        self.assertEqual(code, 0)
        self.assertIn("[[projects]] mine に登録済み", out)
        self.assertEqual(before, memory_config.read_bytes())


if __name__ == "__main__":
    unittest.main()
