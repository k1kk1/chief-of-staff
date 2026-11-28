"""CLI 経路の ct sync E2E（合成入力・Fake provider・一時 home のみ）。"""
import json
from unittest import mock

from test_ct_ingest import CtCase, add_msg


class FakeProvider:
    name = "fake"
    model = "fake-model"
    effort = ""
    last_usage = None

    def complete(self, prompt):
        return "固定要約"


class ConversationSyncE2E(CtCase):
    def use_pi_summary(self):
        """ct_summary の既定は apple-fm（実 FM を呼ぶ）なので 試験は pi の Fake に固定する。"""
        cos = self.root / "cos"
        cos.mkdir(exist_ok=True)
        (cos / "config.toml").write_text('[functions.ct_summary]\nagent = "pi"\n', encoding="utf-8")

    def test_sync_then_view_expand_and_ask_via_cli(self):
        add_msg(self.h, "u1", "user", "前に何を依頼しましたか。短い発言です", ts=1)
        add_msg(self.h, "a1", "assistant", "作業の手順を確認しました", ts=2)
        self.ready_ct('\n[review]\nprovider = "pi"\n')
        self.use_pi_summary()
        with mock.patch("cos_memory.review.provider.make_provider", return_value=FakeProvider()) as make_provider:
            output = self.ok("ct", "sync")
        self.assertEqual(make_provider.call_args.kwargs["purpose"], "conversation_summary")
        self.assertLess(output.index("ct sync: ingest"), output.index("ct sync: build"))
        self.assertLess(output.index("ct sync: build"), output.index("ct sync: view"))
        self.assertLess(output.index("ct sync: view"), output.index("ct sync: index"))
        self.assertRegex(output, r"(?m)^ct view: entries=\d+$")
        self.assertNotIn("前に何を依頼しましたか", output)
        index = self.home / "conversation" / "index.md"
        self.assertTrue(index.is_file())
        self.assertIn("件数: 2", index.read_text())
        view = self.ok("ct", "view")
        self.assertIn("前に何を依頼しましたか", view)
        self.assertNotIn("ct view: entries=", view)
        expanded = self.ok("ct", "expand", "--id", "0", "--size", "1")
        self.assertIn("元の発言", expanded)
        self.assertIn("前に何を依頼しましたか", expanded)
        asked = self.ok("ct", "ask", "前に何を依頼しましたか")
        self.assertIn("route=tree", asked)
        self.assertIn("前に何を依頼しましたか", asked)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM ct_items"), 2)
        self.ok("ct", "sync")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM ct_items"), 2)

    def test_claude_jsonl_long_leaf_build_uses_configured_source_for_expansion(self):
        log = self.root / "manager.jsonl"
        source_text = "長文の管理役メッセージです。" * 60
        record = {"type": "user", "uuid": "u-long", "sessionId": "manager-session",
                  "timestamp": "2026-11-27T00:00:00Z", "isSidechain": False,
                  "origin": {"kind": "human"}, "message": {"content": [{"type": "text", "text": source_text}]}}
        log.write_text(json.dumps(record, ensure_ascii=False) + "\n", encoding="utf-8")
        self.ready_ct(f'claude_jsonl = {json.dumps(str(log))}\n\n[review]\nprovider = "pi"\n')
        self.use_pi_summary()
        with mock.patch("cos_memory.review.provider.make_provider", return_value=FakeProvider()):
            output = self.ok("ct", "sync")
        self.assertIn("ct sync: build", output)
        self.assertEqual(self.scalar("SELECT kind FROM ct_nodes WHERE level=0 AND idx=0"), "summary")
        expanded = self.ok("ct", "expand", "--id", "0", "--size", "1")
        self.assertIn(source_text, expanded)

    def test_sync_defaults_to_title_routing_but_builds_main_and_honors_explicit_target(self):
        from cos_memory.conversation import claude_sessions
        log = self.root / "registered-manager.jsonl"
        session = "sync-manager-session"

        def row(uid, text, second):
            return json.dumps({"type": "user", "uuid": uid, "sessionId": session,
                               "timestamp": f"2026-01-01T00:00:0{second}Z", "isSidechain": False,
                               "origin": {"kind": "human"},
                               "message": {"content": [{"type": "text", "text": text}]}}) + "\n"

        log.write_text(row("u1", "auto global", 0), encoding="utf-8")
        self.init()
        claude_sessions.register(self.home, {"session_id": session, "transcript_path": str(log)}, "orca_session_id:sync")
        build_args, view_args, index_args = [], [], []
        with mock.patch.object(claude_sessions, "_title", return_value="COS Orchestrator | 全体"), \
             mock.patch("cos_memory.cli.cmd_ct_build", side_effect=lambda args: build_args.append(args) or 0), \
             mock.patch("cos_memory.cli.cmd_ct_view", side_effect=lambda args: view_args.append(args) or 0), \
             mock.patch("cos_memory.cli.cmd_ct_index", side_effect=lambda args: index_args.append(args) or 0):
            self.ok("ct", "sync")
            self.assertEqual([args.conversation for args in build_args], ["main", "cos-orchestrator:global"])
            self.assertEqual([args.conversation for args in view_args], ["main", "cos-orchestrator:global"])
            self.assertEqual([args.conversation for args in index_args], ["main", "cos-orchestrator:global"])
            self.assertEqual(self.scalar("SELECT COUNT(*) FROM ct_items WHERE conv_id='cos-orchestrator:global'"), 1)
            with log.open("a", encoding="utf-8") as stream:
                stream.write(row("u2", "explicit main", 1))
            self.ok("ct", "sync", "--conversation", "main")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM ct_items WHERE conv_id='main'"), 1)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM ct_items WHERE conv_id='cos-orchestrator:global'"), 1)
        parser = __import__("cos_memory.cli", fromlist=["build_parser"]).build_parser()
        self.assertIsNone(parser.parse_args(["ct", "sync"]).conversation)
        self.assertEqual(parser.parse_args(["ct", "sync", "--conversation", "main"]).conversation, "main")
        from argparse import Namespace
        from cos_memory import cli
        ingest_args, compat_build, compat_view, compat_index = [], [], [], []
        with mock.patch.object(cli, "cmd_ct_ingest", side_effect=lambda args: ingest_args.append(args) or 0), \
             mock.patch.object(cli, "cmd_ct_build", side_effect=lambda args: compat_build.append(args) or 0), \
             mock.patch.object(cli, "cmd_ct_view", side_effect=lambda args: compat_view.append(args) or 0), \
             mock.patch.object(cli, "cmd_ct_index", side_effect=lambda args: compat_index.append(args) or 0):
            self.assertEqual(cli.cmd_ct_sync(Namespace(limit=5)), 0)
        self.assertIsNone(ingest_args[0].conversation)
        self.assertEqual((compat_build[0].conversation, compat_view[0].conversation, compat_index[0].conversation),
                         ("main", "main", "main"))

    def test_sync_shares_limit_and_refreshes_all_conversations_after_budget(self):
        from argparse import Namespace
        from types import SimpleNamespace
        from cos_memory import cli

        self.init()
        db = self.db()
        db.execute("INSERT OR IGNORE INTO ct_conversations VALUES ('main','now')")
        db.execute("INSERT OR IGNORE INTO ct_conversations VALUES ('cos-orchestrator:global','now')")
        db.commit()
        build_args, view_args, index_args = [], [], []

        def build(args):
            build_args.append(args)
            args._result_sink.append(SimpleNamespace(calls=3 if len(build_args) == 1 else 0))
            return 0 if len(build_args) == 1 else cli.EXIT_BUDGET

        with mock.patch.object(cli, "cmd_ct_ingest", return_value=0), \
             mock.patch.object(cli, "cmd_ct_build", side_effect=build), \
             mock.patch.object(cli, "cmd_ct_view", side_effect=lambda args: view_args.append(args) or 0), \
             mock.patch.object(cli, "cmd_ct_index", side_effect=lambda args: index_args.append(args) or 0):
            self.assertEqual(cli.cmd_ct_sync(Namespace(limit=5)), cli.EXIT_BUDGET)

        self.assertEqual([(a.conversation, a.limit) for a in build_args],
                         [("main", 5), ("cos-orchestrator:global", 2)])
        self.assertEqual([a.conversation for a in view_args], ["main", "cos-orchestrator:global"])
        self.assertEqual([a.conversation for a in index_args], ["main", "cos-orchestrator:global"])

    def test_sync_failed_provider_call_consumes_shared_limit_before_other_conversation(self):
        from cos_memory.conversation import claude_sessions
        from cos_memory.review.provider import ProviderError

        add_msg(self.h, "main-long", "user", "main message " * 100, ts=1)
        log = self.root / "global-long.jsonl"
        session = "sync-global-long"
        record = {"type": "user", "uuid": "global-long", "sessionId": session,
                  "timestamp": "2026-01-01T00:00:02Z", "isSidechain": False,
                  "origin": {"kind": "human"},
                  "message": {"content": [{"type": "text", "text": "global message " * 100}]}}
        log.write_text(json.dumps(record, ensure_ascii=False) + "\n", encoding="utf-8")
        self.ready_ct(f'claude_jsonl = {json.dumps(str(log))}\n[review]\nprovider = "pi"\n')
        self.use_pi_summary()
        claude_sessions.register(self.home, {"session_id": session, "transcript_path": str(log)}, "orca_session_id:sync")

        class FailingProvider:
            name = "fake"
            model = "fake-model"
            effort = ""
            last_usage = None

            def __init__(self):
                self.calls = []

            def complete(self, prompt):
                self.calls.append(prompt)
                raise ProviderError("temporary")

        provider = FailingProvider()
        with mock.patch.object(claude_sessions, "_title", return_value="COS Orchestrator | 全体"), \
             mock.patch("cos_memory.review.provider.make_provider", return_value=provider):
            output = self.ok("ct", "sync", "--limit", "1")

        self.assertEqual(len(provider.calls), 1)
        self.assertIn("ct sync: build", output)
        self.assertTrue((self.home / "conversation" / "index.md").is_file())
        self.assertTrue((self.home / "conversation" / "cos-orchestrator-global" / "index.md").is_file())

    def test_sync_stops_on_ingest_error_without_running_later_stages(self):
        add_msg(self.h, "u1", "user", "短い発言", ts=1)
        self.ready_ct()
        with mock.patch("cos_memory.cli.cmd_ct_ingest", return_value=1), \
             mock.patch("cos_memory.cli.cmd_ct_build") as build:
            code, output, _ = self.cli("ct", "sync")
        self.assertEqual(code, 1)
        self.assertNotIn("ct sync: build", output)
        build.assert_not_called()
