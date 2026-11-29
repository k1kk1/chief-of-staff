"""Synthetic memory-entry tests; no real HOME, database, agent, or model is used."""
import io
import json
import os
import sqlite3
import subprocess
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from cos_memory.chat import entry
from cos_memory.chat.entry import (claude_settings, get_context, hook_mode, hook_output, log_id,
                                   mcp_config)


class MemoryEntryTest(unittest.TestCase):
    def setUp(self):
        self._home = TemporaryDirectory()
        self.addCleanup(self._home.cleanup)
        home = Path(self._home.name)
        self._env = patch.dict(os.environ, {"HOME": str(home), "COS_HOME": str(home / ".cos"),
                                            "COS_MEMORY_HOME": str(home / ".memory")})
        self._env.start()
        self.addCleanup(self._env.stop)

    def test_codex_session_and_prompt_hook_outputs_use_additional_context_wire_shape(self):
        for event_name in ("SessionStart", "UserPromptSubmit"):
            with self.subTest(event=event_name):
                output = entry._hook_result({"hook_event_name": event_name}, "synthetic context")
                self.assertEqual(output, {"hookSpecificOutput": {
                    "hookEventName": event_name, "additionalContext": "synthetic context"}})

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

    @staticmethod
    def _make_db(path, rows):
        conn = sqlite3.connect(path)
        conn.execute("CREATE TABLE messages(log_id TEXT,seq INTEGER,occurred_at TEXT,source_id TEXT,source_uid TEXT)")
        conn.executemany("INSERT INTO messages VALUES(?,?,?,?,?)", rows)
        conn.commit()
        conn.close()

    @staticmethod
    def _run(_argv, **_kwargs):
        return subprocess.CompletedProcess([], 0, "", "")

    def test_resequence_delta_uses_source_identity_not_seq_and_repeat_is_empty(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            db = root / "memory.sqlite"
            rows = [
                ("other", 0, "2025-02-02T00:00:00Z", "source-a", "uid-a"),
                ("other", 1, "2025-02-03T00:00:00Z", "source-a", "uid-b"),
                ("session:pi:self", 0, "2025-02-02T00:00:00Z", "own-source", "own-uid"),
                ("hidden", 0, "2025-02-02T00:00:00Z", "hidden-source", "hidden-uid"),
            ]
            self._make_db(db, rows)
            zoomed = []
            def mcp(_own, name, args):
                if name == "memory_logs":
                    return [{"log_id": "other", "total": 2}, {"log_id": "session:pi:self", "total": 1}]
                zoomed.append((args["log"], args["id"]))
                return {"content": {"text": f"body-at-{args['id']}"}}
            event = {"agent": "pi", "session_id": "self", "mode": "full"}
            self.assertEqual(get_context(event, run=self._run, mcp_call=mcp, state_home=root,
                                         database=db), "")
            event["mode"] = "delta"
            conn = sqlite3.connect(db)
            conn.execute("INSERT INTO messages VALUES(?,?,?,?,?)",
                         ("other", 2, "2025-02-01T00:00:00Z", "source-a", "uid-late"))
            conn.execute("UPDATE messages SET seq=3 WHERE source_uid='uid-b'")
            conn.execute("UPDATE messages SET seq=2 WHERE source_uid='uid-a'")
            conn.execute("UPDATE messages SET seq=0 WHERE source_uid='uid-late'")
            conn.commit()
            conn.close()
            zoomed.clear()
            delta = get_context(event, run=self._run, mcp_call=mcp, state_home=root, database=db)
            self.assertEqual(zoomed, [("other", 0)])
            self.assertIn("body-at-0", delta)
            self.assertNotIn("hidden", delta)
            self.assertEqual(get_context(event, run=self._run, mcp_call=mcp, state_home=root,
                                         database=db), "")
            self.assertEqual(zoomed, [("other", 0)])
            cursor = entry._read_cursor(entry.cursor_path("self", home=root))
            self.assertNotIn("hidden", cursor)

    def test_concurrent_resequence_during_zoom_fails_closed_and_retries_by_identity(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            db = root / "memory.sqlite"
            self._make_db(db, [("other", 0, "2025-02-02", "src", "uid-old")])
            logs = [{"log_id": "other", "total": 1}]
            event = {"agent": "pi", "session_id": "resequenced", "mode": "delta"}
            def run(_argv, **_kwargs):
                return subprocess.CompletedProcess([], 0, "", "")
            def mcp(_own, name, args):
                if name == "memory_logs": return list(logs)
                return {"content": {"text": f"body-{args['id']}"}}
            get_context(event, run=run, mcp_call=mcp, state_home=root, database=db)
            conn = sqlite3.connect(db)
            conn.execute("INSERT INTO messages VALUES(?,?,?,?,?)", ("other", 1, "2025-02-01", "src", "uid-late"))
            conn.commit()
            conn.close()
            logs[0]["total"] = 2
            changed = False
            def racing_mcp(_own, name, args):
                nonlocal changed
                if name == "memory_logs": return list(logs)
                if not changed:
                    conn = sqlite3.connect(db)
                    conn.execute("UPDATE messages SET seq=2 WHERE source_uid='uid-late'")
                    conn.execute("UPDATE messages SET seq=1 WHERE source_uid='uid-old'")
                    conn.execute("UPDATE messages SET seq=0 WHERE source_uid='uid-late'")
                    conn.commit()
                    conn.close()
                    changed = True
                return {"content": {"text": f"body-{args['id']}"}}
            with self.assertRaisesRegex(RuntimeError, "reseq"):
                get_context(event, run=run, mcp_call=racing_mcp, state_home=root, database=db)
            self.assertEqual(get_context(event, run=run, mcp_call=mcp, state_home=root,
                                         database=db), "other 0|body-0")

    def test_empty_session_cursor_persists_initialized_empty_snapshot(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            db = root / "memory.sqlite"
            self._make_db(db, [])
            logs = []
            def mcp(_own, name, args):
                if name == "memory_logs": return list(logs)
                return {"content": {"text": "new"}}
            event = {"agent": "pi", "session_id": "empty", "mode": "delta"}
            self.assertEqual(get_context(event, run=self._run, mcp_call=mcp, state_home=root, database=db), "")
            self.assertEqual(entry._read_cursor(entry.cursor_path("empty", home=root)), {})
            conn = sqlite3.connect(db)
            conn.execute("INSERT INTO messages VALUES(?,?,?,?,?)", ("other", 0, None, "src", "uid-new"))
            conn.commit()
            conn.close()
            logs.append({"log_id": "other", "total": 1})
            self.assertEqual(get_context(event, run=self._run, mcp_call=mcp, state_home=root, database=db), "other 0|new")
            event["session_id"] = "first-prompt"
            self.assertEqual(get_context(event, run=self._run, mcp_call=mcp, state_home=root,
                                         database=db), "other 0|new")

    def test_cursor_capacity_atomic_write_and_permissions(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "entry-cursors" / "one.json"
            entry._write_cursor(path, {"log": {"a" * 64}})
            original = path.read_bytes()
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)
            with self.assertRaises(entry.CursorStateError):
                entry._write_cursor(path, {"log": {"a" * 64, "b" * 64}}, max_bytes=10)
            self.assertEqual(path.read_bytes(), original)
            with patch.object(entry.os, "replace", side_effect=OSError("synthetic rename failure")):
                with self.assertRaises(OSError):
                    entry._write_cursor(path, {"log": {"c" * 64}})
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(list(path.parent.glob("*.tmp")), [])

    def test_failed_cursor_replace_does_not_advance_and_next_hook_retries(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            db = root / "memory.sqlite"
            self._make_db(db, [("other", 0, None, "src", "uid-old")])
            logs = [{"log_id": "other", "total": 1}]
            def mcp(_own, name, args):
                if name == "memory_logs": return list(logs)
                return {"content": {"text": f"body-{args['id']}"}}
            event = {"agent": "pi", "session_id": "retry", "mode": "delta"}
            get_context(event, run=self._run, mcp_call=mcp, state_home=root, database=db)
            conn = sqlite3.connect(db)
            conn.execute("INSERT INTO messages VALUES(?,?,?,?,?)", ("other", 1, None, "src", "uid-new"))
            conn.commit()
            conn.close()
            logs[0]["total"] = 2
            with self.assertRaises(OSError):
                get_context(event, run=self._run, mcp_call=mcp, state_home=root, database=db,
                            deliver=lambda _output: (_ for _ in ()).throw(OSError("synthetic stdout failure")))
            with patch.object(entry.os, "replace", side_effect=OSError("synthetic replace failure")):
                with self.assertRaises(OSError):
                    get_context(event, run=self._run, mcp_call=mcp, state_home=root, database=db)
            self.assertEqual(get_context(event, run=self._run, mcp_call=mcp, state_home=root,
                                         database=db), "other 1|body-1")

    def test_notification_budget_reports_omitted_count_and_marks_fallback(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            db = root / "memory.sqlite"
            self._make_db(db, [])
            logs = []
            def mcp(_own, name, args):
                if name == "memory_logs": return list(logs)
                return {"content": {"text": "x" * 200}}
            event = {"agent": "pi", "session_id": "limited", "mode": "delta"}
            get_context(event, run=self._run, mcp_call=mcp, state_home=root, database=db)
            conn = sqlite3.connect(db)
            conn.executemany("INSERT INTO messages VALUES(?,?,?,?,?)", [
                ("other", 0, None, "src", "uid-0"), ("other", 1, None, "src", "uid-1")])
            conn.commit()
            conn.close()
            logs.append({"log_id": "other", "total": 2})
            delta = get_context(event, run=self._run, mcp_call=mcp, state_home=root, database=db, budget=64)
            self.assertLessEqual(len(delta), 64)
            self.assertIn("2 件", delta)
            self.assertIn("memory_view", delta)
            self.assertEqual(get_context(event, run=self._run, mcp_call=mcp, state_home=root,
                                         database=db, budget=64), "")

    def test_concurrent_hooks_serialize_cursor_and_emit_each_identity_once(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            db = root / "memory.sqlite"
            self._make_db(db, [("other", 0, None, "src", "uid-old")])
            logs = [{"log_id": "other", "total": 1}]
            def mcp(_own, name, args):
                if name == "memory_logs": return list(logs)
                return {"content": {"text": f"body-{args['id']}"}}
            event = {"agent": "pi", "session_id": "concurrent", "mode": "full"}
            get_context(event, run=lambda *_a, **_kw: subprocess.CompletedProcess([], 0, "view", ""),
                        mcp_call=mcp, state_home=root, database=db)
            conn = sqlite3.connect(db)
            conn.execute("INSERT INTO messages VALUES(?,?,?,?,?)", ("other", 1, None, "src", "uid-new"))
            conn.commit()
            conn.close()
            logs[0]["total"] = 2
            event["mode"] = "delta"
            delivered = []
            def invoke(_):
                return get_context(event, run=self._run, mcp_call=mcp, state_home=root, database=db,
                                   deliver=delivered.append)
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(invoke, range(2)))
            self.assertEqual(sum(bool(result) for result in results), 1)
            self.assertEqual([result for result in results if result], ["other 1|body-1"])
            self.assertEqual(sorted(delivered), ["", "other 1|body-1"])
            lock_path = entry.cursor_path("concurrent", home=root).with_suffix(".lock")
            self.assertEqual(lock_path.stat().st_mode & 0o777, 0o600)


    def test_entry_policy_uses_shared_cos_memory_parser_for_role_config(self):
        cos_home = Path(os.environ["COS_HOME"])
        cos_home.mkdir(parents=True)
        (cos_home / "config.toml").write_text(
            '[memory_entry.project]\nview = false\nmap = true\ndelta = false\nmap_limit = 3\n',
            encoding="utf-8")
        self.assertEqual(entry.entry_policy({"entry_role": "project"}),
                         {"view": False, "map": True, "delta": False, "map_limit": 3})

    def test_role_policy_disables_worker_delta_after_sync(self):
        calls = []
        def run(command, **kwargs):
            calls.append(command)
            return subprocess.CompletedProcess(command, 0, "", "")
        with TemporaryDirectory() as temp:
            root = Path(temp)
            with patch("cos_memory.chat.entry.entry_policy", return_value={
                    "view": True, "map": False, "delta": False, "map_limit": 20}):
                output = get_context({"agent": "pi", "session": "worker", "mode": "delta",
                                      "entry_role": "worker"}, run=run,
                                     state_home=root, database=root / "memory.sqlite")
        self.assertEqual(output, "")
        self.assertEqual(len(calls), 1)
        self.assertIn("sync", calls[0])

    def test_resume_map_honors_view_toggle_and_limit_without_persisting_map(self):
        calls = []
        def run(command, **kwargs):
            calls.append(command)
            return subprocess.CompletedProcess(command, 0, "unused view", "")
        logs = [
            {"log_id": "log-new", "agent": "codex", "title": "Latest", "updated_at": "2026-11-28", "total": 7},
            {"log_id": "log-old", "agent": "pi", "title": "Older", "updated_at": "2026-11-27", "total": 3},
        ]
        mcp_calls = []
        def mcp(own, name, args):
            mcp_calls.append((own, name, args))
            return logs
        with TemporaryDirectory() as temp:
            root = Path(temp)
            with patch("cos_memory.chat.entry.entry_policy", return_value={
                    "view": False, "map": True, "delta": False, "map_limit": 1}):
                output = get_context({"agent": "pi", "session": "resume", "hook_event_name": "SessionStart",
                                      "source": "resume", "mode": "refresh", "entry_role": "project"},
                                     run=run, mcp_call=mcp, state_home=root,
                                     database=root / "memory.sqlite")
            self.assertFalse(list(root.rglob("*.map")))
        self.assertIn("<conversation map count=1>", output)
        self.assertIn("log-new | codex | Latest | updated=2026-11-28 | T=7", output)
        self.assertNotIn("log-old", output)
        self.assertNotIn("unused view", output)
        self.assertFalse(any(command[-2:] == ["chat", "view"] for command in calls))
        self.assertEqual(len(mcp_calls), 1)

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
        def emit_while_locked(event, *, deliver):
            deliver("incremental")
            return entry._hook_result(event, "incremental")
        with patch.object(entry, "hook_output", side_effect=emit_while_locked), \
                patch.object(entry.sys, "stdin", io.StringIO('{"session_id":"s","agent":"claude_code","hook_event_name":"UserPromptSubmit"}')), \
                patch.object(entry.sys, "stdout", new_callable=io.StringIO) as stdout:
            self.assertEqual(entry.main(["--hook"]), 0)
            self.assertEqual(json.loads(stdout.getvalue()), entry._hook_result(
                {"hook_event_name": "UserPromptSubmit"}, "incremental"))
            self.assertEqual(len(stdout.getvalue().splitlines()), 1)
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
