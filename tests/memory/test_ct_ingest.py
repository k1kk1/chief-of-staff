"""ct ingest：Hermes 風の合成 DB から連番・葉・親を作る（AIDD-063 受け入れ条件1。実データ・本番の ~/.hermes には触れない）。"""

from __future__ import annotations

import json
import sqlite3
import unittest
from pathlib import Path
from unittest import mock

from helpers import CompanionCase

from cos_memory.store.db import WriterLock

T0 = 1_780_000_000.0   # 合成の timestamp（UNIX 秒）
SECRET = "sk-abcdefghijklmnopqrstuvwxyz0123"


def hermes_db(path: Path, *, wal: bool = True) -> sqlite3.Connection:
    """実際の列名の合成 Hermes DB（messages・sessions）を作って接続を返す。"""
    conn = sqlite3.connect(path, isolation_level=None)
    if wal:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA wal_autocheckpoint=0")
    conn.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT, cwd TEXT)")
    conn.execute("""CREATE TABLE messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, role TEXT, content TEXT, tool_calls TEXT,
        tool_call_id TEXT, tool_name TEXT, timestamp REAL, active INTEGER DEFAULT 1, compacted INTEGER DEFAULT 0,
        _compressed_summary INTEGER DEFAULT 0, message_uid TEXT)""")
    return conn


def add_session(conn, sid="s1", source="local"):
    conn.execute("INSERT INTO sessions (id,source,cwd) VALUES (?,?,'/x')", (sid, source))


