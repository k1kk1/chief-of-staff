"""scope_mcp must not drop the stdio session on writer-lock contention.

Covers the two observed races: a hook `cos chat sync` holding the Memory writer lock while the
MCP server starts or serves, and an agent's version-negotiation probe that closes the first
server right away and starts a second one.
"""
from __future__ import annotations

import io
import json
import os
import queue
import sqlite3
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


PROC_TIMEOUT = 30


def _lines(*requests) -> str:
    return "".join(json.dumps(r) + "\n" for r in requests)


def _readline(proc: subprocess.Popen, timeout: float = PROC_TIMEOUT) -> str:
    """Read one stdout line with a deadline; kill the server instead of hanging the suite."""
    box: queue.Queue = queue.Queue()
    threading.Thread(target=lambda: box.put(proc.stdout.readline()), daemon=True).start()
    try:
        return box.get(timeout=timeout)
    except queue.Empty:
        proc.kill()
        proc.communicate(timeout=PROC_TIMEOUT)
        raise AssertionError(f"MCP server gave no reply within {timeout}s") from None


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
            probe_out, probe_err = probe.communicate(_lines(INIT), timeout=PROC_TIMEOUT)
            second.stdin.write(_lines(INIT, INITIALIZED, LIST))
            second.stdin.flush()
            self.addCleanup(lambda: second.poll() is None and second.kill())
            first_reply = json.loads(_readline(second))
            list_reply = json.loads(_readline(second))
        # Lock released (sync finished): the still-open session serves a tool call.
        second_out, second_err = second.communicate(_lines(CALL), timeout=PROC_TIMEOUT)
        self.assertEqual(probe.returncode, 0, probe_err)
        self.assertEqual(json.loads(probe_out)["id"], 1)
        self.assertEqual(second.returncode, 0, second_err)
        self.assertEqual(first_reply["id"], 1)
        self.assertEqual(len(list_reply["result"]["tools"]), 6)
        call_reply = json.loads(second_out)
        self.assertEqual(call_reply["id"], 3)
        self.assertNotIn("isError", call_reply["result"])


    # --- review follow-ups: non-WAL DB, old schema / concurrent migration, default wait, probes ---

    def _set_version(self, version: int) -> None:
        conn = self.db()
        conn.execute("UPDATE meta SET value=? WHERE key='schema_version'", (str(version),))
        conn.commit()

    def _version_and_mode(self) -> tuple[int, str]:
        conn = sqlite3.connect(self.home / "cos.sqlite3")
        try:
            return (int(conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0]),
                    conn.execute("PRAGMA journal_mode").fetchone()[0])
        finally:
            conn.close()

    def test_lock_free_open_never_changes_journal_mode(self):
        conn = sqlite3.connect(self.home / "cos.sqlite3")
        self.assertEqual(conn.execute("PRAGMA journal_mode=DELETE").fetchone()[0], "delete")
        conn.close()
        with db.WriterLock(self.lock):  # e.g. a sync is running: no switch to WAL without the lock
            code, replies = self._serve(_lines(INIT), wait=0.1)
            self.assertEqual((code, replies), (1, []))
            self.assertEqual(self._version_and_mode()[1], "delete")
        code, replies = self._serve(_lines(INIT, CALL))  # lock free: switches to WAL under the lock
        self.assertEqual(code, 0)
        self.assertNotIn("isError", replies[1]["result"])
        self.assertEqual(self._version_and_mode()[1], "wal")

    def test_old_schema_is_not_migrated_without_the_lock(self):
        from cos_memory.store.migrate import SCHEMA_VERSION
        self._set_version(SCHEMA_VERSION - 1)
        with db.WriterLock(self.lock):
            code, _ = self._serve(_lines(INIT), wait=0.1)
            self.assertEqual(code, 1)
            self.assertEqual(self._version_and_mode()[0], SCHEMA_VERSION - 1)
        code, replies = self._serve(_lines(INIT, CALL))
        self.assertEqual(code, 0)
        self.assertNotIn("isError", replies[1]["result"])
        self.assertEqual(self._version_and_mode()[0], SCHEMA_VERSION)

    def test_concurrent_migration_is_waited_for_and_not_repeated(self):
        from cos_memory import cli
        from cos_memory.config import resolve_paths
        from cos_memory.store.migrate import SCHEMA_VERSION
        self._set_version(SCHEMA_VERSION - 1)
        backups = self.home / "backups"
        before = len(list(backups.glob("*.sqlite3"))) if backups.exists() else 0
        holder = db.WriterLock(self.lock).__enter__()
        migrated = threading.Event()

        def other_process_migrates():
            try:
                time.sleep(0.3)
                cli._open_db(resolve_paths()).close()  # migrates (with backup) while holding the lock
                migrated.set()
            finally:
                holder.__exit__(None, None, None)

        worker = threading.Thread(target=other_process_migrates)
        worker.start()
        code, replies = self._serve(_lines(INIT, CALL), wait=10)
        worker.join(PROC_TIMEOUT)
        self.assertTrue(migrated.is_set())
        self.assertEqual(code, 0)
        self.assertNotIn("isError", replies[1]["result"])
        self.assertEqual(self._version_and_mode(), (SCHEMA_VERSION, "wal"))
        self.assertEqual(len(list(backups.glob("*.sqlite3"))), before + 1)  # one migration, one backup

    def test_default_lock_wait_is_ten_seconds_for_startup_and_tool_calls(self):
        self.assertEqual(scope_mcp.LOCK_WAIT_SECONDS, 10.0)
        self.assertEqual(scope_mcp._LockedServer(mock.Mock(), self.lock).wait, 10.0)
        (self.home / "cos.sqlite3").unlink()
        waits = []
        real = db.WriterLock

        def spy(path, *, wait=0.0):
            waits.append(wait)
            return real(path, wait=wait)

        with mock.patch.object(scope_mcp, "WriterLock", spy):
            scope_mcp.open_mcp_db(scope_mcp.resolve_paths()).close()
        self.assertEqual(waits, [10.0])

    def test_probe_exits_at_once_then_sequential_restarts_while_lock_is_held(self):
        env = dict(os.environ, PYTHONPATH=str(helpers.REPO / "src"))
        cmd = [sys.executable, "-m", "cos_memory.chat.scope_mcp", "--scope", "full"]
        with db.WriterLock(self.lock):
            for round_no in range(3):
                # Probe: stdin closed before any request, or killed right after initialize.
                probe = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE, text=True, env=env)
                if round_no == 2:
                    probe.stdin.write(_lines(INIT)); probe.stdin.flush()
                    self.assertEqual(json.loads(_readline(probe))["id"], 1)
                    probe.kill()
                    probe.communicate(timeout=PROC_TIMEOUT)
                else:
                    _, err = probe.communicate("", timeout=PROC_TIMEOUT)
                    self.assertEqual(probe.returncode, 0, err)
                restarted = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                             stderr=subprocess.PIPE, text=True, env=env)
                out, err = restarted.communicate(_lines(INIT, INITIALIZED, LIST), timeout=PROC_TIMEOUT)
                self.assertEqual(restarted.returncode, 0, err)
                self.assertEqual([json.loads(line)["id"] for line in out.splitlines()], [1, 2])
        self.assertEqual(self._version_and_mode()[1], "wal")


if __name__ == "__main__":
    unittest.main()
