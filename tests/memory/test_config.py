"""Tests for COS Memory config, COS_HOME / COS_MEMORY_HOME path separation, and auto-init."""
from __future__ import annotations

import os
import stat
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

import helpers
from cos_memory import config
from cos_memory.config import ConfigError


def parse(text: str):
    return config.parse_config(tomllib.loads(text))


MINIMAL = '[[projects]]\nid = "a"\npaths = ["/work/a"]\n'


class ValidationTest(unittest.TestCase):
    def test_minimal_config_defaults_and_conversation_settings(self):
        cfg = parse(MINIMAL)
        self.assertEqual(cfg.ingest.max_read_bytes, 8 * 1024 * 1024)
        self.assertEqual(cfg.ingest.max_line_bytes, 4 * 1024 * 1024)
        self.assertEqual(cfg.ingest.max_body_bytes, 4096)
        self.assertEqual(cfg.project_ids(), ("a",))
        self.assertEqual(cfg.enabled_kinds(), ("codex", "claude_code", "antigravity"))
        ag = cfg.source("antigravity")
        self.assertIsNotNone(ag)
        self.assertTrue(ag.enabled)
        self.assertTrue(ag.root.endswith(".gemini/antigravity-cli/brain"))
        self.assertEqual(ag.globs, ("*/.system_generated/logs/transcript.jsonl",))
        self.assertEqual(cfg.nice, 10)
        self.assertEqual(cfg.review.provider, "none")
        self.assertEqual(cfg.review.daily_token_budget, 200000)
        self.assertEqual(cfg.conversation.schedule_sync_limit, 5)
        cfg2 = parse(MINIMAL + "[conversation]\nschedule_sync_limit = 30\n")
        self.assertEqual(cfg2.conversation.schedule_sync_limit, 30)
        cfg_ag = parse(
            MINIMAL
            + '[sources.antigravity]\nenabled = false\nroot = "/tmp/ag-brain"\nglobs = ["custom/*.jsonl"]\n'
        )
        self.assertEqual(cfg_ag.enabled_kinds(), ("codex", "claude_code"))
        ag_off = cfg_ag.source("antigravity")
        self.assertFalse(ag_off.enabled)
        self.assertEqual(ag_off.root, "/tmp/ag-brain")
        self.assertEqual(ag_off.globs, ("custom/*.jsonl",))
        for bad in (0, -1, 1.5, '"30"', "true"):
            with self.assertRaises(ConfigError):
                parse(MINIMAL + f"[conversation]\nschedule_sync_limit = {bad}\n")

    def test_review_nice_and_project_validation(self):
        configured = parse(MINIMAL + '[general]\nnice = 0\n[review]\nprovider = "fake"\ndaily_token_budget = 17\n'
                           '[review.models]\nreview = "model-x"\n')
        self.assertEqual((configured.nice, configured.review.provider, configured.review.model("review")),
                         (0, "fake", "model-x"))
        for bad in ("", "[general]\ntimezone = 'UTC'\n", "projects = []\n",
                    '[[projects]]\nid = "a"\npaths = []\n',
                    '[[projects]]\nid = "a"\npaths = ["relative/dir"]\n',
                    '[[projects]]\nid = "a"\npaths = ["/x"]\n[[projects]]\nid = "a"\npaths = ["/y"]\n',
                    '[[projects]]\nid = "a"\npaths = ["/work/app/"]\n[[projects]]\nid = "b"\npaths = ["/work/other/../app"]\n',
                    '[[projects]]\nid = "a"\npaths = ["/x"]\nscope = "team"\n',
                    MINIMAL + "[ingest]\nmax_read_bytes = 1000\nmax_line_bytes = 2000\n",
                    MINIMAL + '[sources.cursor]\nenabled = true\n',
                    MINIMAL + '[sources.codex]\nglobs = ["/abs/*.jsonl"]\n',
                    MINIMAL + '[review]\nprovider = "openai"\n'):
            with self.subTest(bad=bad), self.assertRaises(ConfigError):
                parse(bad)

    def test_obsolete_herdr_section_is_rejected_without_rejecting_other_unparsed_sections(self):
        with self.assertRaises(ConfigError) as ctx:
            parse(MINIMAL + '[herdr]\nenabled = true\ncommand = "herdr"\n')
        self.assertIn("[herdr]", str(ctx.exception))

        with tempfile.TemporaryDirectory() as temp:
            cfg_path = Path(temp) / "memory.toml"
            cfg_path.write_text(MINIMAL + '[herdr]\nenabled = false\n', encoding="utf-8")
            with self.assertRaises(ConfigError) as file_ctx:
                config.load_config(cfg_path)
            self.assertIn("[herdr]", str(file_ctx.exception))

            cfg_path.write_text(MINIMAL + "[mask]\nmax_lines = 40\n[curator]\nstale_days = 90\n", encoding="utf-8")
            cfg = config.load_config(cfg_path)
            self.assertEqual(cfg.project_ids(), ("a",))