def add_msg(conn, uid, role, content, *, sid="s1", ts=0.0, tool_calls=None, compressed=0, tool_name=None):
    conn.execute(
        "INSERT INTO messages (session_id,role,content,tool_calls,timestamp,_compressed_summary,message_uid,tool_name) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (sid, role, content, json.dumps(tool_calls) if tool_calls is not None else None, T0 + ts, compressed, uid, tool_name))


def terminal(command: str) -> dict:
    return {"call_id": "c1", "function": {"name": "terminal", "arguments": json.dumps({"command": command})}}


class CtCase(CompanionCase):
    def setUp(self) -> None:
        super().setUp()
        self.hdb = self.root / "hdb.db"
        self.h = hermes_db(self.hdb)
        self.addCleanup(self.h.close)
        add_session(self.h)

    def ready_ct(self, extra_conv: str = "") -> None:
        self.init(extra=f'\n[conversation]\nhermes_db = {json.dumps(str(self.hdb))}\n{extra_conv}')

    def items(self):
        return self.q("SELECT * FROM ct_items ORDER BY seq")

    def node(self, level, idx):
        rows = self.q("SELECT * FROM ct_nodes WHERE level=? AND idx=?", level, idx)
        return rows[0] if rows else None


class IngestBasics(CtCase):
    def test_two_runs_add_nothing_and_seq_has_no_gap(self):    # 受け入れ条件1
        add_session(self.h, "sub", "subagent")
        add_msg(self.h, "u1", "user", "最初の依頼", ts=1)
        add_msg(self.h, "u1", "user", "最初の依頼", ts=1.5)                       # 同じ message_uid の重複行
        add_msg(self.h, "a1", "assistant", "了解しました", ts=2)
        add_msg(self.h, "c1", "user", "[CONTEXT COMPACTION] 要約…", ts=3)          # 圧縮の要約（接頭辞）
        add_msg(self.h, "c2", "assistant", "要約本文", ts=4, compressed=1)          # 圧縮の要約（列）
        add_msg(self.h, "x1", "assistant", "サブの発言", sid="sub", ts=5)           # 対象外のセッション
        add_msg(self.h, "t1", "tool", "TOOLSECRET-出力", ts=6, tool_name="terminal")  # tool の本文は取り込まない
        add_msg(self.h, "u2", "user", "二つ目の依頼", ts=7)
        self.ready_ct()
        first = self.ok("ct", "ingest")
        self.assertIn("new=3", first)
        before = self.q("SELECT seq,message_uid FROM ct_items ORDER BY seq")
        self.assertEqual([r["seq"] for r in before], [0, 1, 2])
        self.assertEqual([r["message_uid"] for r in before], ["u1", "a1", "u2"])
        second = self.ok("ct", "ingest")
        self.assertIn("new=0", second)
        self.assertEqual(self.q("SELECT seq,message_uid FROM ct_items ORDER BY seq"), before)
        self.ok("ct", "ingest", "--full")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM ct_items"), 3)
        self.assertNotIn("最初の依頼", first)                                      # 件数だけ表示し本文は出さない

    def test_adopts_first_row_and_skips_empty_first_version(self):
        add_msg(self.h, "u1", "user", "最初の版", ts=1)
        add_msg(self.h, "u1", "user", "後の版", ts=2)
        add_msg(self.h, "u2", "user", "   ", ts=3)
        add_msg(self.h, "u2", "user", "空の後に出た版", ts=4)                       # 採った版が空なら項目なし
        self.ready_ct()
        out = self.ok("ct", "ingest")
        self.assertEqual([r["message_uid"] for r in self.items()], ["u1"])
        self.assertEqual(self.node(0, 0)["line"], "最初の版")
        self.assertIn("variants_ignored=2", out)

    def test_late_arrival_is_appended_with_flag(self):
        add_msg(self.h, "u1", "user", "新しい", ts=100)
        self.ready_ct()
        self.ok("ct", "ingest")
        add_msg(self.h, "u0", "user", "古い発言が後から", ts=10)
        add_msg(self.h, "u2", "user", "さらに新しい", ts=200)
        self.assertIn("mode=incremental", self.ok("ct", "ingest"))
        rows = self.items()
        self.assertEqual([(r["seq"], r["message_uid"], r["late"]) for r in rows], [(0, "u1", 0), (1, "u0", 1), (2, "u2", 0)])

    def test_replaced_db_is_reread_without_duplicates(self):
        add_msg(self.h, "u1", "user", "一つ目", ts=1)
        self.ready_ct()
        self.ok("ct", "ingest")
        self.h.execute("DELETE FROM messages")
        self.h.execute("DELETE FROM sqlite_sequence")
        add_msg(self.h, "u9", "user", "置き換わった DB", ts=1)
        out = self.ok("ct", "ingest")
        self.assertIn("mode=reread", out)
        self.assertEqual([r["message_uid"] for r in self.items()], ["u1", "u9"])

    def test_unset_or_missing_hermes_db_is_a_noop(self):
        self.init()
        self.assertIn("未設定", self.ok("ct", "ingest"))
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM ct_items"), 0)
        self.ready_ct()
        self.hdb.unlink()
        self.assertIn("入力 DB が無い", self.ok("ct", "ingest"))

    def test_lock_busy_exits_3(self):
        add_msg(self.h, "u1", "user", "a", ts=1)
        self.ready_ct()
        with WriterLock(self.home / "lock"):
            code, _, _ = self.cli("ct", "ingest")
        self.assertEqual(code, 3)


class IngestClaudeJsonl(CtCase):
    def test_explicit_claude_manager_log_is_incremental_and_expands_original(self):
        log = self.root / "manager.jsonl"
        session = "manager-session"
        def row(uid, kind, content, ts, **extra):
            return json.dumps({"type": kind, "uuid": uid, "sessionId": session, "timestamp": ts,
                               "isSidechain": False, "origin": {"kind": "human"} if kind == "user" else None,
                               "message": {"content": content, "stop_reason": "end_turn"}, **extra}, ensure_ascii=False) + "\n"
        log.write_text(row("u1", "user", [{"type": "text", "text": "管理役の依頼"}], "2026-01-01T00:00:00Z") +
                       row("a1", "assistant", [{"type": "text", "text": "管理役の返答"}, {"type": "text", "text": "追記ブロック"}], "2026-01-01T00:00:01Z") +
                       row("work", "assistant", [{"type": "text", "text": "作業側"}], "2026-01-01T00:00:02Z", isSidechain=True),
                       encoding="utf-8")
        self.ready_ct(f'claude_jsonl = {json.dumps(str(log))}\n')
        out = self.ok("ct", "ingest")
        self.assertIn("new=2", out)
        self.assertEqual([r["message_uid"] for r in self.items()], ["u1", "a1"])
        self.assertIn("管理役の依頼", self.node(0, 0)["line"])
        self.assertIn("元の発言:", self.ok("ct", "expand", "--id", "0", "--size", "1"))
        self.assertIn("管理役の依頼", self.ok("ct", "expand", "--id", "0", "--size", "1"))
        expanded = self.ok("ct", "expand", "--id", "1", "--size", "1")
        self.assertIn("管理役の返答" + chr(10) + "追記ブロック", expanded)
        self.assertIn("new=0", self.ok("ct", "ingest", "--full"))
        with log.open("a", encoding="utf-8") as stream:
            stream.write(row("a2", "assistant", [{"type": "text", "text": "追記"}], "2026-01-01T00:00:03Z"))
        self.assertIn("new=1", self.ok("ct", "ingest"))
        self.assertIn("new=0", self.ok("ct", "ingest"))
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM ct_items"), 3)

    def test_explicit_and_registry_same_real_transcript_is_deduplicated_and_reingest_is_safe(self):
        from cos_memory.conversation import claude_sessions
        log = self.root / "manager.jsonl"
        alias = self.root / "manager-alias.jsonl"
        alias.symlink_to(log)
        session = "manager-session"

        def row(uid, text, second):
            return json.dumps({"type": "user", "uuid": uid, "sessionId": session,
                               "timestamp": f"2026-01-01T00:00:0{second}Z", "isSidechain": False,
                               "origin": {"kind": "human"},
                               "message": {"content": [{"type": "text", "text": text}]}}) + "\n"

        log.write_text(row("u1", "first", 0), encoding="utf-8")
        self.init(extra=f'\n[conversation]\nclaude_jsonl = {json.dumps(str(alias))}\n')
        self.assertIn("new=1", self.ok("ct", "ingest", "--conversation", "main"))
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM ct_items WHERE conv_id='main'"), 1)
        claude_sessions.register(self.home, {"session_id": session, "transcript_path": str(log)}, "orca_session_id:manager")
        with mock.patch.object(claude_sessions, "_title", return_value="COS Orchestrator | 全体"):
            with log.open("a", encoding="utf-8") as stream:
                stream.write(row("u2", "explicit target", 1))
            self.assertIn("new=1", self.ok("ct", "ingest", "--conversation", "cos-orchestrator:project:alpha"))
            with log.open("a", encoding="utf-8") as stream:
                stream.write(row("u3", "automatic target", 2))
            self.assertIn("new=1", self.ok("ct", "ingest"))
            self.assertIn("new=0", self.ok("ct", "ingest", "--full"))
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM ct_items WHERE conv_id='main'"), 1)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM ct_items WHERE conv_id='cos-orchestrator:global'"), 1)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM ct_items WHERE conv_id='cos-orchestrator:project:alpha'"), 1)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM ct_items"), 3)

    def test_certified_manager_transcripts_merge_chronologically_and_incrementally(self):
        from cos_memory.conversation import claude_sessions
        older, newer = self.root / "older.jsonl", self.root / "newer.jsonl"
        def record(path, session, uid, text, timestamp):
            path.write_text(json.dumps({"type": "user", "uuid": uid, "sessionId": session, "timestamp": timestamp, "origin": {"kind": "human"},
                                        "message": {"content": [{"type": "text", "text": text}]}}) + "\n")
        record(older, "manager-1", "m1", "first", "2026-01-01T00:00:00Z")
        record(newer, "manager-2", "m2", "second", "2026-01-01T00:00:01Z")
        record(self.root / "worker.jsonl", "worker", "w1", "exclude", "2026-01-01T00:00:02Z")
        self.ready_ct()
        claude_sessions.register(self.home, {"session_id": "m1", "transcript_path": str(older)}, "orca_session_id:manager1")
        claude_sessions.register(self.home, {"session_id": "m2", "transcript_path": str(newer)}, "orca_session_id:manager2")
        claude_sessions.register(self.home, {"session_id": "w1", "transcript_path": str(self.root / "worker.jsonl")}, "orca_session_id:worker")
        with mock.patch.object(claude_sessions, "_title", side_effect=lambda sid: "COS Orchestrator | Manager" if "manager" in sid else "Worker"):
            self.assertIn("new=2", self.ok("ct", "ingest"))
        self.assertEqual([(r["session_id"], r["message_uid"]) for r in self.items()], [("manager-1", "m1"), ("manager-2", "m2")])
        with mock.patch.object(claude_sessions, "_title", side_effect=AssertionError("certified sessions use saved status")):
            self.assertIn("new=0", self.ok("ct", "ingest"))
        record(newer, "manager-2", "m3", "third", "2026-01-01T00:00:02Z")
        with mock.patch.object(claude_sessions, "_title", side_effect=AssertionError("certified sessions use saved status")):
            self.assertIn("new=1", self.ok("ct", "ingest"))
        self.assertEqual([r["message_uid"] for r in self.items()], ["m1", "m2", "m3"])


