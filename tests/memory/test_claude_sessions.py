from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cos_memory.conversation import claude_sessions


class ClaudeSessions(unittest.TestCase):
    def test_pending_record_rechecks_title_and_only_certifies_prefix(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            claude_sessions.register(home, {"session_id": "sid", "transcript_path": "/tmp/session.jsonl"}, "orca_session_id:manager")
            registry = home / "conversation" / "claude-sessions.json"
            record = json.loads(registry.read_text())["sessions"]["sid"]
            self.assertTrue(record["pending"])
            with mock.patch.object(claude_sessions, "_title", return_value="COS Orchestrator | Manager"):
                self.assertEqual(claude_sessions.certified_files(home), ["/tmp/session.jsonl"])
            with mock.patch.object(claude_sessions, "_title", side_effect=AssertionError("must stay offline")):
                self.assertEqual(claude_sessions.certified_files(home), ["/tmp/session.jsonl"])
            claude_sessions.register(home, {"session_id": "worker", "transcript_path": "/tmp/worker.jsonl"}, "orca_session_id:worker")
            with mock.patch.object(claude_sessions, "_title", return_value="Worker | AIDD"):
                self.assertEqual(claude_sessions.certified_files(home), ["/tmp/session.jsonl"])
            self.assertFalse(json.loads(registry.read_text())["sessions"]["worker"]["certified"])

    def test_unavailable_title_stays_pending_for_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            claude_sessions.register(home, {"session_id": "sid", "transcript_path": "/tmp/s.jsonl"}, "orca_session_id:manager")
            with mock.patch.object(claude_sessions, "_title", return_value=None):
                self.assertEqual(claude_sessions.certified_files(home), [])
            self.assertTrue(json.loads((home / "conversation" / "claude-sessions.json").read_text())["sessions"]["sid"]["pending"])
