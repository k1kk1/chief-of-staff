"""Tests for COS Memory config, COS_HOME paths, and auto-init."""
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
from cos_memory.store.schema import SCHEMA_VERSION


def parse(text: str):
    return config.parse_config(tomllib.loads(text))


MINIMAL = '[[projects]]\nid = "a"\npaths = ["/work/a"]\n'


class ValidationTest(unittest.TestCase):
    def test_minimal_config_defaults_and_conversation_settings(self):
        cfg = parse(MINIMAL)
        self.assertEqual(cfg.project_ids(), ("a",))
        self.assertEqual(cfg.enabled_kinds(), ("codex", "claude_code", "antigravity"))
        ag = cfg.source("antigravity")
        self.assertIsNotNone(ag)
        self.assertTrue(ag.enabled)
        self.assertTrue(ag.root.endswith(".gemini/antigravity-cli/brain"))
        self.assertEqual(ag.globs, ("*/.system_generated/logs/transcript.jsonl",))
        self.assertEqual(cfg.review.daily_token_budget, 200000)
        self.assertEqual(cfg.review.review_max_input_tokens, 4000)
        cfg_ag = parse(
            MINIMAL
            + '[sources.antigravity]\nenabled = false\nroot = "/tmp/ag-brain"\nglobs = ["custom/*.jsonl"]\n'
        )
        self.assertEqual(cfg_ag.enabled_kinds(), ("codex", "claude_code"))
        ag_off = cfg_ag.source("antigravity")
        self.assertFalse(ag_off.enabled)
        self.assertEqual(ag_off.root, "/tmp/ag-brain")
        self.assertEqual(ag_off.globs, ("custom/*.jsonl",))

    def test_review_and_project_validation(self):
        self.assertEqual(parse(MINIMAL + '[review]\ndaily_token_budget = 17\n').review.daily_token_budget, 17)
        for bad in ("", "[general]\ntimezone = 'UTC'\n", "projects = []\n",
                    '[[projects]]\nid = "a"\npaths = []\n',
                    '[[projects]]\nid = "a"\npaths = ["relative/dir"]\n',
                    '[[projects]]\nid = "a"\npaths = ["/x"]\n[[projects]]\nid = "a"\npaths = ["/y"]\n',
                    '[[projects]]\nid = "a"\npaths = ["/work/app/"]\n[[projects]]\nid = "b"\npaths = ["/work/other/../app"]\n',
                    '[[projects]]\nid = "a"\npaths = ["/x"]\nscope = "team"\n',
                    MINIMAL + "[review]\ndaily_token_budget = 0\n",
                    MINIMAL + '[sources.cursor]\nenabled = true\n',
                    MINIMAL + '[sources.codex]\nglobs = ["/abs/*.jsonl"]\n',
                    MINIMAL + '[unknown]\nx = 1\n',
                    MINIMAL + 'unknown = 1\n',
                    MINIMAL + '[general]\nunknown = 1\n',
                    MINIMAL + '[review]\nunknown = 1\n',
                    MINIMAL + '[sources.codex]\nunknown = 1\n'):
            with self.subTest(bad=bad), self.assertRaises(ConfigError):
                parse(bad)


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
    def test_single_cos_home_default_and_override(self):
        with mock.patch.dict(os.environ, {"HOME": "/home/tester"}, clear=True):
            paths = config.resolve_paths({})
        self.assertEqual(str(paths.home), "/home/tester/.cos")
        self.assertEqual((paths.config.name, paths.db.name, paths.lock.name, paths.redact_key.name),
                         ("memory.toml", "cos.sqlite3", "lock", "redact.key"))

        cos_only = config.resolve_paths({"HOME": "/home/tester", "COS_HOME": "/tmp/cos-dir"})
        self.assertEqual(str(cos_only.home), "/tmp/cos-dir")
        self.assertEqual((cos_only.config.name, cos_only.db.name), ("memory.toml", "cos.sqlite3"))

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
                        MINIMAL + "[unknown]\nx = 1\n"):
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
        self.assertEqual(self.scalar("SELECT value FROM meta WHERE key = 'schema_version'"), str(SCHEMA_VERSION))
        # Never creates AGENTS.md or projects/ under COS_HOME.
        self.assertFalse((self.home / "AGENTS.md").exists())
        self.assertFalse((self.home / "projects").exists())


if __name__ == "__main__":
    unittest.main()
