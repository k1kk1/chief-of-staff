"""CLI contract tests for the 6 core cos_memory commands."""
from __future__ import annotations

import contextlib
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
        from cos_memory.chat.store import put_body
        from cos_memory.chat.view import _ensure_leaves
        self.write_config()
        self.ok("chat", "sync")
        conn = self.db()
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

        ver = self.cli("--version")
        self.assertEqual(ver[0], 0)
        self.assertIn(__version__, ver[1] + ver[2])

        (self.home / "memory.toml").unlink()
        self.assertEqual(self.cli("chat", "mcp", "--log", "session:pi:test")[0], 2)

    def test_chat_view_reserves_before_provider_and_tracks_daily_usage_in_cos_sqlite3(self):
        from cos_memory.chat.store import put_body
        self.write_config()
        self.ok("chat", "sync")
        conn = self.db()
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

        def complete(prompt):
            other = sqlite3.connect(self.home / "cos.sqlite3")
            try:
                reserved = other.execute("SELECT tokens FROM chat_summary_usage WHERE usage_date=?",
                                         (date.today().isoformat(),)).fetchone()[0]
                self.assertEqual(reserved, len(prompt.encode()) + 512)  # 1回分だけ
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
            env = {**os.environ, "COS_HOME": cos_dir, 
                   "PYTHONPATH": str(helpers.REPO / "src")}
            for args, expected in ((["--version"], 0), (["knowledge", "list"], 0), (["init"], 2)):
                proc = subprocess.run([sys.executable, "-m", "cos_memory", *args], env=env,
                                      capture_output=True, text=True, cwd=tmp)
                self.assertEqual(proc.returncode, expected, proc.stderr)
            self.assertTrue(os.path.exists(os.path.join(cos_dir, "cos.sqlite3")))


