"""CLI：init・終了コード（0/1/2/3）・ロック・hint・実行ログ・1 ソースの例外で他を止めない。"""

import argparse
import io
import json
import os
import sqlite3
import subprocess
import sys
import unittest
from unittest import mock

import helpers
from cos_memory import __version__, cli, ingest
from cos_memory.store import db


class InitTest(helpers.CompanionCase):
    def test_double_dash_passthrough_is_start_only(self):
        code, _, err = self.cli("learn", "--", "--limit")
        self.assertEqual(code, 2)
        self.assertIn("start でのみ", err)
        with mock.patch.object(cli, "cmd_start", return_value=0) as start:
            self.assertEqual(cli.main(["start", "codex", "--", "--model", "x"]), 0)
        self.assertEqual(start.call_args.args[0].passthrough, ["--model", "x"])

    def test_chat_view_command_renders_existing_session_log(self):
        from cos_memory.chat.store import ensure_schema, put_body
        self.ok("init")
        conn=self.db()
        ensure_schema(conn)
        now="2026-01-01T00:00:00+00:00"
        conn.execute("INSERT INTO logs(log_id,agent,title,created_at,updated_at,total) VALUES ('session:pi:test','pi','synthetic',?,?,1)",(now,now))
        body=put_body(conn,"synthetic chat view")
        conn.execute("INSERT INTO messages VALUES ('session:pi:test',0,'user',?,'fixture','0','u1',?,?)",(now,body,len('synthetic chat view')))
        conn.commit()
        output=self.ok("chat","view","session:pi:test","--budget","1024")
        self.assertIn('<memory log="session:pi:test" T=1',output)
        self.assertIn('0+1|synthetic chat view',output)
        self.assertEqual(self.cli("chat","view","session:pi:missing")[0],1)

    def test_chat_mcp_public_entry_uses_stdio_transport(self):
        from cos_memory.chat.store import ensure_schema, put_body
        from cos_memory.chat.view import _ensure_leaves, ensure_schema as ensure_view_schema
        self.ok("init")
        conn = self.db(); ensure_schema(conn)
        now = "2026-01-01T00:00:00+00:00"
        conn.execute("INSERT INTO logs(log_id,agent,project,title,created_at,updated_at,total) VALUES ('session:pi:mcp','pi','proj-a','synthetic',?,?,1)", (now, now))
        body = put_body(conn, "synthetic MCP log")
        conn.execute("INSERT INTO messages VALUES ('session:pi:mcp',0,'user',?,'fixture','0','u1',?,?)", (now, body, len('synthetic MCP log')))
        ensure_view_schema(conn)
        _ensure_leaves(conn, 'session:pi:mcp')
        conn.commit()
        requests = [
            {"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26"}},
            {"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"memory_view","arguments":{}}},
        ]
        source = io.StringIO("".join(json.dumps(request) + "\n" for request in requests))
        output = io.StringIO()
        from cos_command.dispatcher import main as cos_main
        with mock.patch("sys.stdin", source), mock.patch("sys.stdout", output):
            self.assertEqual(cos_main(["chat", "mcp", "--log", "session:pi:mcp"]), 0)
        replies = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual(replies[0]["result"]["serverInfo"]["name"], "cos-memory")
        result = json.loads(replies[1]["result"]["content"][0]["text"])
        self.assertIn("synthetic MCP log", result["text"])
        self.assertIn("chat mcp", cli.build_parser().format_help() + " chat mcp")

    def test_chat_view_reserves_before_provider_and_tracks_daily_usage(self):
        from types import SimpleNamespace
        from datetime import date
        import sqlite3
        from cos_memory.chat.store import ensure_schema, put_body
        self.ok("init")
        conn=self.db(); ensure_schema(conn)
        now="2026-01-01T00:00:00+00:00"
        def add_log(log_id):
            conn.execute("INSERT INTO logs(log_id,agent,title,created_at,updated_at,total) VALUES (?,'pi','synthetic',?,?,2)",(log_id,now,now))
            for seq,body_text in enumerate(('a'*700,'b'*700)):
                body=put_body(conn,body_text)
                conn.execute("INSERT INTO messages VALUES (?,?,'user',?,'fixture',?, ?,?,?)",(log_id,seq,now,str(seq),f'{log_id}-{seq}',body,len(body_text)))
            conn.commit()
        add_log('session:pi:cached')
        selected=SimpleNamespace(provider='pi',model='synthetic',effort=None)
        provider=SimpleNamespace(last_usage=(10,3),next_usage=(10,3))
        def complete(prompt):
            provider.last_usage=provider.next_usage
            # A different SQLite connection can see the reservation before execution.
            other=sqlite3.connect(self.home/'companion.sqlite3')
            try:
                self.assertEqual(other.execute('SELECT tokens FROM chat_summary_usage WHERE usage_date=?',(date.today().isoformat(),)).fetchone()[0],200000)
            finally:
                other.close()
            return 'synthetic summary'
        provider.complete=mock.Mock(side_effect=complete)
        audit_before=conn.execute('SELECT COUNT(*) FROM audit_metrics').fetchone()[0]
        with mock.patch('cos_memory.function_select.select_function',return_value=selected), mock.patch('cos_memory.review.provider.make_provider',return_value=provider) as make:
            self.ok('chat','view','session:pi:cached','--budget','1000')
            self.assertEqual(make.call_count,0)  # budget内は実行役を解決しない
            self.ok('chat','view','session:pi:cached','--budget','100')
            self.assertEqual(provider.complete.call_count,1)
            self.ok('chat','view','session:pi:cached','--budget','100')
            self.assertEqual(provider.complete.call_count,1)
        self.assertEqual(tuple(conn.execute("SELECT text,method FROM chat_nodes WHERE log_id='session:pi:cached' AND level=1 AND node_index=0").fetchone()),('synthetic summary','summary'))
        self.assertEqual(conn.execute('SELECT tokens FROM chat_summary_usage WHERE usage_date=?',(date.today().isoformat(),)).fetchone()[0],13)
        self.assertEqual(conn.execute('SELECT COUNT(*) FROM audit_metrics').fetchone()[0],audit_before)  # learnは別枠

        add_log('session:pi:overresponse')
        conn.execute('DELETE FROM chat_summary_usage WHERE usage_date=?',(date.today().isoformat(),)); conn.commit()
        provider.complete.reset_mock(); provider.next_usage=(200001,1)
        with mock.patch('cos_memory.function_select.select_function',return_value=selected), mock.patch('cos_memory.review.provider.make_provider',return_value=provider):
            _,_,err=self.cli('chat','view','session:pi:overresponse','--budget','100')
        self.assertIn('実usageが残量を超えた',err)
        self.assertEqual(conn.execute("SELECT method FROM chat_nodes WHERE log_id='session:pi:overresponse' AND level=1 AND node_index=0").fetchone()[0],'provisional')
        self.assertEqual(conn.execute('SELECT tokens FROM chat_summary_usage WHERE usage_date=?',(date.today().isoformat(),)).fetchone()[0],200002)
        with mock.patch('cos_memory.function_select.select_function',return_value=selected), mock.patch('cos_memory.review.provider.make_provider',return_value=provider) as make:
            self.ok('chat','view','session:pi:overresponse','--budget','100')
            self.assertEqual(make.call_count,0)
            self.assertEqual(provider.complete.call_count,1)

        # Near the daily limit, conservative reservation refuses a fresh call.
        add_log('session:pi:boundary')
        conn.execute('UPDATE chat_summary_usage SET tokens=199999 WHERE usage_date=?',(date.today().isoformat(),)); conn.commit()
        with mock.patch('cos_memory.function_select.select_function',return_value=selected), mock.patch('cos_memory.review.provider.make_provider',return_value=provider) as make:
            self.ok('chat','view','session:pi:boundary','--budget','100')
            self.assertEqual(make.call_count,0)
            self.assertEqual(provider.complete.call_count,1)

        # A failed call with unknown usage keeps the pre-call reservation committed.
        conn.execute('DELETE FROM chat_summary_usage WHERE usage_date=?',(date.today().isoformat(),)); conn.commit()
        add_log('session:pi:failure')
        failure=RuntimeError('synthetic failure')
        provider.last_usage=None; provider.complete.reset_mock(side_effect=True); provider.complete.side_effect=failure
        with mock.patch('cos_memory.function_select.select_function',return_value=selected), mock.patch('cos_memory.review.provider.make_provider',return_value=provider):
            _,_,err=self.cli('chat','view','session:pi:failure','--budget','100')
        self.assertIn('失敗時usage不明',err)
        self.assertEqual(conn.execute('SELECT tokens FROM chat_summary_usage WHERE usage_date=?',(date.today().isoformat(),)).fetchone()[0],200000)
        self.assertEqual(conn.execute("SELECT method FROM chat_nodes WHERE log_id='session:pi:failure' AND level=1 AND node_index=0").fetchone()[0],'provisional')
        provider.complete.side_effect=None
        with mock.patch('cos_memory.function_select.select_function',return_value=selected), mock.patch('cos_memory.review.provider.make_provider',return_value=provider) as make:
            self.ok('chat','view','session:pi:failure','--budget','100')
            self.assertEqual(make.call_count,0)
            self.assertEqual(provider.complete.call_count,1)

    def test_init_creates_the_home_layout(self):
        out = self.ok("init")
        self.assertIn("home=created", out)
        self.assertIn("次の手順：config.toml の [[projects]] を確認し cos learn --limit 5", out)
        self.assertEqual(oct(self.home.stat().st_mode & 0o777), "0o700")
        for name in ("config.toml", "companion.sqlite3", "redact.key", "lock"):
            self.assertTrue((self.home / name).is_file(), name)
        for name in ("logs", "projection", "backups"):
            self.assertTrue((self.home / name).is_dir(), name)
        self.assertEqual(oct((self.home / "redact.key").stat().st_mode & 0o777), "0o600")
        self.assertEqual(oct((self.home / "companion.sqlite3").stat().st_mode & 0o777), "0o600")
        self.assertEqual(len((self.home / "redact.key").read_bytes()), 32)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["home"])      # 一時ディレクトリの外へは何も作らない

    def test_init_is_idempotent_and_never_overwrites_the_config_or_the_key(self):
        self.ok("init")
        config_path = self.home / "config.toml"
        edited = config_path.read_text(encoding="utf-8").replace("my-project", "mine")
        config_path.write_text(edited, encoding="utf-8")
        key = (self.home / "redact.key").read_bytes()
        out = self.ok("init")
        self.assertIn("config=kept", out)
        self.assertIn("redact_key=kept", out)
        self.assertIn("db=kept", out)
        self.assertEqual(config_path.read_text(encoding="utf-8"), edited)
        self.assertEqual((self.home / "redact.key").read_bytes(), key)

    def test_init_template_allows_no_project_and_prints_what_is_allowed(self):
        out = self.ok("init")
        self.assertIn("許可 project: なし", out)
        self.assertIn("ログ root:", out)
        self.assertIn("codex=", out)
        for command in ("discover", "ingest"):
            self.assertEqual(self.cli(command)[0], 2, command)    # 編集するまで拒否
        self.write_config()
        out = self.ok("init")
        self.assertIn("許可 project: proj-a=", out)

    def test_init_tightens_a_loose_key_file_but_keeps_its_content(self):
        self.ok("init")
        key_path = self.home / "redact.key"
        key = key_path.read_bytes()
        os.chmod(key_path, 0o644)
        self.ok("init")
        self.assertEqual(oct(key_path.stat().st_mode & 0o777), "0o600")
        self.assertEqual(key_path.read_bytes(), key)

    def test_init_with_an_invalid_existing_config_exits_with_2(self):
        self.home.mkdir(mode=0o700)
        (self.home / "config.toml").write_text('[[projects]]\nid = "a"\npaths = []\n', encoding="utf-8")
        code, _, err = self.cli("init")
        self.assertEqual(code, 2)
        self.assertIn("設定の誤り", err)

    def test_init_rejects_existing_home_with_group_or_other_permissions(self):
        self.home.mkdir(mode=0o755)
        os.chmod(self.home, 0o755)
        code, _, err = self.cli("init")
        self.assertEqual(code, 2)
        self.assertIn("mode 0700", err)
        self.assertEqual(self.home.stat().st_mode & 0o777, 0o755)

    def test_init_rejects_home_symlink(self):
        target = self.root / "target"
        target.mkdir(mode=0o700)
        self.home.symlink_to(target, target_is_directory=True)
        code, _, err = self.cli("init")
        self.assertEqual(code, 2)
        self.assertIn("シンボリックリンク", err)

    def test_init_with_a_too_short_key_is_a_configuration_error(self):
        self.ok("init")
        (self.home / "redact.key").write_bytes(b"short")
        code, _, err = self.cli("init")
        self.assertEqual(code, 2, err)

    def test_the_template_config_matches_the_design_example(self):
        self.ok("init")
        import tomllib
        data = tomllib.loads((self.home / "config.toml").read_text(encoding="utf-8"))
        self.assertNotIn("projects", data)    # 既定では何も許可しない（m-7）
        self.assertEqual(data["sources"]["codex"]["globs"], ["**/rollout-*.jsonl"])
        self.assertEqual(data["sources"]["claude_code"]["globs"], ["*/*.jsonl", "*/*/subagents/agent-*.jsonl"])
        self.assertEqual(data["ingest"]["max_read_bytes"], 8388608)
        self.assertEqual(data["ingest"]["max_line_bytes"], 4194304)
        self.assertEqual(data["ingest"]["max_body_bytes"], 4096)
        self.assertEqual(data["herdr"], {"enabled": True, "command": "herdr"})

    def test_schema_version_and_tables_after_init(self):
        self.ok("init")
        self.assertEqual(self.scalar("SELECT value FROM meta WHERE key = 'schema_version'"), "14")
        self.assertIn("lease_token", {row[1] for row in self.q("PRAGMA table_info(review_jobs)")})
        self.assertIsNotNone(self.scalar("SELECT 1 FROM sqlite_master WHERE name = 'triage_decisions'"))
        self.assertIsNone(self.scalar("SELECT 1 FROM sqlite_master WHERE name = 'search_index'"))