class IngestHermesDb(CtCase):
    def snapshot(self):
        return {p.name: p.read_bytes() for p in (self.hdb, Path(f"{self.hdb}-wal")) if p.exists()}

    def test_reads_while_another_connection_is_writing_and_leaves_db_unchanged(self):
        add_msg(self.h, "u1", "user", "確定済みの発言", ts=1)
        other = sqlite3.connect(self.hdb, isolation_level=None)
        self.addCleanup(other.close)
        other.execute("BEGIN IMMEDIATE")                                          # 別接続が書き込みトランザクション中
        other.execute("INSERT INTO messages (session_id,role,content,timestamp,message_uid) VALUES ('s1','user','未確定',0,'zz')")
        self.ready_ct()
        before = self.snapshot()
        self.assertIn("new=1", self.ok("ct", "ingest"))
        self.assertEqual(self.snapshot(), before)                                  # Hermes の DB は書き換わらない
        other.execute("ROLLBACK")
        self.assertEqual([r["message_uid"] for r in self.items()], ["u1"])

    def test_tool_bodies_are_not_stored_and_secrets_are_redacted(self):
        add_msg(self.h, "u1", "user", f"鍵は {SECRET} です", ts=1)
        add_msg(self.h, "t1", "tool", "TOOLSECRET-出力", ts=2, tool_name="terminal")
        self.ready_ct()
        self.ok("ct", "ingest")
        dump = "\n".join(self.db().iterdump())
        self.assertNotIn("TOOLSECRET", dump)
        self.assertNotIn(SECRET, dump)
        self.assertIn("[REDACTED:", self.node(0, 0)["line"])


