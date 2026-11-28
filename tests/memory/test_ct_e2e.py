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

    def test_sync_stops_on_ingest_error_without_running_later_stages(self):
        add_msg(self.h, "u1", "user", "短い発言", ts=1)
        self.ready_ct()
        with mock.patch("cos_memory.cli.cmd_ct_ingest", return_value=1), \
             mock.patch("cos_memory.cli.cmd_ct_build") as build:
            code, output, _ = self.cli("ct", "sync")
        self.assertEqual(code, 1)
        self.assertNotIn("ct sync: build", output)
        build.assert_not_called()