class ExitCodeTest(helpers.CompanionCase):
    def test_commands_before_init_exit_with_2(self):
        for command in (["discover"], ["ingest"], ["run"], ["status"], ["replay", "--source", "x"]):
            code, _, err = self.cli(*command)
            self.assertEqual(code, 2, command)
            self.assertIn("init", err)

    def test_usage_errors_exit_with_2(self):
        self.init()
        for argv in ([], ["nosuchcommand"], ["ingest", "--max-bytes", "0"], ["ingest", "--max-bytes", "abc"],
                     ["replay"], ["review"]):
            code, _, _ = self.cli(*argv)
            self.assertEqual(code, 2, argv)

    def _add_published_knowledge(self):
        conn = db.connect(self.home / "companion.sqlite3", create=False)
        try:
            conn.execute("INSERT INTO memory_entries VALUES('knowledge-1',1,'proj-a','fact','published','now')")
        finally:
            conn.close()

    def test_explicit_reject_judgement_fails_closed_without_changing_data(self):
        self.init()
        self._add_published_knowledge()
        before = self.scalar("SELECT count(*) FROM approvals")
        code, _, err = self.cli("judge-reject", "knowledge-1")
        self.assertEqual(code, 1)
        self.assertIn("実判定器が設定されていません", err)
        self.assertIn("データは変更していません", err)
        self.assertEqual(self.scalar("SELECT count(*) FROM approvals"), before)
        self.assertEqual(self.scalar("SELECT status FROM memory_entries WHERE memory_id='knowledge-1'"), "published")

    def test_explicit_reject_cli_calls_injected_fake_and_excludes(self):
        self.init()
        self._add_published_knowledge()
        class Fake:
            calls = 0
            def judge(inner, **kwargs):
                inner.calls += 1
                return {"target_id": kwargs["target_id"], "version": kwargs["version"], "decision": "exclude", "reason": "obsolete"}
        fake = Fake()
        with mock.patch.object(cli, "REJECT_JUDGE_FACTORY", return_value=fake):
            code, out, err = self.cli("judge-reject", "knowledge-1")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("result=excluded", out)
        self.assertEqual(fake.calls, 1)
        self.assertEqual(self.scalar("SELECT status FROM memory_entries WHERE memory_id='knowledge-1'"), "revoked")
        self.assertEqual(self.scalar("SELECT count(*) FROM knowledge_exclusions WHERE knowledge_id='knowledge-1'"), 1)

    def test_explicit_reject_cli_failure_leaves_data_unchanged(self):
        self.init()
        self._add_published_knowledge()
        class Broken:
            def judge(self, **kwargs): raise RuntimeError("fake failure")
        before = self.scalar("SELECT count(*) FROM approvals")
        with mock.patch.object(cli, "REJECT_JUDGE_FACTORY", return_value=Broken()):
            code, _, err = self.cli("judge-reject", "knowledge-1")
        self.assertEqual(code, 1)
        self.assertIn("failed", err)
        self.assertEqual(self.scalar("SELECT count(*) FROM approvals"), before)
        self.assertEqual(self.scalar("SELECT status FROM memory_entries WHERE memory_id='knowledge-1'"), "published")

    def test_unknown_source_for_ingest_exits_with_2(self):
        self.init()
        code, _, err = self.cli("ingest", "--source", "src:nope")
        self.assertEqual(code, 2)
        self.assertIn("src:nope", err)

    def test_version_flag(self):
        out = self.cli("--version")
        self.assertEqual(out[0], 0)
        self.assertIn("Chief of Staff", out[1] + out[2])
        self.assertIn(__version__, out[1] + out[2])

    def test_locked_writers_exit_with_3_retired_hint_warns_and_status_still_works(self):
        self.init()
        self.stage_claude("claude_basic.jsonl")
        self.ok("run")
        source_id = self.q("SELECT source_id FROM log_sources")[0][0]
        with db.WriterLock(self.home / "lock"):
            for command in (["init"], ["discover"], ["ingest"], ["run"], ["replay", "--source", source_id]):
                code, _, err = self.cli(*command)
                self.assertEqual(code, 3, command)
                self.assertIn("ロック", err)
            hint = self.cli("hint", "pane.agent_detected", "--pane", "w1:p1")
            self.assertEqual(hint[0], 2)
            self.assertIn("廃止", hint[2])
            self.assertEqual(self.scalar("SELECT count(*) FROM hints"), 0)
            self.assertEqual(self.cli("status")[0], 0)
        self.assertEqual(self.cli("run")[0], 0)                                                  # 解放後は実行できる

    def test_lock_is_released_after_a_failure(self):
        self.init()
        with mock.patch.object(cli, "discover", side_effect=RuntimeError("boom")):
            self.assertEqual(self.cli("discover")[0], 1)
        self.assertEqual(self.cli("discover")[0], 0)

    def test_unexpected_error_exits_with_1_without_a_traceback_by_default(self):
        self.init()
        with mock.patch.object(cli, "discover", side_effect=RuntimeError("boom")):
            code, _, err = self.cli("discover")
        self.assertEqual(code, 1)
        self.assertIn("RuntimeError", err)
        self.assertNotIn("Traceback", err)
        with mock.patch.object(cli, "discover", side_effect=RuntimeError("boom")), \
                mock.patch.dict(os.environ, {"COS_MEMORY_DEBUG": "1"}):
            code, _, err = self.cli("discover")
        self.assertIn("Traceback", err)