class IngestDelegation(CtCase):
    def test_delegate_and_return_come_from_terminal_calls_only(self):
        calls = [
            terminal("cd /repo && python3 -m cos_orchestrator.pi_delegate --style dev --goal 実装 --task-id AIDD-1"),
            terminal("orca orchestration send --to w1 --task T-2"),
            terminal("python3 -m cos_orchestrator.pi_task_return --task-id AIDD-1 --status done"),
            terminal("cat src/cos_orchestrator/pi_delegate.py"),                                # 読むだけ
            terminal("python3 -m cos_orchestrator.pi_delegate --help"),                     # --help
            {"call_id": "c9", "function": {"name": "read_file", "arguments": "{}"}},
            terminal("orca agent launch --agent pi --title T"),
        ]
        add_msg(self.h, "a1", "assistant", "", ts=1, tool_calls=calls)
        self.ready_ct()
        out = self.ok("ct", "ingest")
        rows = self.items()
        self.assertEqual([(r["role"], r["part"]) for r in rows], [("delegate", "call:0"), ("delegate", "call:1"), ("return", "call:2"), ("delegate", "call:6")])
        self.assertIn("delegate=3 return=1", out)
        refs = self.q("SELECT seq,ref_type,ref_id FROM ct_refs ORDER BY seq")
        self.assertEqual([(r["seq"], r["ref_type"], r["ref_id"]) for r in refs], [(0, "task", "AIDD-1"), (1, "task", "T-2"), (2, "task", "AIDD-1")])
        self.assertTrue(self.node(0, 0)["line"].startswith("pi-delegate task=AIDD-1"))


