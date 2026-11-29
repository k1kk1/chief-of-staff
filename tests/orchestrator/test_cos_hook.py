from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cos_command import dispatcher


class CosHookCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.project = self.root / "project"
        self.project.mkdir()
        env = patch.dict(os.environ, {"HOME": str(self.home), "COS_MEMORY_HOME": str(self.root / "memory")})
        env.start()
        self.addCleanup(env.stop)

    def run_cos(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = dispatcher.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_global_pi_install_status_uninstall_preserve_settings_and_auth_fields(self):
        settings = self.home / ".pi/agent/settings.json"
        settings.parent.mkdir(parents=True)
        initial = {"extensions": ["user-extension.ts"], "mcp": {"servers": ["user"]},
                   "env": {"TOKEN": "synthetic-not-a-secret"}}
        settings.write_text(json.dumps(initial))
        self.assertEqual(self.run_cos("hook", "install", "pi")[0], 0)
        self.assertTrue(json.loads(settings.read_text())["extensions"][0] == "user-extension.ts")
        self.assertIn("installed=yes", self.run_cos("hook", "status", "pi")[1])
        self.assertEqual(self.run_cos("hook", "uninstall", "pi")[0], 0)
        self.assertEqual(json.loads(settings.read_text()), initial)

    def test_claude_project_install_and_uninstall_keep_global_and_other_hooks(self):
        global_settings = self.home / ".claude/settings.json"
        global_settings.parent.mkdir(parents=True)
        original = {"permissions": {"allow": ["Bash(ls)"]}, "env": {"AUTH": "synthetic"},
                    "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo user"}]}]}}
        global_settings.write_text(json.dumps(original))
        project_settings = self.project / ".claude/settings.local.json"
        project_settings.parent.mkdir(parents=True)
        project_settings.write_text(json.dumps(original))
        code, _, err = self.run_cos("hook", "install", "claude", "--session", "--project-dir", str(self.project))
        self.assertEqual(code, 0, err)
        installed = json.loads(project_settings.read_text())
        self.assertEqual(installed["permissions"], original["permissions"])
        self.assertEqual(installed["env"], original["env"])
        self.assertEqual(installed["hooks"]["Stop"], original["hooks"]["Stop"])
        self.assertIn("installed=yes", self.run_cos("hook", "status", "claude", "--project-dir", str(self.project))[1])
        self.assertEqual(self.run_cos("hook", "uninstall", "claude", "--session", "--project-dir", str(self.project))[0], 0)
        self.assertEqual(json.loads(project_settings.read_text()), original)
        self.assertEqual(json.loads(global_settings.read_text()), original)

    def test_installed_claude_command_targets_chat_entry_for_synthetic_events(self):
        from cos_memory.chat import entry
        code, _, err = self.run_cos("hook", "install", "claude", "--session")
        self.assertEqual(code, 0, err)
        settings = json.loads((self.home / ".claude/settings.json").read_text())
        commands = [hook["command"] for event in settings["hooks"].values()
                    for matcher in event for hook in matcher.get("hooks", [])]
        self.assertTrue(commands)
        self.assertTrue(all("cos_memory.chat.entry" in command and "--hook" in command for command in commands))
        self.assertTrue(all("--entry-role" in command and "worker" in command for command in commands))
        self.assertIn("installed=yes", self.run_cos("hook", "status", "claude")[1])

        event = {"session_id": "synthetic-session", "hook_event_name": "UserPromptSubmit"}
        output = io.StringIO()

        def fake_hook_output(value, *, deliver):
            deliver("synthetic context")
            return {"hookSpecificOutput": {"hookEventName": value["hook_event_name"],
                                            "additionalContext": "synthetic context"}}

        with (patch.object(entry, "hook_output", side_effect=fake_hook_output),
              patch("sys.stdout", output)):
            self.assertEqual(entry.main(["--hook", "--agent", "claude_code", "--event", json.dumps(event)]), 0)
        result = json.loads(output.getvalue())
        self.assertEqual(result["hookSpecificOutput"]["additionalContext"], "synthetic context")

    def test_codex_global_scope_is_rejected_without_settings_changes(self):
        code, _, err = self.run_cos("hook", "install", "codex")
        self.assertEqual(code, 2)
        self.assertIn("COS-owned project directory", err)
        self.assertFalse((self.home / ".codex").exists())
        self.assertFalse((self.home / ".claude").exists())
        self.assertFalse((self.home / ".pi").exists())

    def test_codex_project_hook_uses_codex_worker_entry_and_status_finds_it(self):
        code, _, err = self.run_cos("hook", "install", "codex", "--project-dir", str(self.project))
        self.assertEqual(code, 0, err)
        settings = json.loads((self.project / ".codex" / "hooks.json").read_text())
        commands = [hook["command"] for matchers in settings["hooks"].values()
                    for matcher in matchers for hook in matcher["hooks"]]
        self.assertTrue(commands)
        self.assertTrue(all("--agent codex" in command and "--entry-role worker" in command
                            for command in commands))
        self.assertIn("installed=yes", self.run_cos("hook", "status", "codex", "--project-dir",
                                                      str(self.project))[1])


if __name__ == "__main__":
    unittest.main()
