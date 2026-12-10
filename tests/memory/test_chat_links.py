"""Tests for references between conversations."""
from __future__ import annotations

import sqlite3
import unittest

from cos_memory.chat.links import attach, from_leaf, resolve_candidates
from cos_memory.store.schema import create_schema


class ChatLinksTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        create_schema(self.db)

    def test_pending_refs_and_return_sender_and_target_resolution(self):
        source = "session:claude_code:manager"
        a, b = "session:codex:a", "session:codex:b"
        for candidate in (a, a, b, None, None):
            attach(self.db, source, 0, target_log=None, ref_type="delegate", candidate=candidate)
        self.assertEqual(len(from_leaf(self.db, source, 0)), 3)
        self.db.execute("INSERT INTO logs(log_id,agent,title,created_at,updated_at) VALUES (?,'codex','a','now','now')", (a,))
        resolve_candidates(self.db)
        self.assertCountEqual([(r["target_log_id"], r["candidate"]) for r in from_leaf(self.db, source, 0)],
                              [(a, a), (None, b), (None, None)])

        # Sender-based resolution stays unlinked while ambiguous, links once unique.
        for log_id in ("session:codex:x", "session:codex:sub:x"):
            self.db.execute("INSERT INTO logs(log_id,agent,title,created_at,updated_at) VALUES (?,'codex','x','now','now')", (log_id,))
        attach(self.db, "ret-src", 0, target_log=None, ref_type="return", candidate="session:codex:x", origin="sender")
        resolve_candidates(self.db)
        self.assertEqual(from_leaf(self.db, "ret-src", 0)[0]["state"], "unlinked")
        self.db.execute("DELETE FROM logs WHERE log_id='session:codex:sub:x'")
        resolve_candidates(self.db)
        self.assertEqual(from_leaf(self.db, "ret-src", 0)[0]["target_log_id"], "session:codex:x")

        # Explicit target takes precedence over ambiguous sender.
        self.db.execute("INSERT INTO logs(log_id,agent,title,created_at,updated_at) VALUES ('session:codex:sub:x','codex','x','now','now')")
        attach(self.db, "exp-src", 0, target_log=None, ref_type="return", candidate="session:codex:x", origin="sender")
        attach(self.db, "exp-src", 0, target_log=None, ref_type="return", candidate="session:codex:x", origin="target")
        resolve_candidates(self.db)
        self.assertEqual(from_leaf(self.db, "exp-src", 0)[0]["target_log_id"], "session:codex:x")


if __name__ == "__main__":
    unittest.main()