class IngestTree(CtCase):
    def test_leaf_kinds_and_concat_parent(self):
        add_msg(self.h, "u1", "user", "短い\r\n二行目", ts=1)
        add_msg(self.h, "u2", "user", "もう一つ", ts=2)
        add_msg(self.h, "u3", "user", "長い" * 200, ts=3)                          # 600 バイト（512 超）
        add_msg(self.h, "u4", "user", "x" + "".join(f"a{i}@example.com " for i in range(25)), ts=4)   # 検出が上限超
        self.ready_ct()
        out = self.ok("ct", "ingest")
        self.assertEqual((self.node(0, 0)["kind"], self.node(0, 0)["line"]), ("verbatim", "短い 二行目"))
        self.assertIsNone(self.node(0, 2))                                          # 要約が要る葉はノードを作らない
        work = self.q("SELECT level,idx,state FROM ct_work")
        self.assertEqual([(r["level"], r["idx"], r["state"]) for r in work], [(0, 2, "ready")])
        self.assertEqual((self.node(0, 3)["kind"], self.node(0, 3)["reason"]), ("omitted", "redaction_overflow"))
        parent = self.node(1, 0)
        self.assertEqual((parent["kind"], parent["line"]), ("concat", "短い 二行目 もう一つ"))
        self.assertIsNone(self.node(1, 1))                                          # 子の1つが未生成の間 親は待つ
        self.assertIn("verbatim=2 pending=1 concat=1 omitted=1", out)

    def test_long_concat_goes_to_work_and_nodes_are_immutable(self):
        add_msg(self.h, "u1", "user", "あ" * 100, ts=1)                              # 300 バイトずつ 連結は 512 超
        add_msg(self.h, "u2", "user", "い" * 100, ts=2)
        self.ready_ct()
        self.ok("ct", "ingest")
        self.assertIsNone(self.node(1, 0))
        self.assertEqual([(r["level"], r["idx"]) for r in self.q("SELECT level,idx FROM ct_work")], [(1, 0)])
        conn = self.db()
        with self.assertRaises(sqlite3.DatabaseError):
            conn.execute("UPDATE ct_nodes SET line='x' WHERE level=0 AND idx=0")
        with self.assertRaises(sqlite3.DatabaseError):
            conn.execute("DELETE FROM ct_nodes")

    def test_line_max_bytes_setting_changes_leaf_threshold(self):
        add_msg(self.h, "u1", "user", "あいうえお", ts=1)                            # 15 バイト
        self.ready_ct("line_max_bytes = 10\n")
        self.ok("ct", "ingest")
        self.assertIsNone(self.node(0, 0))
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM ct_work"), 1)

    def test_project_sets_are_recorded_and_unified(self):
        add_msg(self.h, "u1", "user", "proj-a の話", ts=1)
        add_msg(self.h, "u2", "user", "どれでもない話", ts=2)
        self.ready_ct()
        self.ok("ct", "ingest")
        states = {(r["level"], r["idx"]): r["state"] for r in self.q("SELECT level,idx,state FROM ct_projects")}
        self.assertEqual(states, {(0, 0): "set", (0, 1): "none", (1, 0): "set"})
        self.assertEqual([r["project_id"] for r in self.q("SELECT project_id FROM ct_project_members WHERE level=1")], ["proj-a"])


if __name__ == "__main__":
    unittest.main()
