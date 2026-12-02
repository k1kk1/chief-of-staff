"""CLI contract tests for the 6 core cos_memory commands."""
from __future__ import annotations

import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from types import SimpleNamespace
from unittest import mock

import helpers
from cos_memory import __version__, cli
from cos_memory.store import db


class CoreCliContractTest(helpers.MemoryCase):
    def test_only_6_core_subcommands_accepted_and_removed_commands_exit_2(self):
        for cmd in ("init", "discover", "ingest", "run", "status", "replay", "review",
                    "ct", "start", "hint", "judge-reject", "triage", "skills", "project"):
            with self.subTest(cmd=cmd):
                code, _, _ = self.cli(cmd)
                self.assertEqual(code, 2)
        for core in ("chat", "learn", "knowledge", "hook", "schedule", "backup"):
            code, out, _ = self.cli(core, "--help")
            self.assertEqual(code, 0)
            self.assertIn(core, out)

    def test_chat_view_and_chat_mcp_and_version(self):
        from cos_memory.chat.store import ensure_schema, put_body
        from cos_memory.chat.view import _ensure_leaves, ensure_schema as ensure_view_schema
        self.write_config()
        self.ok("chat", "sync")
        conn = self.db()
        ensure_schema(conn)
        ensure_view_schema(conn)
        now = "2026-01-01T00:00:00+00:00"
        conn.execute("INSERT INTO logs(log_id,agent,project,title,created_at,updated_at,total) "
                     "VALUES ('session:pi:test','pi','proj-a','synthetic',?,?,1)", (now, now))
        body = put_body(conn, "synthetic chat view")
        conn.execute("INSERT INTO messages VALUES ('session:pi:test',0,'user',?,'fixture','0','u1',?,?)",
                     (now, body, len("synthetic chat view")))
        _ensure_leaves(conn, "session:pi:test")
        conn.commit()

        view_out = self.ok("chat", "view", "session:pi:test", "--budget", "1024")
        self.assertIn('<memory log="session:pi:test" T=1', view_out)
        self.assertIn("0+1|synthetic chat view", view_out)
        self.assertEqual(self.cli("chat", "view", "session:pi:missing")[0], 1)

        requests = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "memory_view", "arguments": {}}},
        ]

        class _LockCheckingStdin(io.StringIO):
            def __init__(self, text: str, lock_path):
                super().__init__(text)
                self.lock_path = lock_path
                self.reads = 0

            def readline(self, size: int = -1) -> str:
                self.reads += 1
                if self.reads >= 2:
                    with db.WriterLock(self.lock_path):
                        pass
                return super().readline(size)

        source = _LockCheckingStdin("".join(json.dumps(req) + "\n" for req in requests), self.home / "lock")
        output = io.StringIO()
        with mock.patch("sys.stdin", source), mock.patch("sys.stdout", output):
            self.assertEqual(cli.main(["chat", "mcp", "--log", "session:pi:test"], prog="cos"), 0)
        self.assertGreaterEqual(source.reads, 2)
        replies = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual(replies[0]["result"]["serverInfo"]["name"], "cos-memory")
        self.assertIn("synthetic chat view", json.loads(replies[1]["result"]["content"][0]["text"])["text"])

        with mock.patch("cos_memory.chat.links.reconcile_task_workspaces", return_value=0) as rec:
            self.assertEqual(self.cli("chat", "sync")[0], 0)
        self.assertEqual(rec.call_count, 1)

        ver = self.cli("--version")
        self.assertEqual(ver[0], 0)
        self.assertIn(__version__, ver[1] + ver[2])

        (self.home / "memory.toml").unlink()
        self.assertEqual(self.cli("chat", "mcp", "--log", "session:pi:test")[0], 2)

    def test_chat_view_reserves_before_provider_and_tracks_daily_usage_in_cos_sqlite3(self):
        from cos_memory.chat.store import ensure_schema, put_body
        self.write_config()
        self.ok("chat", "sync")
        conn = self.db()
        ensure_schema(conn)
        now = "2026-01-01T00:00:00+00:00"
        conn.execute("INSERT INTO logs(log_id,agent,title,created_at,updated_at,total) "
                     "VALUES ('session:pi:cached','pi','synthetic',?,?,2)", (now, now))
        for seq, text in enumerate(("a" * 700, "b" * 700)):
            bid = put_body(conn, text)
            conn.execute("INSERT INTO messages VALUES ('session:pi:cached',?,'user',?,'fixture',?,?,?,?)",
                         (seq, now, str(seq), f"u{seq}", bid, len(text)))
        conn.commit()

        selected = SimpleNamespace(provider="pi", model="synthetic", effort=None)
        provider = SimpleNamespace(last_usage=(10, 3))

        def complete(_prompt):
            other = sqlite3.connect(self.home / "cos.sqlite3")
            try:
                reserved = other.execute("SELECT tokens FROM chat_summary_usage WHERE usage_date=?",
                                         (date.today().isoformat(),)).fetchone()[0]
                self.assertEqual(reserved, 200000)
            finally:
                other.close()
            provider.last_usage = (10, 3)
            return "synthetic summary"

        provider.complete = mock.Mock(side_effect=complete)
        with mock.patch("cos_memory.cli.select_function", return_value=selected), \
                mock.patch("cos_memory.review.provider.make_provider", return_value=provider):
            self.ok("chat", "view", "session:pi:cached", "--budget", "100")
            self.ok("chat", "view", "session:pi:cached", "--budget", "100")
        self.assertEqual(provider.complete.call_count, 1)
        self.assertEqual(
            self.scalar("SELECT tokens FROM chat_summary_usage WHERE usage_date=?", date.today().isoformat()),
            13,
        )

    def test_chat_sync_aggregates_unchanged_and_deferred_output(self):
        self.assertEqual(cli._format_chat_sync_line([]), "chat sync:")
        self.assertEqual(
            cli._format_chat_sync_line([
                {"log_id": f"session:pi:p{i}", "added": 0, "pending": 0} for i in range(757)
            ]),
            "chat sync: unchanged=757",
        )
        deferred_line = cli._format_chat_sync_line(
            [{"log_id": f"session:pi:p{i}", "added": 0, "pending": 0} for i in range(10)]
            + [{"log_id": None, "added": 0, "pending": None} for _ in range(650)]
        )
        self.assertEqual(deferred_line, "chat sync: unchanged=10 deferred=650")
        self.assertNotIn("None+0", deferred_line)
        self.assertNotIn("pending=None", deferred_line)
        mixed_line = cli._format_chat_sync_line([
            {"log_id": "session:pi:a", "added": 3, "pending": 0},
            {"log_id": "session:codex:b", "added": 1, "pending": 5},
            {"log_id": None, "added": 0, "pending": 4, "source_key": "claude_code:/tmp/x.jsonl"},
            {"log_id": "session:pi:c", "added": 0, "pending": 0},
            {"log_id": None, "added": 0, "pending": None},
        ])
        self.assertEqual(
            mixed_line,
            "chat sync: session:pi:a+3 pending=0 session:codex:b+1 pending=5 claude_code+0 pending=4 unchanged=1 deferred=1",
        )

        self.write_config()
        self.stage_claude([
            {"type": "user", "uuid": "u0", "sessionId": "agg-s", "cwd": helpers.PROJECT_A,
             "timestamp": "2026-01-01T00:00:00Z", "message": {"content": "hello sync"}},
        ], session="agg-s")
        first = self.ok("chat", "sync")
        self.assertIn("session:claude_code:agg-s+1 pending=0", first)
        second = self.ok("chat", "sync")
        self.assertEqual(second.strip(), "chat sync: unchanged=1")

    def test_writer_lock_and_unexpected_error_and_module_entry(self):
        self.write_config()
        self.ok("chat", "sync")
        with db.WriterLock(self.home / "lock"):
            for cmd in (["chat", "sync"], ["learn"], ["knowledge", "add", "fact", "--project", "proj-a"]):
                code, _, err = self.cli(*cmd)
                self.assertEqual(code, 3, cmd)
                self.assertIn("ロック", err)
            # Read-only commands still run while locked.
            self.assertEqual(self.cli("knowledge", "list")[0], 0)
        self.assertEqual(self.cli("chat", "sync")[0], 0)

        with mock.patch("cos_memory.cli.cmd_knowledge_list", side_effect=RuntimeError("boom")):
            # cmd_knowledge_list is already bound on parser defaults, so patch _open_db instead.
            pass
        with mock.patch("cos_memory.cli._open_db", side_effect=RuntimeError("boom")):
            code, _, err = self.cli("knowledge", "list")
            self.assertEqual(code, 1)
            self.assertNotIn("Traceback", err)
            with mock.patch.dict(os.environ, {"COS_MEMORY_DEBUG": "1"}):
                code2, _, err2 = self.cli("knowledge", "list")
            self.assertEqual(code2, 1)
            self.assertIn("Traceback", err2)

        with tempfile.TemporaryDirectory() as tmp:
            cos_dir = os.path.join(tmp, "cos")
            os.makedirs(cos_dir, mode=0o700)
            with open(os.path.join(cos_dir, "memory.toml"), "w", encoding="utf-8") as fh:
                fh.write('[general]\ntimezone = "UTC"\n[[projects]]\nid = "a"\npaths = ["/tmp/a"]\n')
            env = {**os.environ, "COS_HOME": cos_dir, "COS_MEMORY_HOME": cos_dir,
                   "PYTHONPATH": str(helpers.REPO / "src")}
            for args, expected in ((["--version"], 0), (["knowledge", "list"], 0), (["init"], 2)):
                proc = subprocess.run([sys.executable, "-m", "cos_memory", *args], env=env,
                                      capture_output=True, text=True, cwd=tmp)
                self.assertEqual(proc.returncode, expected, proc.stderr)
            self.assertTrue(os.path.exists(os.path.join(cos_dir, "cos.sqlite3")))


if __name__ == "__main__":
    unittest.main()
