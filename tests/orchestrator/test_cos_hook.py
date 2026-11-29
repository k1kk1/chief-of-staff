from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from cos_command import dispatcher
from tests.orchestrator.fake_codex import install as install_fake_codex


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

    def test_codex_global_hooks_mcp_status_uninstall_and_app_server_list(self):
        codex_home = self.home / ".codex"
        codex_home.mkdir()
        config = codex_home / "config.toml"
        original = '# global config\nmodel = "keep"\n[mcp_servers.user]\ncommand = "stay"\nargs = []\n'
        config.write_text(original, encoding="utf-8")
        hooks_file = codex_home / "hooks.json"
        original_hooks = {"hooks": {"OtherEvent": [{"hooks": []}]}, "preserve": "user value"}
        hooks_file.write_text(json.dumps(original_hooks), encoding="utf-8")
        code, output, err = self.run_cos("hook", "install", "codex")
        self.assertEqual(code, 0, err)
        self.assertIn("/hooks", output)
        self.assertTrue(hooks_file.is_file())
        hooks = json.loads(hooks_file.read_text())
        self.assertEqual(hooks["preserve"], "user value")
        self.assertEqual(hooks["hooks"]["OtherEvent"], [{"hooks": []}])
        self.assertTrue(hooks["hooks"]["SessionStart"])
        self.assertIn("# " + "cos-memory-managed-hook-v1", config.read_text())
        self.assertTrue(config.read_text().startswith(original))
        status_code, status_output, status_err = self.run_cos("hook", "status", "codex")
        self.assertEqual(status_code, 0, status_err)
        self.assertIn("installed=yes mcp=yes", status_output)
        self.assertIn("/hooks", status_output)
        project_code, _, project_err = self.run_cos("hook", "install", "codex", "--project-dir",
                                                     str(self.project))
        self.assertEqual(project_code, 0, project_err)
        project_hooks = self.project / ".codex/hooks.json"
        self.assertTrue(project_hooks.is_file())

        fake_bin = self.root / "fake-bin"
        executable = install_fake_codex(fake_bin)
        env = {**os.environ, "HOME": str(self.home), "CODEX_HOME": str(codex_home),
               "COS_FAKE_CODEX_PROJECT_TRUST": "true", "COS_FAKE_CODEX_HOOK_TRUST": "trusted"}
        request = {"method": "hooks/list", "id": 2, "params": {"cwds": [str(self.project)]}}
        process = subprocess.run([str(executable), "app-server", "--listen", "stdio://"], cwd=self.project,
                                 env=env, input=json.dumps({"method": "initialize", "id": 1}) + "\n" +
                                 json.dumps({"method": "initialized", "params": {}}) + "\n" +
                                 json.dumps(request) + "\n", text=True, capture_output=True, check=True)
        reply = next(json.loads(line) for line in process.stdout.splitlines()
                     if json.loads(line).get("id") == 2)
        listed = reply["result"]["data"][0]["hooks"]
        self.assertEqual(len(listed), 10)
        user_hooks = [item for item in listed if item["source"] == "user"]
        project_hooks_listed = [item for item in listed if item["source"] == "project"]
        self.assertEqual(len(user_hooks), 5)
        self.assertEqual(len(project_hooks_listed), 5)
        self.assertTrue(all(item["sourcePath"] == str(hooks_file.resolve()) for item in user_hooks))
        self.assertTrue(all(item["sourcePath"] == str(project_hooks.resolve()) for item in project_hooks_listed))

        project_uninstall, _, project_uninstall_err = self.run_cos(
            "hook", "uninstall", "codex", "--project-dir", str(self.project))
        self.assertEqual(project_uninstall, 0, project_uninstall_err)
        self.assertEqual(json.loads(project_hooks.read_text()), {})
        code, output, err = self.run_cos("hook", "uninstall", "codex")
        self.assertEqual(code, 0, err)
        self.assertIn("removed=yes", output)
        self.assertEqual(json.loads(hooks_file.read_text()), original_hooks)
        remaining = config.read_text(encoding="utf-8")
        self.assertIn('model = "keep"', remaining)
        self.assertIn('[mcp_servers.user]', remaining)
        self.assertNotIn("cos-memory-managed-hook-v1", remaining)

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