class SummaryTelemetryCliTest(helpers.MemoryCase):
    """Telemetry propagation tests for _run_chat_learn_cli and _chat_summary_callbacks."""

    def _stage_candidate_session(self, session: str, *, message_count: int = 2, body_len: int = 2100) -> None:
        records = []
        for idx in range(message_count):
            records.append({
                "type": "user" if idx == 0 else "assistant",
                "uuid": f"{session}-u{idx}",
                "sessionId": session,
                "cwd": helpers.PROJECT_A,
                "timestamp": f"2026-01-01T00:00:{idx:02d}Z",
                "message": {"content": f"Synthetic message {idx} " + ("x" * body_len)},
            })
        self.stage_claude(records, session=session)

    def _run_learn_cli(self, *, primary_factory=None, make_provider_fn=None, limit=1):
        from cos_memory.config import load_config, resolve_paths

        self.write_config()
        paths = resolve_paths()
        cfg = load_config(paths.config)
        redactor = cli._redactor(paths)
        learn_provider = helpers.FakeProvider(json.dumps({"action": "learn_none", "proposals": [], "needs_evidence": []}))
        with contextlib.ExitStack() as stack:
            if primary_factory is not None:
                stack.enter_context(mock.patch("cos_memory.chat.apple_fm.AppleFmProvider", side_effect=primary_factory))
            if make_provider_fn is not None:
                stack.enter_context(mock.patch("cos_memory.review.provider.make_provider", side_effect=make_provider_fn))
            return cli._run_chat_learn_cli(paths, cfg, learn_provider, redactor, limit=limit)

    def _make_fm_pair(self, primary_exc: Exception, *, fallback_usage: tuple[int, int], fallback_exc: Exception | None = None):
        primary = SimpleNamespace(
            name="apple-fm",
            model="fm/system",
            effort="off",
            last_usage=None,
            complete=mock.Mock(side_effect=primary_exc),
        )
        fallback = SimpleNamespace(name="pi", model="m", effort="medium", last_usage=None)

        def fallback_complete(_prompt: str) -> str:
            fallback.last_usage = fallback_usage
            if fallback_exc is not None:
                raise fallback_exc
            return "fallback summary"

        fallback.complete = mock.Mock(side_effect=fallback_complete)
        return primary, fallback

    def _attempts(self) -> list[tuple]:
        rows = self.q(
            "SELECT outcome, failure_kind, usage_state, input_tokens, output_tokens "
            "FROM chat_summary_attempts ORDER BY attempt_id"
        )
        return [tuple(row) for row in rows]

    def test_run_chat_learn_cli_records_fm_timeout_with_fallback_success(self):
        from cos_memory.chat.apple_fm import AppleFmTimeout

        self._stage_candidate_session("fm-timeout-ok", message_count=2, body_len=2100)
        primary, fallback = self._make_fm_pair(AppleFmTimeout("timed out"), fallback_usage=(120, 35))
        report = self._run_learn_cli(primary_factory=lambda: primary, make_provider_fn=lambda *_a, **_kw: fallback)
        self.assertEqual(report.stopped, "limit")
        self.assertEqual(self._attempts(), [("success", "timeout", "known", 120, 35)])

    def test_run_chat_learn_cli_records_fm_rejected_with_fallback_failure(self):
        from cos_memory.chat.apple_fm import AppleFmRejected
        from cos_memory.review.provider import ProviderError

        self._stage_candidate_session("fm-rejected-fail", message_count=2, body_len=2100)
        primary, fallback = self._make_fm_pair(
            AppleFmRejected("rejected"),
            fallback_usage=(40, 0),
            fallback_exc=ProviderError("fallback failed"),
        )
        report = self._run_learn_cli(primary_factory=lambda: primary, make_provider_fn=lambda *_a, **_kw: fallback)
        self.assertEqual(report.stopped, "waiting_fold")
        self.assertEqual(self._attempts(), [("failure", "rejected", "known", 40, 0)])

    def test_run_chat_learn_cli_summary_limit_not_invoked_does_not_leak_prior_timeout(self):
        from cos_memory.chat.apple_fm import AppleFmTimeout
        from cos_memory.chat.view import MAX_SUMMARY_CALLS_PER_LEARN

        self._stage_candidate_session("fm-limit", message_count=18, body_len=400)
        primary, fallback = self._make_fm_pair(AppleFmTimeout("timed out"), fallback_usage=(120, 35))
        report = self._run_learn_cli(primary_factory=lambda: primary, make_provider_fn=lambda *_a, **_kw: fallback)
        self.assertEqual(report.stopped, "waiting_fold")
        attempts = self._attempts()
        self.assertEqual(len(attempts), MAX_SUMMARY_CALLS_PER_LEARN + 1)
        self.assertEqual(
            attempts[:MAX_SUMMARY_CALLS_PER_LEARN],
            [("success", "timeout", "known", 120, 35)] * MAX_SUMMARY_CALLS_PER_LEARN,
        )
        self.assertEqual(attempts[MAX_SUMMARY_CALLS_PER_LEARN], ("not_invoked", "unavailable", "unknown", None, None))

    def test_run_chat_learn_cli_skips_fold_pending_and_counts_only_learner_calls(self):
        from cos_memory.chat.apple_fm import AppleFmTimeout
        from cos_memory.chat.view import MAX_SUMMARY_CALLS_PER_LEARN
        from cos_memory.review.provider import ProviderError

        for index in range(12):
            self._stage_candidate_session(f"long-{index:02d}")
        for index in range(3):
            self._stage_candidate_session(f"short-{index}", body_len=20)
        self.write_config()
        self.ok("chat", "sync")

        with self.db() as conn:  # 要約が要る会話を列の先頭に置く
            conn.execute("UPDATE messages SET occurred_at='2026-01-02T00:00:00.000Z' WHERE log_id LIKE '%:long-%'")

        def learn(limit):
            primary, fallback = self._make_fm_pair(AppleFmTimeout("timed out"), fallback_usage=(1, 0),
                                                   fallback_exc=ProviderError("fallback failed"))
            report = self._run_learn_cli(primary_factory=lambda: primary, make_provider_fn=lambda *_a, **_kw: fallback,
                                         limit=limit)
            self.assertEqual(primary.complete.call_count, MAX_SUMMARY_CALLS_PER_LEARN)
            return report.called, report.processed, report.failed, report.stopped

        self.assertEqual(learn(1), (1, 1, 0, "limit"))
        self.assertEqual(learn(1), (1, 1, 0, "limit"))
        self.assertEqual(learn(2), (1, 1, 0, "waiting_fold"))

    def test_missing_message_identity_is_not_learned_as_interval(self):
        self._stage_candidate_session("missing-id", body_len=20)
        self._stage_candidate_session("valid", body_len=20)
        self.write_config()
        self.ok("chat", "sync")
        with self.db() as conn:
            conn.execute("UPDATE messages SET source_uid='' WHERE log_id=? AND seq=0",
                         ("session:claude_code:missing-id",))
        report = self._run_learn_cli(limit=10)
        self.assertEqual((report.processed, report.failed), (1, 1))
        self.assertEqual(report.failures, {"candidate_message_identity_missing": 1})
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM chat_learn_jobs WHERE log_id=?",
                                     "session:claude_code:missing-id"), 0)

    def test_run_chat_learn_cli_direct_non_fm_provider_error_records_provider_error_not_none(self):
        from cos_memory.review.provider import ProviderError

        (self.home / "config.toml").write_text('[functions.ct_summary]\nagent = "pi"\n', encoding="utf-8")
        self._stage_candidate_session("direct-fail", message_count=2, body_len=2100)
        direct = SimpleNamespace(
            name="pi",
            model="m",
            effort="medium",
            last_usage=None,
            complete=mock.Mock(side_effect=ProviderError("direct failure")),
        )
        report = self._run_learn_cli(make_provider_fn=lambda *_a, **_kw: direct)
        self.assertEqual(report.stopped, "waiting_fold")
        self.assertEqual(self._attempts(), [("failure", "provider_error", "unknown", None, None)])

    def test_learn_and_memory_logs_order_sessions_by_last_message_not_ingest_time(self):
        from cos_memory.chat.mcp import MemoryMCP

        # 会話の新しい順。文字列のまま比べると時差・小数秒・Z の有無で順番が狂う組み合わせにする
        last_message = {"d-zulu": "2026-01-02T00:00:01Z", "a-fraction": "2026-01-02T00:00:00.500Z",
                        "c-plain": "2026-01-02T00:00:00", "e-offset": "2026-01-02T08:00:00+09:00",
                        "b-undated": None}
        expected = [f"session:claude_code:{name}" for name in last_message]
        for session in last_message:
            self._stage_candidate_session(session, body_len=20)
        self.write_config()
        self.ok("chat", "sync")
        with self.db() as conn:
            for index, (session, stamp) in enumerate(last_message.items()):
                log_id = f"session:claude_code:{session}"
                # 取り込みは会話と逆の順 最後のメッセージには時刻が無い
                conn.execute("UPDATE logs SET updated_at=? WHERE log_id=?", (f"2026-02-0{index + 1}T00:00:00+00:00", log_id))
                conn.execute("UPDATE messages SET occurred_at=CASE seq WHEN 0 THEN ? ELSE '' END WHERE log_id=?", (stamp, log_id))
        server = MemoryMCP(self.db(), own_log="", scope="full")
        self.assertEqual([item["log_id"] for item in server.call("memory_logs", {})], expected)
        self.assertEqual([item["log_id"] for item in server.call("memory_logs", {"since": "2026-01-02T09:00:00+09:00"})],
                         expected[:3])

        with self.db() as conn:  # 時刻の無い会話は次の利用者の発言でだけ区切りが閉じる
            conn.execute("UPDATE messages SET kind='user' WHERE log_id=?", (expected[-1],))
        for _ in expected:
            self.assertEqual(self._run_learn_cli().processed, 1)
        self.assertEqual([row[0] for row in self.q(
            "SELECT c.log_id FROM audit_metrics a JOIN chat_triage_candidates c ON a.job_ref='candidate:'||c.candidate_id "
            "ORDER BY a.metric_id")], expected)

    def test_learn_takes_three_per_session_each_round_until_limit(self):
        def stage(session, day, turns):
            self.stage_claude([{
                "type": kind, "uuid": f"{session}-{turn}-{kind}", "sessionId": session, "cwd": helpers.PROJECT_A,
                "timestamp": f"2026-01-{day:02d}T00:{turn:02d}:{second:02d}Z",
                "message": {"content": f"Synthetic message for {session} turn {turn}"},
            } for turn in range(turns) for second, kind in enumerate(("user", "assistant"))], session=session)

        stage("long", 3, 9)
        stage("short-a", 2, 1)
        stage("short-b", 1, 4)
        self.assertEqual(self._run_learn_cli(limit=12).processed, 12)
        learned = [(row[0].rsplit(":", 1)[1], row[1] // 2) for row in self.q(
            "SELECT c.log_id,c.start_seq FROM audit_metrics a "
            "JOIN chat_triage_candidates c ON a.job_ref='candidate:'||c.candidate_id ORDER BY a.metric_id")]
        self.assertEqual(learned, [("long", 0), ("long", 1), ("long", 2), ("short-a", 0),
                                   ("short-b", 0), ("short-b", 1), ("short-b", 2),
                                   ("long", 3), ("long", 4), ("long", 5), ("short-b", 3), ("long", 6)])

    def test_run_chat_learn_cli_learns_mixed_source_interval_once_and_keeps_other_candidates(self):
        def record(uid, kind, minute):
            return {"type": kind, "uuid": uid, "sessionId": "parent", "cwd": helpers.PROJECT_A,
                    "timestamp": f"2026-01-01T00:{minute:02d}:00Z",
                    "message": {"content": f"Synthetic message body for {uid}"}}

        first = [record("u1", "user", 1), record("a1", "assistant", 2)]
        path = self.stage_claude(first, session="parent")
        self.assertEqual(self._run_learn_cli(limit=10).processed, 1)

        # 2つ目の区間にサブエージェントの記録が割り込む 3つ目は区間として学習済み 4つ目は未学習
        self.stage_claude(first + [record("u2", "user", 3), record("a2", "assistant", 5),
                                   record("u3", "user", 6), record("a3", "assistant", 7),
                                   record("u4", "user", 8), record("a4", "assistant", 9)], session="parent")
        sub = path.parent / "parent" / "subagents" / "agent-x.jsonl"
        sub.parent.mkdir(parents=True)
        sub.write_text(json.dumps({**record("s1", "assistant", 4), "agentId": "x", "isSidechain": True}) + "\n",
                       encoding="utf-8")
        self.ok("chat", "sync")
        log_id = "session:claude_code:parent"
        self.assertEqual([row[0] for row in self.q("SELECT source_uid FROM messages WHERE log_id=? ORDER BY seq", log_id)],
                         ["u1", "a1", "u2", "s1", "a2", "u3", "a3", "u4", "a4"])
        with self.db() as conn:
            conn.execute("INSERT INTO chat_learn_jobs(log_id,start_seq,end_seq,state,created_at) "
                         "VALUES (?,5,6,'completed','2026-01-01T00:00:00Z')", (log_id,))

        report = self._run_learn_cli(limit=10)
        self.assertEqual((report.processed, report.failed, report.failures), (2, 0, {}))
        self.assertEqual([tuple(row) for row in self.q(
            "SELECT start_seq,end_seq FROM chat_learn_jobs WHERE log_id=? ORDER BY start_seq", log_id)], [(2, 4), (5, 6)])
        learned = self.q("SELECT c.start_seq FROM audit_metrics a JOIN chat_triage_candidates c "
                         "ON a.job_ref='candidate:'||c.candidate_id ORDER BY c.start_seq")
        self.assertEqual([row[0] for row in learned], [0, 7])
        self.assertEqual((self._run_learn_cli(limit=10).called, self.scalar("SELECT COUNT(*) FROM audit_metrics")), (0, 3))

    def test_candidate_summaries_with_unknown_usage_charge_one_reservation_each(self):
        (self.home / "config.toml").write_text('[functions.ct_summary]\nagent = "pi"\n', encoding="utf-8")
        self._stage_candidate_session("one-body", message_count=1, body_len=4500)  # 1発言の中を畳む経路
        self._stage_candidate_session("many", message_count=14, body_len=400)      # 発言どうしを畳む経路
        direct = SimpleNamespace(name="pi", model="m", effort="medium", last_usage=None,
                                 complete=mock.Mock(side_effect=RuntimeError("usage unknown")))
        self._run_learn_cli(make_provider_fn=lambda *_a, **_kw: direct, limit=2)
        rows = self.q("SELECT scope_id,reserved_tokens FROM chat_summary_attempts WHERE outcome='failure'")
        self.assertEqual(len({row["scope_id"] for row in rows}), 2)
        self.assertTrue(all(0 < row["reserved_tokens"] < 2_000 for row in rows))
        self.assertEqual(self.scalar("SELECT tokens FROM chat_summary_usage"), sum(row["reserved_tokens"] for row in rows))

    def test_run_chat_learn_cli_direct_non_fm_success_never_leaves_none_failure_kind(self):
        (self.home / "config.toml").write_text('[functions.ct_summary]\nagent = "pi"\n', encoding="utf-8")
        self._stage_candidate_session("direct-ok", message_count=2, body_len=2100)
        direct = SimpleNamespace(
            name="pi",
            model="m",
            effort="medium",
            last_usage=None,
            last_fm_failure_kind=None,
        )

        def direct_ok(_prompt: str) -> str:
            direct.last_usage = (25, 10)
            return "direct summary"

        direct.complete = mock.Mock(side_effect=direct_ok)
        report = self._run_learn_cli(make_provider_fn=lambda *_a, **_kw: direct)
        self.assertEqual(report.stopped, "limit")
        self.assertEqual(self._attempts(), [("success", "none", "known", 25, 10)])


if __name__ == "__main__":
    unittest.main()
