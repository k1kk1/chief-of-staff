"""AIDD-092: per-function agents reach cos setup, orchestrator start and delegate; legacy config keeps working."""
from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cos_command import dispatcher, start as cos_start
from cos_orchestrator import config
from cos_orchestrator.function_launch import launch_choice

LEGACY = {"default": {"agent": "pi"}, "agents": {"pi": {"model": "m1", "effort": "low"}, "claude": {"model": "c1"}},
          "projects": {"P": {"agent": "claude"}}, "functions": {}}


class LaunchChoiceTests(unittest.TestCase):
    def test_legacy_config_matches_old_resolution(self):
        for kwargs in ({}, {"agent": "claude"}, {"project_ids": ["P"]}, {"model": "x", "effort": "high"}):
            for function in ("orchestrator", "delegate"):
                self.assertEqual(launch_choice(LEGACY, function, **kwargs), config.resolve(LEGACY, **kwargs))

    def test_function_entry_applies_but_flag_and_project_win(self):
        cfg = {**LEGACY, "functions": {"delegate": {"agent": "codex", "model": "g", "effort": "high"},
                                       "orchestrator": {"agent": "hermes"}}}
        self.assertEqual(launch_choice(cfg, "orchestrator")["agent"], "hermes")
        self.assertEqual(launch_choice(cfg, "delegate"), {"agent": "codex", "model": "g", "effort": "high"})
        self.assertEqual(launch_choice(cfg, "delegate", project_ids=["P"])["agent"], "claude")
        self.assertEqual(launch_choice(cfg, "delegate", agent="pi", model="z")["model"], "z")

    def test_effort_without_model_is_dropped(self):
        cfg = {**LEGACY, "functions": {"orchestrator": {"agent": "codex"}}}
        self.assertEqual(launch_choice(cfg, "orchestrator", effort="high"),
                         {"agent": "codex", "model": None, "effort": None})


class SetupAndStartTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, {"HOME": str(self.root), "COS_HOME": str(self.root / "cos"),
                                      "COS_MEMORY_HOME": str(self.root / "mem")})
        env.start()
        self.addCleanup(env.stop)
        probe = patch("cos_orchestrator.setup.installed_agents", return_value=["pi"])  # Orca's default first
        probe.start()
        self.addCleanup(probe.stop)
        self.config = self.root / "cos" / "config.toml"

    def run_cos(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = dispatcher.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_setup_forwards_function_options_and_start_uses_them(self):
        code, _, err = self.run_cos("setup", "--yes", "--common-agent", "claude",
                                    "--orchestrator-agent", "codex", "--orchestrator-model", "gx",
                                    "--orchestrator-effort", "high", "--delegate-agent", "hermes")
        self.assertEqual(code, 0, err)
        loaded = config.load(self.config)
        self.assertEqual(loaded["functions"], {"default": {"agent": "claude"},
                         "orchestrator": {"agent": "codex", "model": "gx", "effort": "high"},
                         "delegate": {"agent": "hermes"}})
        self.assertEqual(loaded["default"], {"agent": "pi"})  # legacy table untouched
        code, out, err = self.run_cos("start", "--global", "--host", "orca", "--print")
        self.assertEqual(code, 0, err)
        shown = json.loads(out)
        self.assertEqual(shown["title"], "COS Orchestrator | 全体")
        self.assertEqual(shown["argv"][shown["argv"].index("--agent") + 1], "codex")
        self.assertIn("gx", shown["argv"])

    def test_start_flag_beats_function_setting(self):
        self.run_cos("setup", "--yes", "--orchestrator-agent", "codex")
        code, out, _ = self.run_cos("start", "--global", "--host", "orca", "--agent", "claude", "--print")
        self.assertEqual(code, 0)
        argv = json.loads(out)["argv"]
        self.assertEqual(argv[argv.index("--agent") + 1], "claude")

    def test_setup_without_function_options_writes_legacy_only(self):
        self.assertEqual(self.run_cos("setup", "--yes")[0], 0)
        self.assertEqual(config.load(self.config)["functions"], {})

    def test_setup_rejects_unsupported_function_agent(self):
        code, _, err = self.run_cos("setup", "--yes", "--orchestrator-agent", "apple-fm")
        self.assertNotEqual(code, 0)
        self.assertFalse(self.config.exists())


if __name__ == "__main__":
    unittest.main()


class LegacyOpenAgentIdLaunchTests(unittest.TestCase):
    def cfg(self, **over):
        base = {"default": {"agent": "pi"}, "agents": {}, "projects": {}, "functions": {}, "source": None}
        base.update(over)
        return base

    def test_cli_project_and_default_keep_arbitrary_agent_ids(self):
        for function in ("orchestrator", "delegate"):
            self.assertEqual(launch_choice(self.cfg(), function, agent="gemini")["agent"], "gemini")
            projects = {"p1": {"agent": "gemini"}}
            self.assertEqual(launch_choice(self.cfg(projects=projects), function, project_ids=["p1"])["agent"], "gemini")
            self.assertEqual(launch_choice(self.cfg(default={"agent": "gemini"}), function)["agent"], "gemini")