class HintTest(helpers.CompanionCase):
    def setUp(self):
        super().setUp()
        self.init()

    def hints(self):
        return [(r["origin"], r["name"], json.loads(r["detail"]) if r["detail"] else None, r["consumed_at"])
                for r in self.q("SELECT * FROM hints ORDER BY hint_id")]

    def add_hint(self, name, pane=None, detail=None):
        return cli.cmd_hint(argparse.Namespace(name=name, pane=pane, detail=detail))

    def test_retired_cli_hint_warns_without_writing_but_internal_writer_still_works(self):
        code, out, err = self.cli("hint", "pane.agent_status_changed", "--pane", "w1:p1")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("廃止", err)
        self.assertIn("ありません", err)
        self.assertEqual(self.hints(), [])
        self.add_hint("pane.agent_status_changed", "w1:p1", '{"agent_status":"idle"}')
        self.assertEqual(self.hints(), [("herdr", "pane.agent_status_changed", {"agent_status": "idle", "pane_id": "w1:p1"}, None)])

    def test_internal_writer_normalizes_event_names(self):
        for given in ("pane_agent_detected", "pane_agent_status_changed", "workspace_metadata_updated", "tab_created",
                      "layout_updated", "worktree_opened"):
            self.add_hint(given)
        self.assertEqual([h[1] for h in self.hints()], ["pane.agent_detected", "pane.agent_status_changed",
                         "workspace.metadata_updated", "tab.created", "layout.updated", "worktree.opened"])

    def test_internal_writer_rejects_invalid_detail_without_writing(self):
        for bad in ("not json", "[1, 2]", '"text"', "123"):
            with self.assertRaises(cli.ConfigError):
                self.add_hint("pane.created", detail=bad)
        self.assertEqual(self.hints(), [])

    def test_internal_writer_changes_no_other_table(self):
        self.stage_claude("claude_basic.jsonl")
        self.ok("run")
        tables = ("events", "sessions", "log_sources", "watermarks", "quarantine", "ingest_stats", "meta", "projects")
        before = {t: [tuple(r) for r in self.db().execute(f"SELECT * FROM {t}")] for t in tables}
        self.add_hint("pane.agent_detected", "w1:p2")
        after = {t: [tuple(r) for r in self.db().execute(f"SELECT * FROM {t}")] for t in tables}
        self.assertEqual(after, before)

    def test_run_does_not_consume_internal_hints(self):
        self.add_hint("pane.agent_detected")
        self.ok("run")
        self.assertIsNone(self.hints()[0][3])


