"""scope_mcp must not drop the stdio session on writer-lock contention.

Covers the two observed races: a hook `cos chat sync` holding the Memory writer lock while the
MCP server starts or serves, and an agent's version-negotiation probe that closes the first
server right away and starts a second one.
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

import helpers
from cos_memory.chat import scope_mcp
from cos_memory.store import db

INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}}
INITIALIZED = {"jsonrpc": "2.0", "method": "notifications/initialized"}
LIST = {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
CALL = {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "memory_logs", "arguments": {}}}


def _lines(*requests) -> str:
    return "".join(json.dumps(r) + "\n" for r in requests)


class WriterLockWaitTest(helpers.MemoryCase):
    def test_default_is_still_immediate_lock_busy(self):
        lock = self.home / "lock"
        with db.WriterLock(lock):
            started = time.monotonic()
            with self.assertRaises(db.LockBusy):
                with db.WriterLock(lock):
                    pass
            self.assertLess(time.monotonic() - started, 0.5)

    def test_wait_acquires_after_holder_releases_and_times_out_otherwise(self):
        lock = self.home / "lock"
        holder = db.WriterLock(lock).__enter__()
        threading.Timer(0.2, holder.__exit__, (None, None, None)).start()
        with db.WriterLock(lock, wait=5):
            pass
        with db.WriterLock(lock):
            started = time.monotonic()
            with self.assertRaises(db.LockBusy):
                with db.WriterLock(lock, wait=0.2):
                    pass
            self.assertGreaterEqual(time.monotonic() - started, 0.2)


class ScopeMCPLockTest(helpers.MemoryCase):
    def setUp(self) -> None:
        super().setUp()
        self.write_config()
        self.ok("chat", "sync")  # creates a current-schema DB the way the hook does
        self.lock = self.home / "lock"

    def _serve(self, text: str, *, wait: float = 0.1) -> tuple[int, list[dict]]:
        output = io.StringIO()
        with mock.patch.object(scope_mcp, "LOCK_WAIT_SECONDS", wait), \
                mock.patch("sys.stdin", io.StringIO(text)), mock.patch("sys.stdout", output):
            code = scope_mcp.main(["--scope", "full"])
        return code, [json.loads(line) for line in output.getvalue().splitlines()]

    def test_starts_and_negotiates_while_sync_holds_the_lock(self):
        with db.WriterLock(self.lock):
            code, replies = self._serve(_lines(INIT, INITIALIZED, LIST))
        self.assertEqual(code, 0)
        self.assertEqual([r["id"] for r in replies], [1, 2])
        self.assertEqual(replies[0]["result"]["serverInfo"]["name"], "cos-memory")
        self.assertEqual(len(replies[1]["result"]["tools"]), 6)

    def test_busy_tool_call_returns_tool_error_and_session_continues(self):
        holder = db.WriterLock(self.lock).__enter__()
        release_after_first_call = threading.Event()

        def stdin_lines(text):
            # The sync finishes only after the busy call was answered.
            for line in io.StringIO(text):
                yield line
                if json.loads(line).get("id") == 3:
                    holder.__exit__(None, None, None)
                    release_after_first_call.set()

        second = dict(CALL, id=4)
        output = io.StringIO()
        with mock.patch.object(scope_mcp, "LOCK_WAIT_SECONDS", 0.1), \
                mock.patch("sys.stdin", stdin_lines(_lines(INIT, CALL, second))), mock.patch("sys.stdout", output):
            code = scope_mcp.main(["--scope", "full"])
        self.assertTrue(release_after_first_call.is_set())
        self.assertEqual(code, 0)
        replies = {r["id"]: r for r in map(json.loads, output.getvalue().splitlines())}
        self.assertTrue(replies[3]["result"]["isError"])
        self.assertIn("busy", replies[3]["result"]["content"][0]["text"])
        self.assertNotIn("isError", replies[4]["result"])
        json.loads(replies[4]["result"]["content"][0]["text"])

    def test_tool_call_waits_for_a_short_sync_instead_of_failing(self):
        holder = db.WriterLock(self.lock).__enter__()
        threading.Timer(0.3, holder.__exit__, (None, None, None)).start()
        code, replies = self._serve(_lines(INIT, CALL), wait=5)
        self.assertEqual(code, 0)
        self.assertNotIn("isError", replies[1]["result"])

    def test_server_does_not_hold_the_lock_between_requests(self):
        with mock.patch.object(scope_mcp, "LOCK_WAIT_SECONDS", 0.1):
            server = scope_mcp._LockedServer(mock.Mock(handle=lambda r: {"ok": True}), self.lock)
            self.assertEqual(server.handle(CALL), {"ok": True})
        with db.WriterLock(self.lock):
            pass

    def test_first_start_on_missing_db_still_creates_it_under_the_lock(self):
        (self.home / "cos.sqlite3").unlink()
        code, replies = self._serve(_lines(INIT, CALL))
        self.assertEqual(code, 0)
        self.assertTrue((self.home / "cos.sqlite3").exists())
        self.assertNotIn("isError", replies[1]["result"])

    def test_newer_schema_is_rejected_without_lock(self):
        conn = self.db()
        conn.execute("UPDATE meta SET value='9999' WHERE key='schema_version'")
        conn.commit()
        conn.close()
        with db.WriterLock(self.lock):
            code, replies = self._serve(_lines(INIT))
        self.assertEqual(code, 1)
        self.assertEqual(replies, [])

    def test_version_probe_then_restart_while_sync_holds_the_lock(self):
        """Real processes: probe server closed immediately, second server started at once."""
        env = dict(os.environ, PYTHONPATH=str(helpers.REPO / "src"))
        cmd = [sys.executable, "-m", "cos_memory.chat.scope_mcp", "--scope", "full"]
        with db.WriterLock(self.lock):
            probe = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, text=True, env=env)
            second = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE, text=True, env=env)
            probe_out, probe_err = probe.communicate(_lines(INIT), timeout=30)
            second.stdin.write(_lines(INIT, INITIALIZED, LIST))
            second.stdin.flush()
            first_reply = json.loads(second.stdout.readline())
            list_reply = json.loads(second.stdout.readline())
        # Lock released (sync finished): the still-open session serves a tool call.
        second_out, second_err = second.communicate(_lines(CALL), timeout=30)
        self.assertEqual(probe.returncode, 0, probe_err)
        self.assertEqual(json.loads(probe_out)["id"], 1)
        self.assertEqual(second.returncode, 0, second_err)
        self.assertEqual(first_reply["id"], 1)
        self.assertEqual(len(list_reply["result"]["tools"]), 6)
        call_reply = json.loads(second_out)
        self.assertEqual(call_reply["id"], 3)
        self.assertNotIn("isError", call_reply["result"])


if __name__ == "__main__":
    unittest.main()
