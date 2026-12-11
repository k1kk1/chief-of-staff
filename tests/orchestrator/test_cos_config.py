"""Tests for COS_HOME vs COS_WORKSPACE paths, config.toml validation, and function LLM resolution."""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from cos_command import functions as fn
from cos_memory import config as mem_config, function_select
from cos_orchestrator import config

ROOT = Path(__file__).resolve().parents[2]


class WorkspaceAndHomePathTests(unittest.TestCase):
    def test_cos_home_and_cos_workspace_defaults_and_overrides(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {"HOME": tmp}
            self.assertEqual(config.cos_home(env), Path(tmp) / ".cos")
            self.assertEqual(config.cos_workspace(env), Path(tmp) / "COS")
            custom = {"HOME": tmp, "COS_HOME": str(Path(tmp) / "custom-cos"),
                      "COS_WORKSPACE": str(Path(tmp) / "custom-ws")}
            self.assertEqual(config.cos_home(custom), Path(tmp) / "custom-cos")
            self.assertEqual(config.cos_workspace(custom), Path(tmp) / "custom-ws")
            self.assertEqual(config.config_path(custom), Path(tmp) / "custom-cos" / "config.toml")


class ConfigSchemaTests(unittest.TestCase):
    def test_repo_example_config_loads(self):
        example = ROOT / "src" / "cos_orchestrator" / "home" / "config.example.toml"
        with tempfile.TemporaryDirectory() as tmp:
            concrete = Path(tmp) / "config.toml"
            concrete.write_text(example.read_text(encoding="utf-8").replace('"<agent ID>"', '"pi"'), encoding="utf-8")
            loaded = config.load(concrete)
            self.assertEqual(loaded["default"]["agent"], "pi")

    def test_invalid_schema_and_agents_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            for bad in (
                '[unexpected]\nagent = "pi"\n',
                '[default]\nagent = "pi"\nunknown = "x"\n',
                '[projects.alpha]\nagent = "pi"\nunknown = "x"\n',
                '[default]\nmodel = "m"\n',
                '[agents]\npi = "m"\n',
                '[agents.pi]\nunknown = "x"\n',
            ):
                with self.subTest(bad=bad):
                    path.write_text(bad, encoding="utf-8")
                    with self.assertRaises(ValueError):
                        config.load(path)


class OrchestratorConfigAndFunctionsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "config.toml"

    def write(self, text: str) -> Path:
        self.path.write_text(text, encoding="utf-8")
        return self.path

    def test_missing_config_returns_empty_and_resolve_points_to_setup_doc(self):
        cfg = config.load(self.path.with_name("missing.toml"))
        self.assertIsNone(cfg["source"])
        with self.assertRaisesRegex(ValueError, "docs/orchestrator/cos-orchestrator-setup.md"):
            config.resolve_function(cfg, "orchestrator")

    def test_function_resolution_and_validation(self):
        self.assertEqual(fn.FUNCTIONS, ("learn", "ct_summary", "orchestrator"))
        cfg = config.load(self.write(
            '[default]\nagent = "pi"\n'
            '[functions.default]\nagent = "claude"\n'
            '[functions.learn]\nagent = "codex"\nmodel = "gpt-x"\n'
            '[projects.p]\nagent = "codex"\n'
        ))
        self.assertEqual(config.resolve_function(cfg, "learn").agent, "codex")
        self.assertEqual(config.resolve_function(cfg, "learn").model, "gpt-x")
        self.assertEqual(config.resolve_function(cfg, "ct_summary").agent, "claude")
        self.assertEqual(config.resolve_function(cfg, "orchestrator").agent, "claude")
        self.assertEqual(config.resolve_function(cfg, "orchestrator", project_ids=["p"]).agent, "codex")
        self.assertEqual(config.resolve_function(cfg, "orchestrator", project_ids=["p"], agent="pi").agent, "pi")

        # [default] agent=pi does not leak into learn / ct_summary.
        cfg = config.load(self.write('[default]\nagent = "pi"\n[agents.pi]\nmodel = "m"\neffort = "high"\n'))
        self.assertEqual((config.resolve_function(cfg, "orchestrator").agent,
                          config.resolve_function(cfg, "orchestrator").model), ("pi", "m"))
        for mem_fn in ("learn", "ct_summary"):
            with self.assertRaises(ValueError):
                config.resolve_function(cfg, mem_fn)

    def test_invalid_functions_rejected_everywhere(self):
        for bad in (
            '[functions.bogus]\nagent = "pi"\n',
            '[functions.learn]\nagent = "hermes"\n',
            '[functions.default]\nagent = "hermes"\n',
            '[functions.learn]\nagent = "antigravity"\n',
            '[functions.ct_summary]\nagent = "antigravity"\n',
            '[functions.learn]\nfoo = "x"\n',
            '[functions.default]\nagent = "pi"\nmodel = "m"\n',
        ):
            with self.subTest(bad=bad):
                self.write(bad)
                with self.assertRaises(ValueError):
                    config.load(self.path)
                with self.assertRaises(mem_config.ConfigError):
                    function_select.select_function("learn", cos_config_path=self.path)

    def test_hermes_orchestrator_rejected_but_empty_agent_table_loads(self):
        with self.assertRaisesRegex(ValueError, "not supported for orchestrator"):
            config.load(self.write('[functions.orchestrator]\nagent = "hermes"\n'))
        cfg = config.load(self.write('[default]\nagent = "pi"\n[agents.hermes]\n'))
        self.assertEqual(cfg["agents"]["hermes"], {})
        self.assertEqual(config.resolve_function(cfg, "orchestrator").agent, "pi")

    def test_antigravity_allowed_for_orchestrator_and_default_only(self):
        for table in ('[functions.default]\nagent = "antigravity"\n',
                      '[functions.orchestrator]\nagent = "antigravity"\n'):
            with self.subTest(table=table):
                cfg = config.load(self.write(table))
                self.assertEqual(config.resolve_function(cfg, "orchestrator").agent, "antigravity")
                for function, provider in (("learn", "pi"), ("ct_summary", "apple-fm")):
                    picked = function_select.select_function(function, cos_config_path=self.path)
                    self.assertEqual((picked.provider, picked.source), (provider, "builtin"))

    def test_memory_entry_policy_defaults_and_validation(self):
        defaults = config.load(self.path.with_name("missing.toml"))
        self.assertEqual(config.memory_entry_policy(defaults, "global"),
                         {"view": True, "map": True, "delta": True, "map_limit": 20})
        self.assertEqual(config.memory_entry_policy(defaults, "project"),
                         {"view": True, "map": True, "delta": True, "map_limit": 20})
        self.assertEqual(config.memory_entry_policy(defaults, "worker"),
                         {"view": True, "map": False, "delta": False, "map_limit": 20})
        cfg = config.load(self.write('[memory_entry.worker]\nview = false\nmap = true\ndelta = true\nmap_limit = 5\n'))
        self.assertEqual(config.memory_entry_policy(cfg, "worker"),
                         {"view": False, "map": True, "delta": True, "map_limit": 5})
        for bad in ('[memory_entry.worker]\nview = "false"\n', '[memory_entry.project]\nmap_limit = 21\n',
                    '[memory_entry.worker]\nhints = true\n', '[memory_entry.lead]\nview = true\n'):
            with self.assertRaises(ValueError):
                config.load(self.write(bad))

    def test_inputs_to_function_resolve_are_not_mutated(self):
        functions = {"learn": {"agent": "pi"}}
        override = {"model": "m"}
        chosen = fn.resolve("learn", functions=functions, override=override)
        self.assertEqual((chosen.agent, chosen.model), ("pi", "m"))
        self.assertEqual(functions, {"learn": {"agent": "pi"}})
        self.assertEqual(override, {"model": "m"})


if __name__ == "__main__":
    unittest.main()
