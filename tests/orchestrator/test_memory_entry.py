"""Synthetic memory-entry tests; no real HOME, database, agent, or model is used."""
import json
import subprocess
import unittest
from unittest.mock import Mock

from cos_memory.chat.entry import claude_settings, get_context, hook_output, log_id, mcp_config
from cos_orchestrator.start import entry_prompt


class MemoryEntryTest(unittest.TestCase):
    def test_sync_precedes_view_and_uses_session_identifier(self):
        calls = []

        def run(argv, **kwargs):
            calls.append((argv, kwargs))
            if "view" in argv:
                return subprocess.CompletedProcess(argv, 0, stdout="<memory>view</memory>", stderr="")
            return subprocess.CompletedProcess(argv, 0, stdout="synced", stderr="")

        self.assertEqual(get_context({"agent": "claude_code", "session_id": "s-1"}, run=run),
                         "<memory>view</memory>")
        self.assertEqual(calls[0][0][-2:], ["chat", "sync"])
        self.assertEqual(calls[1][0][5], "session:claude_code:s-1")

    def test_empty_session_is_valid_and_hook_is_limited(self):
        run = Mock(side_effect=[subprocess.CompletedProcess([], 0, "", ""),
                               subprocess.CompletedProcess([], 1, "", "chat view: failed: ValueError")])
        self.assertEqual(get_context({"agent": "pi", "session": "empty"}, run=run), "")
        big = "x" * 200
        run = Mock(side_effect=[subprocess.CompletedProcess([], 0, "", ""),
                               subprocess.CompletedProcess([], 0, big, "")])
        output = hook_output({"agent": "claude_code", "session_id": "s", "hook_event_name": "UserPromptSubmit"},
                             run=run, limit=32)
        self.assertEqual(output["hookSpecificOutput"]["hookEventName"], "UserPromptSubmit")
        self.assertLessEqual(len(output["hookSpecificOutput"]["additionalContext"]), 32)

    def test_generated_claude_hooks_and_mcp_use_supported_commands(self):
        settings = claude_settings(["python3", "-m", "cos_memory.chat.entry", "--hook", "--agent", "claude_code"])
        self.assertEqual(set(settings["hooks"]), {"SessionStart", "UserPromptSubmit"})
        self.assertEqual(len(settings["hooks"]["SessionStart"]), 5)
        self.assertIn("--agent claude_code", settings["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"])
        self.assertEqual(mcp_config("session:claude_code:s")["mcpServers"]["cos-memory"]["args"],
                         ["-m", "cos_memory", "chat", "mcp", "--log", "session:claude_code:s"])

    def test_bad_event_rejected_and_startup_does_not_read_index(self):
        with self.assertRaises(ValueError):
            get_context({"agent": "pi"}, run=Mock())
        self.assertNotIn("index.md", entry_prompt())
        self.assertEqual(log_id("pi", "session"), "session:pi:session")


if __name__ == "__main__":
    unittest.main()
