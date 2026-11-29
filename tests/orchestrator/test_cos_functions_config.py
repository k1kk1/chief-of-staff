import contextlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cos_command import config as host_config
from cos_orchestrator import config, setup


class FunctionsConfigTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "config.toml"

    def write(self, text):
        self.path.write_text(text, encoding="utf-8")
        return self.path

    def test_functions_only_config_without_default_table_has_no_built_in_agent(self):
        self.write('[functions.learn]\nagent = "codex"\n[functions.ct_summary]\nagent = "pi"\n')
        cfg = config.load(self.path)
        self.assertEqual(cfg["default"], {})
        with self.assertRaisesRegex(ValueError, "cos setup"):
            config.resolve(cfg)  # legacy entry point
        self.assertEqual(config.resolve_function(cfg, "learn").agent, "codex")
        self.assertEqual(config.resolve_function(cfg, "ct_summary").agent, "pi")
        with self.assertRaisesRegex(ValueError, "cos setup"):
            config.resolve_function(cfg, "delegate")
        self.assertEqual(config.load(self.path.with_name("missing.toml"))["default"], {})

    def test_explicit_invalid_default_still_rejected(self):
        for body in ('[default]\nagent = ""\n', '[default]\nagent = "bad id"\n'):
            with self.subTest(body=body):
                self.write(body + '[functions.learn]\nagent = "codex"\n')
                with self.assertRaises(ValueError):
                    config.load(self.path)

    def test_legacy_config_loads_with_no_functions_and_default_pi_does_not_leak_to_memory(self):
        self.write('[default]\nagent = "pi"\n[agents.pi]\nmodel = "m"\n')
        cfg = config.load(self.path)
        self.assertEqual(cfg["functions"], {})
        got = {f: config.resolve_function(cfg, f) for f in ("orchestrator", "delegate")}
        self.assertEqual((got["delegate"].agent, got["delegate"].model), ("pi", "m"))
        for name in ("learn", "ct_summary"):  # [default] agent=pi must not leak here; Memory decides
            with self.subTest(name=name), self.assertRaises(ValueError):
                config.resolve_function(cfg, name)

    def test_functions_default_reaches_learn_and_ct_summary_while_legacy_default_stays(self):
        cfg = config.load(self.write('[default]\nagent = "pi"\n[functions.default]\nagent = "claude"\n'
                                     '[functions.learn]\nagent = "codex"\n[projects.p]\nagent = "hermes"\n'))
        self.assertEqual(config.resolve_function(cfg, "learn").agent, "codex")
        self.assertEqual(config.resolve_function(cfg, "ct_summary").agent, "claude")
        self.assertEqual(config.resolve_function(cfg, "delegate").agent, "claude")
        self.assertEqual(config.resolve_function(cfg, "delegate", project_ids=["p"]).agent, "hermes")
        self.assertEqual(config.resolve(cfg)["agent"], "pi")  # legacy launch path unchanged

    def test_setup_common_agent_flag_round_trips(self):
        with patch("cos_orchestrator.setup.installed_agents", return_value=[]), \
                contextlib.redirect_stdout(io.StringIO()):
            setup.main(["--config", str(self.path), "--yes", "--agent", "pi", "--common-agent", "claude"])
        cfg = config.load(self.path)
        self.assertEqual(cfg["functions"], {"default": {"agent": "claude"}})
        self.assertEqual(config.resolve_function(cfg, "ct_summary").agent, "claude")
        self.assertEqual(cfg["default"]["agent"], "pi")

    def test_default_agent_steers_only_orchestrator_and_delegate(self):
        cfg = config.load(self.write('[default]\nagent = "codex"\n'))
        self.assertEqual(config.resolve_function(cfg, "delegate").agent, "codex")
        for name in ("learn", "ct_summary"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                config.resolve_function(cfg, name)

    def test_functions_override_default_and_project_beats_functions(self):
        cfg = config.load(self.write(
            '[default]\nagent = "pi"\n[projects.p]\nagent = "claude"\n'
            '[functions.delegate]\nagent = "codex"\nmodel = "x"\n'
            '[functions.learn]\nagent = "claude"\neffort = "low"\n'))
        self.assertEqual(config.resolve_function(cfg, "delegate").agent, "codex")
        self.assertEqual(config.resolve_function(cfg, "delegate", project_ids=["p"]).agent, "claude")
        self.assertEqual(config.resolve_function(cfg, "delegate", project_ids=["p"], agent="pi").agent, "pi")
        learn = config.resolve_function(cfg, "learn", project_ids=["p"])
        self.assertEqual((learn.agent, learn.effort, learn.source), ("claude", "low", "functions"))

    def test_invalid_functions_rejected(self):
        for text in ('[functions.bogus]\nagent = "pi"\n', '[functions.learn]\nagent = "hermes"\n',
                     '[functions.learn]\nfoo = "x"\n'):
            with self.assertRaises(ValueError):
                config.load(self.write(text))
            with self.assertRaises(ValueError):
                host_config.load(self.path)

    def test_host_config_accepts_orchestrator_memory_entry_policy_without_using_it(self):
        self.write('[default]\nagent = "pi"\n[memory_entry.worker]\nview = true\nmap = false\ndelta = false\n')
        self.assertEqual(host_config.load(self.path)["default"], "orca")
        self.assertEqual(config.memory_entry_policy(config.load(self.path), "worker")["delta"], False)

    def test_host_config_accepts_functions(self):
        self.write('[default]\nagent = "pi"\n[functions.ct_summary]\nagent = "codex"\n')
        self.assertEqual(host_config.load(self.path)["functions"], {"ct_summary": {"agent": "codex"}})
        self.assertEqual(host_config.load(self.path.with_name("none.toml"))["functions"], {})

    def test_role_memory_entry_policy_defaults_and_validation(self):
        defaults = config.load(self.path.with_name("missing.toml"))
        self.assertEqual(config.memory_entry_policy(defaults, "global"),
                         {"view": True, "map": True, "delta": True, "map_limit": 20})
        self.assertEqual(config.memory_entry_policy(defaults, "project"),
                         {"view": True, "map": True, "delta": True, "map_limit": 20})
        self.assertEqual(config.memory_entry_policy(defaults, "worker"),
                         {"view": True, "map": False, "delta": False, "map_limit": 20})
        cfg = config.load(self.write('[memory_entry.worker]\nview = false\nmap = true\ndelta = true\nmap_limit = 0\nunknown = "kept in TOML"\n'))
        self.assertEqual(config.memory_entry_policy(cfg, "worker"),
                         {"view": False, "map": True, "delta": True, "map_limit": 0})
        self.assertIn('unknown = "kept in TOML"', self.path.read_text())
        for text in ('[memory_entry.worker]\nview = "false"\n',
                     '[memory_entry.project]\nmap_limit = 21\n'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                config.load(self.write(text))

    def test_setup_writes_function_flags_and_reload_resolves(self):
        with patch("cos_orchestrator.setup.installed_agents", return_value=[]), \
                contextlib.redirect_stdout(io.StringIO()):
            code = setup.main(["--config", str(self.path), "--yes", "--agent", "pi", "--learn-agent", "codex",
                               "--learn-model", "gpt-x", "--ct-summary-agent", "pi", "--delegate-effort", "high"])
        self.assertEqual(code, 0)
        cfg = config.load(self.path)
        self.assertEqual(cfg["functions"]["learn"], {"agent": "codex", "model": "gpt-x"})
        self.assertEqual(config.resolve_function(cfg, "ct_summary").agent, "pi")
        self.assertEqual(config.resolve_function(cfg, "delegate").effort, "high")
        self.assertEqual(config.resolve_function(cfg, "orchestrator").agent, "pi")

    def test_setup_rejects_unsupported_function_agent_and_writes_nothing(self):
        with patch("cos_orchestrator.setup.installed_agents", return_value=[]), \
                contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            setup.main(["--config", str(self.path), "--yes", "--learn-agent", "hermes"])
        self.assertFalse(self.path.exists())

    def test_setup_without_function_flags_is_unchanged(self):
        with patch("cos_orchestrator.setup.installed_agents", return_value=[]), \
                contextlib.redirect_stdout(io.StringIO()):
            setup.main(["--config", str(self.path), "--yes", "--agent", "pi"])
        self.assertEqual(config.load(self.path)["functions"], {})
        self.assertNotIn("\n[functions.", self.path.read_text())