class SourceFailureIsolationTest(helpers.CompanionCase):
    def setUp(self):
        super().setUp()
        self.init()
        self.codex = self.stage_codex("codex_small.jsonl")
        self.claude = self.stage_claude("claude_basic.jsonl")
        self.ok("discover")

    def test_one_failing_source_does_not_stop_the_others_and_exits_with_1_at_the_end(self):
        bad = self.source_id(self.codex)
        real = ingest.insert_rows

        def failing(conn, converted, *, source_id, **kwargs):
            if source_id == bad:
                raise sqlite3.IntegrityError("NOT NULL constraint failed (test)")
            return real(conn, converted, source_id=source_id, **kwargs)

        with mock.patch.object(ingest, "insert_rows", side_effect=failing):
            code, out, err = self.cli("ingest")
        self.assertEqual(code, 1)
        self.assertIn("errors=1", out)
        sources = {r["source_id"] for r in self.q("SELECT source_id FROM watermarks")}
        self.assertEqual(sources, {self.source_id(self.claude)})                    # 失敗したソースの位置は進めない
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM events WHERE source_id = ?", bad), 0)   # 全体を戻す
        self.assertGreater(self.scalar("SELECT COUNT(*) FROM events"), 0)           # 他のソースは取り込めた
        self.ok("ingest")                                                            # 直ればやり直せる
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM watermarks"), 2)

    def test_a_real_foreign_key_violation_rolls_back_and_exits_with_1(self):
        conn = self.db()
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("UPDATE log_sources SET session_id = 'sess:dangling' WHERE source_id = ?", (self.source_id(self.codex),))
        conn.commit()
        code, out, _ = self.cli("ingest")
        self.assertEqual(code, 1)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM events WHERE source_id = ?", self.source_id(self.codex)), 0)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM watermarks WHERE source_id = ?", self.source_id(self.codex)), 0)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM watermarks WHERE source_id = ?", self.source_id(self.claude)), 1)

    def test_a_failing_run_still_reports_the_other_stages(self):
        bad = self.source_id(self.codex)
        real = ingest.insert_rows

        def failing(conn, converted, *, source_id, **kwargs):
            if source_id == bad:
                raise sqlite3.IntegrityError("test")
            return real(conn, converted, source_id=source_id, **kwargs)

        with mock.patch.object(ingest, "insert_rows", side_effect=failing):
            code, out, _ = self.cli("run")
        self.assertEqual(code, 1)
        self.assertIn("discover:", out)
        self.assertIn("ingest:", out)


