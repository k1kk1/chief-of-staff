"""config：読込と検証（詳細設計 §5.1 の検証の規則）・project の照合（§7.1 の 4）。"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import helpers
from cos_memory import config
from cos_memory.config import ConfigError


def parse(text: str):
    import tomllib
    return config.parse_config(tomllib.loads(text))


MINIMAL = '[[projects]]\nid = "a"\npaths = ["/work/a"]\n'


class ValidationTest(unittest.TestCase):
    def test_minimal_config_uses_defaults(self):
        cfg = parse(MINIMAL)
        self.assertEqual(cfg.ingest.max_read_bytes, 8 * 1024 * 1024)
        self.assertEqual(cfg.ingest.max_line_bytes, 4 * 1024 * 1024)
        self.assertEqual(cfg.ingest.max_body_bytes, 4096)
        self.assertEqual(cfg.project_ids(), ("a",))
        self.assertTrue(cfg.herdr.enabled)
        self.assertEqual(cfg.herdr.command, "herdr")
        self.assertEqual(cfg.enabled_kinds(), ("codex", "claude_code"))
        self.assertEqual(cfg.source("claude_code").globs, ("*/*.jsonl", "*/*/subagents/agent-*.jsonl"))
        self.assertEqual(cfg.source("codex").globs, ("**/rollout-*.jsonl",))
        self.assertEqual(cfg.nice, 10)
        self.assertEqual(cfg.review.provider, "none")
        self.assertEqual(cfg.review.daily_token_budget, 200000)
        self.assertEqual(cfg.review.model("judge"), "")
        self.assertEqual(cfg.conversation.schedule_sync_limit, 5)

    def test_conversation_schedule_sync_limit_is_a_positive_integer(self):
        cfg = parse(MINIMAL + "[conversation]\nschedule_sync_limit = 30\n")
        self.assertEqual(cfg.conversation.schedule_sync_limit, 30)
        for value in (0, -1, 1.5, '"30"', "true"):
            with self.subTest(value=value), self.assertRaises(ConfigError):
                parse(MINIMAL + f"[conversation]\nschedule_sync_limit = {value}\n")

    def test_review_settings_and_nice_are_validated(self):
        configured = parse(MINIMAL + '[general]\nnice = 0\n[review]\nprovider = "fake"\ndaily_token_budget = 17\n'
                           '[review.models]\nreview = "model-x"\n')
        self.assertEqual(configured.nice, 0)
        self.assertEqual(configured.review.provider, "fake")
        self.assertEqual(configured.review.model("review"), "model-x")
        self.assertEqual(configured.review.model("merge"), "")
        for value in (True, -1, 20, 1.5, "1"):
            with self.subTest(nice=value), self.assertRaises(ConfigError):
                rendered = str(value).lower() if isinstance(value, bool) else (f'"{value}"' if isinstance(value, str) else str(value))
                parse(MINIMAL + f"[general]\nnice = {rendered}\n")
        for suffix in ('provider = "openai"', 'daily_token_budget = 0', '[review.models]\njudge = 1',
                       '[review.models]\nother = "x"'):
            with self.subTest(suffix=suffix), self.assertRaises(ConfigError):
                parse(MINIMAL + "[review]\n" + suffix + "\n")

    def test_no_projects_is_rejected(self):
        for text in ("", "[general]\ntimezone = 'UTC'\n", "projects = []\n"):
            with self.assertRaises(ConfigError, msg=text):
                parse(text)

    def test_project_without_paths_is_rejected(self):
        with self.assertRaises(ConfigError):
            parse('[[projects]]\nid = "a"\npaths = []\n')
        with self.assertRaises(ConfigError):
            parse('[[projects]]\nid = "a"\n')
        with self.assertRaises(ConfigError):
            parse('[[projects]]\nid = "a"\npaths = ["relative/dir"]\n')

    def test_duplicate_project_id_is_rejected(self):
        with self.assertRaises(ConfigError) as ctx:
            parse('[[projects]]\nid = "a"\npaths = ["/x"]\n[[projects]]\nid = "a"\npaths = ["/y"]\n')
        self.assertIn("重複", str(ctx.exception))

    def test_same_normalized_path_in_two_projects_is_rejected(self):
        text = '[[projects]]\nid = "a"\npaths = ["/work/app/"]\n[[projects]]\nid = "b"\npaths = ["/work/other/../app"]\n'
        with self.assertRaises(ConfigError) as ctx:
            parse(text)
        self.assertIn("/work/app", str(ctx.exception))

    def test_same_path_twice_in_one_project_is_collapsed(self):
        cfg = parse('[[projects]]\nid = "a"\npaths = ["/work/app", "/work/app/"]\n')
        self.assertEqual(cfg.projects[0].paths, ("/work/app",))

    def test_nested_projects_are_allowed(self):
        cfg = parse('[[projects]]\nid = "a"\npaths = ["/work"]\n[[projects]]\nid = "b"\npaths = ["/work/b"]\n')
        self.assertEqual(len(cfg.projects), 2)

    def test_max_line_bytes_must_not_exceed_max_read_bytes(self):
        with self.assertRaises(ConfigError) as ctx:
            parse(MINIMAL + "[ingest]\nmax_read_bytes = 1000\nmax_line_bytes = 2000\n")
        self.assertIn("max_line_bytes", str(ctx.exception))
        parse(MINIMAL + "[ingest]\nmax_read_bytes = 2000\nmax_line_bytes = 2000\n")   # 等しいのは可

    def test_ingest_values_must_be_positive_integers(self):
        for bad in ("0", "-1", "1.5", '"big"', "true"):
            with self.assertRaises(ConfigError, msg=bad):
                parse(MINIMAL + f"[ingest]\nmax_body_bytes = {bad}\n")

    def test_invalid_scope_and_unknown_source_are_rejected(self):
        with self.assertRaises(ConfigError):
            parse('[[projects]]\nid = "a"\npaths = ["/x"]\nscope = "team"\n')
        with self.assertRaises(ConfigError):
            parse(MINIMAL + "[sources.cursor]\nenabled = true\n")

    def test_globs_must_be_relative(self):
        for bad in ('["/abs/*.jsonl"]', '["../x/*.jsonl"]', "[]"):
            with self.assertRaises(ConfigError, msg=bad):
                parse(MINIMAL + f"[sources.codex]\nglobs = {bad}\n")

    def test_tilde_is_expanded_in_paths_and_roots(self):
        with mock.patch.dict(os.environ, {"HOME": "/home/tester"}):
            cfg = parse('[[projects]]\nid = "a"\npaths = ["~/src/a"]\n[sources.codex]\nroot = "~/.codex/sessions"\n')
        self.assertEqual(cfg.projects[0].paths, ("/home/tester/src/a",))
        self.assertEqual(cfg.source("codex").root, "/home/tester/.codex/sessions")

    def test_load_config_errors(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ConfigError):
                config.load_config(Path(d) / "missing.toml")
            bad = Path(d) / "bad.toml"
            bad.write_text("[[projects\n", encoding="utf-8")
            with self.assertRaises(ConfigError):
                config.load_config(bad)

    def test_config_template_is_valid(self):
        import tomllib
        data = tomllib.loads(config.CONFIG_TEMPLATE)
        self.assertEqual(config.parse_config(data, require_projects=False).project_ids(), ())
        with self.assertRaises(ConfigError):    # 編集前は許可 project が無く拒否（m-7）
            config.parse_config(data)
        uncommented = config.CONFIG_TEMPLATE.replace("# [[projects]]", "[[projects]]").replace(
            "# id =", "id =").replace("# paths =", "paths =").replace("# scope =", "scope =")
        self.assertEqual(config.parse_config(tomllib.loads(uncommented)).project_ids(), ("my-project",))


class ProjectResolutionTest(unittest.TestCase):
    def cfg(self):
        return parse('[[projects]]\nid = "p"\npaths = ["/p"]\n'
                     '[[projects]]\nid = "deep"\npaths = ["/p/deep"]\n'
                     '[[projects]]\nid = "d1"\npaths = ["/home/user/dir1"]\n')

    def test_sibling_directory_does_not_match(self):
        cfg = self.cfg()
        self.assertEqual(cfg.resolve_project("/p")[0].id, "p")
        self.assertEqual(cfg.resolve_project("/p/sub")[0].id, "p")
        self.assertIsNone(cfg.resolve_project("/p-x"))              # /p と /p-x は一致しない
        self.assertIsNone(cfg.resolve_project("/p-x/sub"))
        self.assertIsNone(cfg.resolve_project("/home/user/dir10"))  # dir1 と dir10

    def test_longest_match_wins(self):
        cfg = self.cfg()
        self.assertEqual(cfg.resolve_project("/p/deep/x")[0].id, "deep")
        self.assertEqual(cfg.resolve_project("/p/deeper")[0].id, "p")

    def test_cwd_forms(self):
        cfg = self.cfg()
        self.assertEqual(cfg.resolve_project("file:///p/sub")[0].id, "p")
        self.assertEqual(cfg.resolve_project("/p/./sub/..")[1], "/p")
        self.assertIsNone(cfg.resolve_project("relative"))
        self.assertIsNone(cfg.resolve_project(None))

    def test_projects_hash_changes_only_with_projects(self):
        a = parse(MINIMAL)
        self.assertEqual(a.projects_hash(), parse(MINIMAL + "[ingest]\nmax_body_bytes = 10\n").projects_hash())
        self.assertNotEqual(a.projects_hash(), parse('[[projects]]\nid = "a"\npaths = ["/work/a2"]\n').projects_hash())
        self.assertNotEqual(a.projects_hash(), parse('[[projects]]\nid = "b"\npaths = ["/work/a"]\n').projects_hash())
        self.assertEqual(
            parse('[[projects]]\nid = "x"\npaths = ["/1", "/2"]\n[[projects]]\nid = "y"\npaths = ["/3"]\n').projects_hash(),
            parse('[[projects]]\nid = "y"\npaths = ["/3"]\n[[projects]]\nid = "x"\npaths = ["/2", "/1"]\n').projects_hash())


class PathsTest(unittest.TestCase):
    def test_home_from_environment(self):
        paths = config.resolve_paths({"COS_MEMORY_HOME": "/tmp/ac-home"})
        self.assertEqual(str(paths.home), "/tmp/ac-home")
        self.assertEqual(paths.db.name, "companion.sqlite3")
        self.assertEqual(paths.config.name, "config.toml")
        self.assertEqual(paths.lock.name, "lock")
        self.assertEqual(paths.redact_key.name, "redact.key")

    def test_legacy_home_variable_is_read_but_new_one_wins(self):
        self.assertEqual(str(config.resolve_paths({"AI_COMPANION_HOME": "/tmp/old"}).home), "/tmp/old")
        self.assertEqual(str(config.resolve_paths({"AI_COMPANION_HOME": "/tmp/old", "COS_MEMORY_HOME": "/tmp/new"}).home), "/tmp/new")

    def test_default_home(self):
        with mock.patch.dict(os.environ, {"HOME": "/home/tester"}):
            paths = config.resolve_paths({})
        self.assertEqual(str(paths.home), "/home/tester/.cos")
        self.assertEqual(paths.db.name, "cos.sqlite3")
        self.assertEqual(paths.config.name, "memory.toml")

    def test_existing_legacy_default_remains_usable_until_setup_migrates(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            legacy = root / ".cos-memory"
            legacy.mkdir()
            (legacy / "companion.sqlite3").write_bytes(b"synthetic")
            with mock.patch.dict(os.environ, {"HOME": str(root)}):
                paths = config.resolve_paths({})
            self.assertEqual(paths.home, legacy)
            self.assertEqual(paths.db.name, "companion.sqlite3")
            self.assertEqual(paths.config.name, "config.toml")

    def test_home_rejects_insecure_type_mode_and_symlink(self):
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

    def test_home_creation_uses_mode_0700(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp) / "nested" / "home"
            config.validate_home(home, create=True)
            self.assertEqual(home.stat().st_mode & 0o777, 0o700)


class CliConfigErrorTest(helpers.CompanionCase):
    def test_invalid_config_exits_with_2(self):
        self.init()
        for text, label in (
            ('[[projects]]\nid = "a"\npaths = []\n', "paths が空"),
            (MINIMAL + "[ingest]\nmax_read_bytes = 10\nmax_line_bytes = 20\n", "max_line_bytes > max_read_bytes"),
            ('[[projects]]\nid = "a"\npaths = ["/x"]\n[[projects]]\nid = "a"\npaths = ["/y"]\n', "id 重複"),
        ):
            (self.home / "config.toml").write_text(text, encoding="utf-8")
            for command in (["discover"], ["ingest"], ["run"], ["status"]):
                code, _, err = self.cli(*command)
                self.assertEqual(code, 2, f"{label}: {command}: {err}")
                self.assertIn("設定の誤り", err)


if __name__ == "__main__":
    unittest.main()
