"""Synthetic memory-entry tests; no real HOME, database, agent, or model is used."""
import io
import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from cos_memory.chat.entry import (MEMORY_VIEW_REMINDER, claude_settings, get_context, hook_mode,
                                   hook_output, log_id, mcp_config)


class MemoryEntryTest(unittest.TestCase):
    def test_sync_precedes_view_and_uses_session_identifier(self):
        calls = []

        def run(argv, **kwargs):
            calls.append((argv, kwargs))
            if "view" in argv:
                return subprocess.CompletedProcess(argv, 0, stdout="<memory>view</memory>", stderr="")
            return subprocess.CompletedProcess(argv, 0, stdout="synced", stderr="")

        with TemporaryDirectory() as home:
            self.assertEqual(get_context({"agent": "claude_code", "session_id": "s-1"}, run=run,
                                         mcp_call=lambda *_args: [], state_home=Path(home)),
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
        with TemporaryDirectory() as home:
            output = hook_output({"agent": "claude_code", "session_id": "s", "hook_event_name": "SessionStart",
                                  "source": "startup"}, run=run, limit=32, mcp_call=lambda *_args: [],
                                 state_home=Path(home))
        self.assertEqual(output["hookSpecificOutput"]["hookEventName"], "SessionStart")
        self.assertLessEqual(len(output["hookSpecificOutput"]["additionalContext"]), 32)

    def test_delta_cursor_excludes_own_log_and_overflow_requests_full_view(self):
        with TemporaryDirectory() as home:
            totals = {"session:pi:other": 2, "session:pi:self": 4}
            def mcp(_own, name, args):
                if name == "memory_logs":
                    return [{"log_id": key, "total": count} for key, count in totals.items()]
                return {"content": {"text": f"message-{args['id']}"}}
            def run(argv, **kwargs):
                return subprocess.CompletedProcess(argv, 0, "", "")
            event = {"agent": "pi", "session_id": "self", "hook_event_name": "UserPromptSubmit"}
            self.assertEqual(get_context(event, run=run, mcp_call=mcp, state_home=Path(home)), "")
            totals["session:pi:other"] = 10
            delta = get_context(event, run=run, mcp_call=mcp, state_home=Path(home), budget=100)
            self.assertIn("8 件", delta)
            self.assertIn("memory_view", delta)
            self.assertNotIn("session:pi:self", delta)

    def test_claude_event_modes_and_precompact_instruction(self):
        self.assertEqual(hook_mode({"hook_event_name": "SessionStart", "source": "startup"}), "full")
        self.assertEqual(hook_mode({"hook_event_name": "SessionStart", "source": "resume"}), "refresh")
        self.assertEqual(hook_mode({"hook_event_name": "UserPromptSubmit"}), "delta")
        self.assertEqual(hook_mode({"hook_event_name": "PreCompact"}), "refresh")
        with TemporaryDirectory() as home:
            run = lambda argv, **kwargs: subprocess.CompletedProcess(argv, 0, "", "")
            result = hook_output({"agent": "claude_code", "session_id": "s", "hook_event_name": "PreCompact"},
                                 run=run, mcp_call=lambda *_args: [], state_home=Path(home))
            self.assertIsInstance(result, str)
            self.assertIn("log と T", result)
            self.assertIn("memory_view", result)

    def test_synthetic_hook_payloads_are_emitted_as_json_or_precompact_text(self):
        from cos_memory.chat import entry
        startup = {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "full"}}
        with patch.object(entry, "hook_output", return_value=startup), \
                patch.object(entry.sys, "stdin", io.StringIO('{"session_id":"s","agent":"claude_code"}')), \
                patch.object(entry.sys, "stdout", new_callable=io.StringIO) as stdout:
            self.assertEqual(entry.main(["--hook"]), 0)
            self.assertEqual(json.loads(stdout.getvalue()), startup)
        directive = "preserve log and T; call memory_view"
        with patch.object(entry, "hook_output", return_value=directive), \
                patch.object(entry.sys, "stdin", io.StringIO('{"session_id":"s","agent":"claude_code"}')), \
                patch.object(entry.sys, "stdout", new_callable=io.StringIO) as stdout:
            self.assertEqual(entry.main(["--hook"]), 0)
            self.assertEqual(stdout.getvalue(), directive + "\n")

    def test_generated_claude_hooks_and_mcp_use_supported_commands(self):
        settings = claude_settings(["python3", "-m", "cos_memory.chat.entry", "--hook", "--agent", "claude_code"])
        self.assertEqual(set(settings["hooks"]), {"SessionStart", "UserPromptSubmit", "PreCompact"})
        self.assertEqual(len(settings["hooks"]["SessionStart"]), 5)
        self.assertIn("--agent claude_code", settings["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"])
        self.assertIn("fork", [hook["matcher"] for hook in settings["hooks"]["SessionStart"]])
        self.assertEqual(mcp_config("session:claude_code:s")["mcpServers"]["cos-memory"]["args"],
                         ["-m", "cos_memory", "chat", "mcp", "--log", "session:claude_code:s"])

    def test_bad_event_rejected_and_session_log_id_is_stable(self):
        with self.assertRaises(ValueError):
            get_context({"agent": "pi"}, run=Mock())
        self.assertEqual(log_id("pi", "session"), "session:pi:session")


if __name__ == "__main__":
    unittest.main()