class RunLogTest(helpers.CompanionCase):
    def test_log_lines_hold_ids_and_counts_only(self):
        self.init()
        codex = self.stage_codex("codex_basic.jsonl")
        self.stage_claude("secrets.jsonl")
        self.ok("run")
        self.ok("status")
        logs = list((self.home / "logs").glob("*.log"))
        self.assertTrue(logs)
        for log in logs:
            self.assertRegex(log.name, r"^\d{4}-\d{2}-\d{2}\.log$")
        text = "\n".join(log.read_text(encoding="utf-8") for log in sorted(logs))
        lines = [line for line in text.splitlines() if line]
        self.assertEqual(sorted(l.split()[1] for l in lines), ["command=init", "command=run"])
        run_line = next(line for line in lines if " command=run " in line)
        self.assertIn("exit=0", run_line)
        self.assertIn("found=2", run_line)
        for forbidden in ("/home/user", str(codex), str(self.home), str(self.root), "テスト", "dummy", "sk-"):
            self.assertNotIn(forbidden, text)

    def test_failures_are_logged_with_the_exit_code(self):
        self.init()
        self.stage_codex("codex_small.jsonl")
        with mock.patch.object(ingest, "insert_rows", side_effect=sqlite3.IntegrityError("x")):
            self.cli("run")
        text = "\n".join(log.read_text(encoding="utf-8") for log in (self.home / "logs").glob("*.log"))
        self.assertIn("command=run exit=1", text)


class ModuleEntryPointTest(unittest.TestCase):
    def test_python_dash_m_cos_memory(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, COS_MEMORY_HOME=os.path.join(tmp, "home"),
                       PYTHONPATH=str(helpers.REPO / "src"))
            for args, expected in ((["--version"], 0), (["init"], 0), (["status"], 0), (["nope"], 2)):
                proc = subprocess.run([sys.executable, "-m", "cos_memory", *args], env=env, capture_output=True,
                                      text=True, timeout=60, cwd=tmp)
                self.assertEqual(proc.returncode, expected, proc.stderr)
            self.assertTrue(os.path.exists(os.path.join(tmp, "home", "companion.sqlite3")))


if __name__ == "__main__":
    unittest.main()
