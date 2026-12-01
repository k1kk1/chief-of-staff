"""Tests for COS_HOME vs COS_WORKSPACE paths, config.toml validation, and function LLM resolution."""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cos_command import config as host_config, functions as fn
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


class HostConfigTests(unittest.TestCase):
    def test_host_precedence_and_here_orca_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text(
                '[default]\nhost = "here"\nagent = "pi"\n'
                '[projects.alpha]\nagent = "codex"\n',
                encoding="utf-8",
            )
            loaded = host_config.load(path)
            self.assertEqual(loaded["default"], "here")
            self.assertEqual(host_config.resolve(loaded, use="start"), "here")
            self.assertEqual(host_config.resolve(loaded, use="start", host="orca"), "orca")

    def test_missing_file_defaults_to_orca_and_retired_hosts_or_uses_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            loaded = host_config.load(Path(tmp) / "missing.toml")
            self.assertEqual(host_config.resolve(loaded, use="start"), "orca")
            for bad_host in ("herdr", "background", "mystery", ""):
                with self.subTest(bad_host=bad_host), self.assertRaises(ValueError):
                    host_config.resolve(loaded, use="start", host=bad_host)
            for bad_use in ("delegate", "restart"):
                with self.subTest(bad_use=bad_use), self.assertRaises(ValueError):
                    host_config.resolve(loaded, use=bad_use)

    def test_repo_example_config_loads_for_both_loaders(self):
        example = ROOT / "src" / "cos_orchestrator" / "home" / "config.example.toml"
        with tempfile.TemporaryDirectory() as tmp:
            concrete = Path(tmp) / "config.toml"
            concrete.write_text(example.read_text(encoding="utf-8").replace('"<agent ID>"', '"pi"'), encoding="utf-8")
            self.assertEqual(host_config.load(concrete)["default"], "orca")
            loaded = config.load(concrete)
            self.assertEqual(loaded["default"]["agent"], "pi")

    def test_invalid_schema_and_agents_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            for bad in (
                '[default]\nhost = "herdr"\n',
                '[start]\nhost = "here"\n',
                '[delegate]\nhost = "orca"\n',
                '[projects.alpha]\nhost = "here"\n',
                '[unexpected]\nhost = "orca"\n',
                '[agents]\npi = "m"\n',
                '[agents.pi]\nhost = "orca"\n',
            ):
                with self.subTest(bad=bad):
                    path.write_text(bad, encoding="utf-8")
                    with self.assertRaises(ValueError):
                        host_config.load(path)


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
            '[projects.p]\nagent = "hermes"\n'
        ))
        self.assertEqual(config.resolve_function(cfg, "learn").agent, "codex")
        self.assertEqual(config.resolve_function(cfg, "learn").model, "gpt-x")
        self.assertEqual(config.resolve_function(cfg, "ct_summary").agent, "claude")
        self.assertEqual(config.resolve_function(cfg, "orchestrator").agent, "claude")
        self.assertEqual(config.resolve_function(cfg, "orchestrator", project_ids=["p"]).agent, "hermes")
        self.assertEqual(config.resolve_function(cfg, "orchestrator", project_ids=["p"], agent="pi").agent, "pi")

        # [default] agent=pi does not leak into learn / ct_summary.
        legacy = config.load(self.write('[default]\nagent = "pi"\n[agents.pi]\nmodel = "m"\neffort = "high"\n'))
        self.assertEqual((config.resolve_function(legacy, "orchestrator").agent,
                          config.resolve_function(legacy, "orchestrator").model), ("pi", "m"))
        for mem_fn in ("learn", "ct_summary"):
            with self.assertRaises(ValueError):
                config.resolve_function(legacy, mem_fn)

    def test_removed_delegate_and_invalid_functions_rejected_everywhere(self):
        for bad in (
            '[functions.delegate]\nagent = "codex"\n',
            '[functions.bogus]\nagent = "pi"\n',
            '[functions.learn]\nagent = "hermes"\n',
            '[functions.learn]\nagent = "antigravity"\n',
            '[functions.ct_summary]\nagent = "antigravity"\n',
            '[functions.learn]\nfoo = "x"\n',
            '[functions.default]\nagent = "pi"\nmodel = "m"\n',
        ):
            with self.subTest(bad=bad):
                self.write(bad)
                with self.assertRaises(ValueError):
                    config.load(self.path)
                with self.assertRaises(ValueError):
                    host_config.load(self.path)
                with self.assertRaises(mem_config.ConfigError):
                    mem_cfg = mem_config.parse_config({"projects": [{"id": "a", "paths": ["/tmp/a"]}]})
                    function_select.select_function("learn", mem_cfg, cos_config_path=self.path)

    def test_antigravity_allowed_for_orchestrator_and_default_only(self):
        mem_none = mem_config.parse_config({"projects": [{"id": "a", "paths": ["/tmp/a"]}]})
        mem_codex = mem_config.parse_config({"projects": [{"id": "a", "paths": ["/tmp/a"]}], "review": {"provider": "codex"}})
        for table in ('[functions.default]\nagent = "antigravity"\n',
                      '[functions.orchestrator]\nagent = "antigravity"\n'):
            with self.subTest(table=table):
                cfg = config.load(self.write(table))
                host_config.load(self.path)
                self.assertEqual(config.resolve_function(cfg, "orchestrator").agent, "antigravity")
                self.assertEqual(function_select.select_function("learn", mem_none, cos_config_path=self.path).provider, "none")
                self.assertEqual(function_select.select_function("learn", mem_codex, cos_config_path=self.path).provider, "codex")
                self.assertEqual(function_select.select_function("ct_summary", mem_none, cos_config_path=self.path).provider, "apple-fm")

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
        for bad in ('[memory_entry.worker]\nview = "false"\n', '[memory_entry.project]\nmap_limit = 21\n'):
            with self.assertRaises(ValueError):
                config.load(self.write(bad))

    def test_stale_tab_pattern_validation(self):
        pattern = "旧 | {title} {until}まで"
        loaded = config.load(self.write(f'[orca]\nstale_tab = "{pattern}"\n'))
        self.assertEqual(config.stale_tab(loaded), pattern)
        for bad in ('[orca]\nstale_tab = "{name}"\n', '[orca]\nstale_tab = ""\n',
                    '[orca]\nstale_tab = 1\n', '[orca]\nother = "x"\n'):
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