class ProjectResolutionTest(unittest.TestCase):
    def cfg(self):
        return parse('[[projects]]\nid = "p"\npaths = ["/p"]\n'
                     '[[projects]]\nid = "deep"\npaths = ["/p/deep"]\n'
                     '[[projects]]\nid = "d1"\npaths = ["/home/user/dir1"]\n')

    def test_longest_prefix_match_and_sibling_separation(self):
        cfg = self.cfg()
        self.assertEqual(cfg.resolve_project("/p")[0].id, "p")
        self.assertEqual(cfg.resolve_project("/p/deep/x")[0].id, "deep")
        self.assertEqual(cfg.resolve_project("file:///p/sub")[0].id, "p")
        self.assertIsNone(cfg.resolve_project("/p-x"))
        self.assertIsNone(cfg.resolve_project("/home/user/dir10"))
        self.assertIsNone(cfg.resolve_project("relative"))
        self.assertIsNone(cfg.resolve_project(None))


class PathsTest(unittest.TestCase):
    def test_single_cos_home_default_and_explicit_memory_home_override(self):
        with mock.patch.dict(os.environ, {"HOME": "/home/tester"}, clear=True):
            paths = config.resolve_paths({})
        self.assertEqual(str(paths.home), "/home/tester/.cos")
        self.assertEqual((paths.config.name, paths.db.name, paths.lock.name, paths.redact_key.name),
                         ("memory.toml", "cos.sqlite3", "lock", "redact.key"))

        cos_only = config.resolve_paths({"HOME": "/home/tester", "COS_HOME": "/tmp/cos-dir"})
        self.assertEqual(str(cos_only.home), "/tmp/cos-dir")
        self.assertEqual((cos_only.config.name, cos_only.db.name), ("memory.toml", "cos.sqlite3"))

        override = config.resolve_paths({"COS_HOME": "/tmp/cos-dir", "COS_MEMORY_HOME": "/tmp/isolated-mem"})
        self.assertEqual(str(override.home), "/tmp/isolated-mem")
        self.assertEqual((override.config.name, override.db.name), ("memory.toml", "cos.sqlite3"))

    def test_legacy_env_and_dot_cos_memory_dir_are_ignored(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            legacy = root / ".cos-memory"
            legacy.mkdir()
            (legacy / "companion.sqlite3").write_bytes(b"synthetic")
            env = {"HOME": str(root), "AI_COMPANION_HOME": str(root / "ai-comp")}
            paths = config.resolve_paths(env)
            self.assertEqual(paths.home.resolve(), (root / ".cos").resolve())
            self.assertEqual(paths.db.name, "cos.sqlite3")
            self.assertEqual(paths.config.name, "memory.toml")

    def test_validate_home_rejects_insecure_mode_and_symlink(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / "home"
            home.mkdir(mode=0o700)
            config.validate_home(home)
            os.chmod(home, 0o755)
            with self.assertRaises(ConfigError):
                config.validate_home(home)
            os.chmod(home, 0o700)
            link = root / "link"
            link.symlink_to(home, target_is_directory=True)
            with self.assertRaises(ConfigError):
                config.validate_home(link)
            with self.assertRaises(ConfigError):
                config.validate_home(root / "missing")


class AutoInitAndCliConfigTest(helpers.MemoryCase):
    def test_missing_or_invalid_memory_toml_exits_2(self):
        for argv in (["chat", "sync"], ["knowledge", "list"], ["learn"], ["backup"], ["schedule", "status"]):
            code, _, err = self.cli(*argv)
            self.assertEqual(code, 2, f"{argv}: {err}")
            self.assertIn("memory.toml", err)

        self.write_config(projects={})
        for invalid in ('[[projects]]\nid = "a"\npaths = []\n',
                        MINIMAL + "[ingest]\nmax_read_bytes = 10\nmax_line_bytes = 20\n"):
            (self.home / "memory.toml").write_text(invalid, encoding="utf-8")
            code, _, err = self.cli("knowledge", "list")
            self.assertEqual(code, 2)
            self.assertIn("設定の誤り", err)

    def test_first_command_auto_initializes_db_and_redact_key_with_0600(self):
        self.write_config()
        self.assertFalse((self.home / "cos.sqlite3").exists())
        self.assertFalse((self.home / "redact.key").exists())

        out = self.ok("chat", "sync")
        self.assertIn("chat sync:", out)
        db_path = self.home / "cos.sqlite3"
        key_path = self.home / "redact.key"
        self.assertTrue(db_path.is_file())
        self.assertTrue(key_path.is_file())
        self.assertEqual(stat.S_IMODE(db_path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(key_path.stat().st_mode), 0o600)
        self.assertEqual(len(key_path.read_bytes()), 32)
        self.assertEqual(self.scalar("SELECT value FROM meta WHERE key = 'schema_version'"), "15")
        # Never creates AGENTS.md or projects/ under COS_HOME.
        self.assertFalse((self.home / "AGENTS.md").exists())
        self.assertFalse((self.home / "projects").exists())


if __name__ == "__main__":
    unittest.main()
