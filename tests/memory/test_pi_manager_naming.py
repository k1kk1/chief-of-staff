import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / ".aidd" / "scripts"))
import pi_manager_naming as naming


class NamingTests(unittest.TestCase):
    def test_uses_lowest_unused_number_from_chat_and_terminal_titles(self):
        payload = {"ok": True, "result": {"agents": [
            {"title": "Pi Manager 1 | one"}, {"title": "Pi Manager 3 | three"},
            {"title": "Pi Manager 2 | old"}, {"title": "Pi Manager 8 - not managed"},
        ]}}
        self.assertEqual(naming.next_number(payload), 4)

    def test_title_is_derived_and_bounded(self):
        self.assertEqual(naming.make_title("/skill:aidd-dev-pi  AIDD-9: improve flow"), "AIDD-9: improve flow")
        self.assertLessEqual(len(naming.make_title("x" * 100)), 54)

    def test_prepare_uses_mock_orca_listing(self):
        with tempfile.TemporaryDirectory() as directory:
            mock = Path(directory) / "orca"
            mock.write_text("#!/bin/sh\nprintf '%s\\n' '{\"result\":{\"agents\":[{\"title\":\"Pi Manager 1 | old\"}]}}'\n")
            mock.chmod(0o755)
            env = dict(os.environ, PATH=f"{directory}:{os.environ['PATH']}")
            result = subprocess.run([sys.executable, str(ROOT / ".aidd/scripts/pi_manager_naming.py"), "prepare", "/skill:aidd-dev-pi AIDD-9: improve"], env=env, text=True, capture_output=True, check=True)
        self.assertEqual(result.stdout.strip(), "2\tPi Manager 2 | AIDD-9: improve")

    def test_shell_launch_then_renames_and_preserves_json_output_with_fake_orca(self):
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            mock = directory / "orca"
            log = directory / "calls.log"
            home = directory / "home"
            skill = home / ".claude" / "skills" / "aidd-dev"
            setup = home / ".claude" / "skills" / "aidd-setup" / "references"
            skill.mkdir(parents=True)
            setup.mkdir(parents=True)
            (skill / "SKILL.md").write_text("synthetic skill", encoding="utf-8")
            (setup / "adapters.md").write_text("synthetic adapter", encoding="utf-8")
            mock.write_text("""#!/bin/sh
printf '%s\\n' "$*" >> "$ORCA_CALL_LOG"
case "$1 $2" in
  'agent list') printf '%s\\n' '{"result":{"agents":[]}}' ;;
  'agent launch') printf '%s\\n' '{"result":{"outcome":{"kind":"structured","sessionId":"new-session","handle":"structured-agent-session-new-session"}}}' ;;
  *) exit 0 ;;
esac
""")
            mock.chmod(0o755)
            env = dict(os.environ, HOME=str(home), COS_HOME=str(home / ".cos"),
                       COS_MEMORY_HOME=str(home / ".memory"), PATH=f"{directory}:{os.environ['PATH']}",
                       ORCA_CALL_LOG=str(log))
            result = subprocess.run(["bash", str(ROOT / ".aidd/scripts/pi-manager.sh"), "AIDD-9: test"], cwd=ROOT, env=env, text=True, capture_output=True, check=True)
            self.assertEqual(result.stdout, '{"result":{"outcome":{"kind":"structured","sessionId":"new-session","handle":"structured-agent-session-new-session"}}}\n')
            calls = log.read_text().splitlines()
        self.assertEqual(len(calls), 3)
        self.assertIn("agent launch", calls[1])
        self.assertIn("--model openai/gpt-6.1-terra --effort medium", calls[1])
        self.assertIn("chat rename --session new-session --name Pi Manager 1 | AIDD-9: test --json", calls[2])

    def test_model_options_use_single_argument_and_reject_invalid_before_orca(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            home = base / "home"
            skill = home / ".claude/skills/aidd-dev/SKILL.md"
            adapter = home / ".claude/skills/aidd-setup/references/adapters.md"
            for path in (skill, adapter):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("synthetic")
            log = base / "calls.jsonl"
            mock = base / "orca"
            mock.write_text("#!/usr/bin/env python3\n"
                "import json, os, sys\n"
                "with open(os.environ['ORCA_CALL_LOG'], 'a') as f: f.write(json.dumps(sys.argv[1:]) + '\\n')\n"
                "if sys.argv[1:3] == ['agent', 'list']: print(json.dumps({'result': {'agents': [{'title': 'Pi Manager 1 | old'}]}}))\n"
                "elif sys.argv[1:3] == ['agent', 'launch']: print(json.dumps({'result': {'outcome': {'kind': 'structured', 'sessionId': 's'}}}))\n")
            mock.chmod(0o755)
            env = dict(os.environ, HOME=str(home), PATH=f"{base}:{os.environ['PATH']}", ORCA_CALL_LOG=str(log))
            script = str(ROOT / ".aidd/scripts/pi-manager.sh")
            for args in (["--model"], ["--model", ""], ["--model", "luna"],
                         ["--model", "openai/"], ["--model", "openai/a b"],
                         ["--model", "--"], ["--unknown"]):
                result = subprocess.run(["bash", script, *args], env=env, capture_output=True, text=True)
                self.assertNotEqual(result.returncode, 0, args)
                self.assertFalse(log.exists(), args)
            subprocess.run(["bash", script, "--model", "openai/gpt-6-luna", "--", "-AIDD-137"], env=env, capture_output=True, text=True, check=True)
            calls = [json.loads(line) for line in log.read_text().splitlines()]
            launch = calls[1]
            self.assertEqual(launch[launch.index('--model') + 1], 'openai/gpt-6-luna')
            self.assertIn('-AIDD-137', launch[launch.index('--prompt') + 1])
            self.assertIn('Pi Manager 2 | -AIDD-137 (gpt-6-luna)', calls[2])

    def test_renames_structured_chat_from_actual_launch_response(self):
        payload = json.dumps({"result": {"outcome": {"kind": "structured", "sessionId": "49edba9d-dbc9-4bc9-9c9b-7a83a09d98da", "handle": "structured-agent-session-49edba9d-dbc9-4bc9-9c9b-7a83a09d98da"}}})
        with patch.object(naming.subprocess, "run") as run:
            naming.rename_new_tab(payload, "Pi Manager 1 | test")
        self.assertEqual(run.call_args.args[0], ["orca", "chat", "rename", "--session", "49edba9d-dbc9-4bc9-9c9b-7a83a09d98da", "--name", "Pi Manager 1 | test", "--json"])

    def test_renames_structured_chat_from_nested_launch_envelope(self):
        payload = json.dumps({"result": {"launch": {"outcome": {"kind": "structured", "sessionId": "chat-session"}}}})
        with patch.object(naming.subprocess, "run") as run:
            naming.rename_new_tab(payload, "Pi Manager 1 | nested")
        self.assertEqual(run.call_args.args[0][4], "chat-session")

    def test_renames_terminal_using_handle(self):
        payload = json.dumps({"result": {"outcome": {"kind": "terminal", "handle": "term_1"}}})
        with patch.object(naming.subprocess, "run") as run:
            naming.rename_new_tab(payload, "Pi Manager 2 | test")
        self.assertEqual(run.call_args.args[0], ["orca", "terminal", "rename", "--terminal", "term_1", "--title", "Pi Manager 2 | test", "--json"])

    def test_missing_chat_identifier_is_clear_failure_without_rename(self):
        payload = json.dumps({"result": {"outcome": {"kind": "chat"}}})
        with patch.object(naming.subprocess, "run") as run:
            with self.assertRaisesRegex(RuntimeError, "no chat session ID"):
                naming.rename_new_tab(payload, "Pi Manager 1 | test")
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
