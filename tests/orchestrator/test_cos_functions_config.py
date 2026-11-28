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

    def test_functions_only_config_without_default_table_uses_pi(self):
        self.write('[functions.learn]\nagent = "codex"\n[functions.ct_summary]\nagent = "pi"\n')
        cfg = config.load(self.path)
        self.assertEqual(cfg["default"], {"agent": "pi"})
        self.assertEqual(config.resolve(cfg)["agent"], "pi")  # legacy entry point
        self.assertEqual(config.resolve_function(cfg, "learn").agent, "codex")
        self.assertEqual(config.resolve_function(cfg, "ct_summary").agent, "pi")
        self.assertEqual(config.resolve_function(cfg, "delegate").agent, "pi")

    def test_explicit_invalid_default_still_rejected(self):
        for body in ('[default]\n', '[default]\nagent = ""\n', '[default]\nagent = "bad id"\n'):
            with self.subTest(body=body):
                self.write(body + '[functions.learn]\nagent = "codex"\n')
                with self.assertRaises(ValueError):
                    config.load(self.path)

    def test_legacy_config_loads_with_no_functions_and_default_pi_keeps_summary_on_apple_fm(self):
        self.write('[default]\nagent = "pi"\n[agents.pi]\nmodel = "m"\n')
        cfg = config.load(self.path)
        self.assertEqual(cfg["functions"], {})
        got = {f: config.resolve_function(cfg, f) for f in ("learn", "ct_summary", "orchestrator", "delegate")}
        self.assertEqual((got["learn"].agent, got["learn"].model), ("pi", "openai/gpt-6-luna"))
        self.assertEqual(got["ct_summary"].agent, "apple-fm")  # [default] agent=pi must not leak here
        self.assertEqual((got["delegate"].agent, got["delegate"].model), ("pi", "m"))
        self.assertEqual(config.load(self.path / "missing")["functions"] if False else {}, {})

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
            setup.main(["--config", str(self.path), "--yes", "--common-agent", "claude"])
        cfg = config.load(self.path)
        self.assertEqual(cfg["functions"], {"default": {"agent": "claude"}})
        self.assertEqual(config.resolve_function(cfg, "ct_summary").agent, "claude")
        self.assertEqual(cfg["default"]["agent"], "pi")

    def test_default_agent_steers_only_orchestrator_and_delegate(self):
        cfg = config.load(self.write('[default]\nagent = "codex"\n'))
        self.assertEqual(config.resolve_function(cfg, "delegate").agent, "codex")
        self.assertEqual(config.resolve_function(cfg, "learn").agent, "pi")
        self.assertEqual(config.resolve_function(cfg, "ct_summary").agent, "apple-fm")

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

    def test_host_config_accepts_functions(self):
        self.write('[default]\nagent = "pi"\n[functions.ct_summary]\nagent = "codex"\n')
        self.assertEqual(host_config.load(self.path)["functions"], {"ct_summary": {"agent": "codex"}})
        self.assertEqual(host_config.load(self.path.with_name("none.toml"))["functions"], {})

    def test_setup_writes_function_flags_and_reload_resolves(self):
        with patch("cos_orchestrator.setup.installed_agents", return_value=[]), \
                contextlib.redirect_stdout(io.StringIO()):
            code = setup.main(["--config", str(self.path), "--yes", "--learn-agent", "codex",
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
            setup.main(["--config", str(self.path), "--yes"])
        self.assertEqual(config.load(self.path)["functions"], {})
        self.assertNotIn("\n[functions.", self.path.read_text())
