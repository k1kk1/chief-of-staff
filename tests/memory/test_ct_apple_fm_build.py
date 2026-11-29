"""会話木 build と Apple FM・luna fallback の接続（subprocess・provider は Mock・一時 DB のみ）。"""
import hashlib
import json
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cos_memory.conversation.apple_fm import (
    AppleFmError,
    AppleFmProvider,
    AppleFmRejected,
    AppleFmTimeout,
    FallbackSummaryProvider,
    parse_line,
)
from cos_memory.conversation.build import build_tree
from cos_memory.conversation.hdb import source_key
from cos_memory.conversation.schema import create_tables
from cos_memory.conversation.tree import TreeStats, add_leaf
from cos_memory.learn import tokens_used_today
from cos_memory.review.provider import ProviderUsageLimit


class Luna:
    name = "pi"
    model = "openai/gpt-6-luna"
    effort = "medium"
    last_model = None
    last_usage = (100, 20)

    def __init__(self):
        self.calls = []

    def complete(self, prompt):
        self.calls.append(prompt)
        return "luna 要約"


class Fm:
    """prompt ごとに応答を決める Apple FM の Mock（例外なら失敗）。"""
    name = "apple-fm"
    model = "fm/system"
    effort = "off"
    last_model = None
    last_usage = None

    def __init__(self, outcomes):
        self.outcomes = outcomes
        self.calls = []

    def complete(self, prompt):
        self.calls.append(prompt)
        out = self.outcomes[len(self.calls) - 1]
        if isinstance(out, Exception):
            raise out
        return out


class AppleFmBuildTest(unittest.TestCase):
    TEXTS = ("a" * 600, "b" * 600, "c" * 600)   # 3件とも 512 バイト超（親は要約が短いので concat）

    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        src = tempfile.TemporaryDirectory()
        self.addCleanup(src.cleanup)
        self.hermes = Path(src.name) / "hermes.db"
        h = sqlite3.connect(self.hermes)
        h.executescript("CREATE TABLE sessions(id TEXT,source TEXT); CREATE TABLE messages(id INTEGER PRIMARY KEY,session_id TEXT,role TEXT,content TEXT,timestamp REAL,message_uid TEXT,_compressed_summary INTEGER,tool_calls TEXT);")
        h.execute("INSERT INTO sessions VALUES('s','local')")
        for i, text in enumerate(self.TEXTS):
            h.execute("INSERT INTO messages(session_id,role,content,timestamp,message_uid) VALUES('s','user',?,?,?)", (text, i, str(i)))
        h.commit()
        h.close()
        create_tables(self.db)
        self.db.execute("CREATE TABLE audit_metrics(job_kind,job_ref,input_tokens,output_tokens,retries,elapsed_ms,cpu_ms,recorded_at)")
        self.db.execute("INSERT INTO ct_conversations VALUES ('main','now')")
        key = source_key(self.hermes)
        for i, text in enumerate(self.TEXTS):
            self.db.execute("INSERT INTO ct_items(conv_id,seq,source_key,session_id,message_uid,part,role,occurred_at,appended_at,content_hash,byte_len) VALUES ('main',?,?,?,?,?,'user','now','now',?,?)",
                            (i, key, "s", str(i), "body", hashlib.sha256(text.encode()).hexdigest(), len(text)))
            add_leaf(self.db, i, kind="summary", line=text, reason=None, limit=512, now="now", stats=TreeStats())
        self.db.commit()

    def build(self, fm, luna, **kw):
        provider = FallbackSummaryProvider(fm, luna)
        args = dict(line_limit=512, limit=10, daily_budget=1000, timezone_name="UTC", hermes_db=self.hermes)
        args.update(kw)
        return provider, build_tree(self.db, provider, **args)

    def leaf(self, idx):
        return self.db.execute("SELECT line,provider,model FROM ct_nodes WHERE level=0 AND idx=?", (idx,)).fetchone()

    def kinds(self):
        return [r[0] for r in self.db.execute("SELECT job_kind FROM audit_metrics ORDER BY rowid")]

    def test_success_uses_fm_only_and_is_not_counted_in_daily_budget(self):
        fm, luna = Fm(["fm1", "fm2", "fm3"]), Luna()
        _, result = self.build(fm, luna, daily_budget=1)
        self.assertEqual((result.built >= 3, result.failures, result.budget_exhausted), (True, 0, False))
        self.assertEqual(luna.calls, [])
        self.assertEqual([self.leaf(i)["line"] for i in range(3)], ["fm1", "fm2", "fm3"])
        self.assertEqual(self.leaf(0)["provider"], "apple-fm")
        self.assertEqual(set(self.kinds()), {"ct_summary_fm"})
        self.assertEqual(tokens_used_today(self.db, "UTC"), 0)

    def test_timeout_falls_back_for_that_item_only(self):
        fm, luna = Fm(["fm1", AppleFmTimeout("60"), "fm3"]), Luna()
        provider, result = self.build(fm, luna)
        self.assertEqual(result.failures, 0)
        self.assertEqual(len(luna.calls), 1)
        self.assertEqual(len(fm.calls), 3)            # 後続1件も FM で処理された
        self.assertEqual([self.leaf(i)["line"] for i in range(3)], ["fm1", "luna 要約", "fm3"])
        self.assertEqual(self.leaf(1)["provider"], "pi")
        self.assertEqual(self.leaf(1)["model"], "openai/gpt-6-luna")
        self.assertEqual(self.leaf(2)["provider"], "apple-fm")
        self.assertEqual(self.kinds(), ["ct_summary_fm", "ct_summary", "ct_summary_fm"])
        self.assertEqual(tokens_used_today(self.db, "UTC"), 120)   # luna の分だけ日次上限に入る
        self.assertEqual(provider.last_fm_failure_kind, "none")  # 後続のFM成功で最新呼出状態へ戻る

    def test_error_and_rejected_output_fall_back(self):
        fm = Fm([AppleFmRejected("json"), AppleFmError("exit"), "fm3"])
        luna = Luna()
        provider, _ = self.build(fm, luna)
        self.assertEqual(len(luna.calls), 2)
        self.assertEqual(provider.last_fm_failure_kind, "none")
        self.assertEqual([self.leaf(i)["line"] for i in range(3)], ["luna 要約", "luna 要約", "fm3"])

    def test_fallback_exposes_allowlisted_apple_failure_kind(self):
        provider = FallbackSummaryProvider(Fm([AppleFmTimeout("private"), "unused"]), Luna())
        provider.complete("synthetic prompt")
        self.assertEqual(provider.last_fm_failure_kind, "timeout")
        provider = FallbackSummaryProvider(Fm([AppleFmRejected("private"), "unused"]), Luna())
        provider.complete("synthetic prompt")
        self.assertEqual(provider.last_fm_failure_kind, "rejected")

    def test_fallback_failure_fails_only_that_item(self):
        class BadLuna(Luna):
            def complete(self, prompt):
                from cos_memory.review.provider import ProviderTimeout
                raise ProviderTimeout("pi_timeout")
        fm = Fm([AppleFmTimeout("60"), "fm2", "fm3"])
        _, result = self.build(fm, BadLuna())
        self.assertEqual(result.failures, 1)
        self.assertEqual(result.failure_kinds, {"ProviderTimeout": 1})
        self.assertIsNone(self.leaf(0))
        self.assertEqual([self.leaf(i)["line"] for i in (1, 2)], ["fm2", "fm3"])

    def test_fallback_respects_daily_budget_but_fm_continues(self):
        from cos_memory.util import now_iso
        self.db.execute("INSERT INTO audit_metrics VALUES('learn','x',500,500,0,0,NULL,?)", (now_iso(),))
        self.db.commit()
        fm, luna = Fm(["fm1", AppleFmTimeout("60"), "fm3"]), Luna()
        _, result = self.build(fm, luna, daily_budget=1000)
        self.assertTrue(result.budget_exhausted)
        self.assertEqual(luna.calls, [])
        self.assertEqual(len(fm.calls), 3)
        self.assertEqual([bool(self.leaf(i)) for i in range(3)], [True, False, True])
        self.assertEqual(self.db.execute("SELECT state,attempts FROM ct_work WHERE level=0 AND idx=1").fetchone()[1], 0)

    def test_fallback_usage_limit_stops_build(self):
        class LimitLuna(Luna):
            def complete(self, prompt):
                raise ProviderUsageLimit("pi_usage_limit")
        fm = Fm([AppleFmTimeout("60"), "fm2", "fm3"])
        _, result = self.build(fm, LimitLuna())
        self.assertTrue(result.usage_limit)
        self.assertEqual(len(fm.calls), 1)

    def test_symbol_prefixed_plain_summary_is_accepted_but_json_and_empty_are_rejected(self):
        self.assertEqual(parse_line("[TODO] 対応方針を確認する"), "[TODO] 対応方針を確認する")
        self.assertEqual(parse_line("{要点} 次の手順を確認する"), "{要点} 次の手順を確認する")
        for output in ("[1, 2]", "", "  \n", "{bad"):
            with self.subTest(output=output), self.assertRaises(AppleFmRejected):
                parse_line(output)

    def test_apple_fm_provider_default_timeout_and_subprocess_mock(self):
        done = subprocess.CompletedProcess([], 0, stdout='{"line": "要約"}', stderr="")
        with mock.patch("subprocess.run", return_value=done) as run:
            self.assertEqual(AppleFmProvider().complete("本文"), "要約")
        self.assertEqual(run.call_args.kwargs["timeout"], 60.0)
        with mock.patch("subprocess.run", side_effect=subprocess.TimeoutExpired("fm", 60)):
            with self.assertRaises(AppleFmTimeout):
                AppleFmProvider().complete("本文")


class CtBuildSelectionTest(unittest.TestCase):
    """cmd_ct_build の実行役の選択（~/.cos の機能別設定）。DB は触れず build_tree を差し替える。"""

    def run_build(self, cos_toml, **ns):
        import argparse
        import os
        from cos_memory import cli
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "cos").mkdir()
            if cos_toml is not None:
                (root / "cos" / "config.toml").write_text(cos_toml, encoding="utf-8")
            captured = {}

            def fake_build(conn, provider, **kw):
                captured["provider"], captured["kw"] = provider, kw
                from cos_memory.conversation.build import BuildResult
                return BuildResult()

            paths = mock.Mock(config=root / "config.toml", lock=root / "lock", db=root / "db")
            with mock.patch.dict(os.environ, {"COS_HOME": str(root / "cos")}), \
                 mock.patch.object(cli, "resolve_paths", return_value=paths), \
                 mock.patch.object(cli, "_require_home"), \
                 mock.patch.object(cli, "load_config", return_value=mock.Mock(review=mock.Mock(provider="pi", model=lambda *_: "x", effort=None, daily_token_budget=100, review_max_input_tokens=100), timezone="UTC", conversation=mock.Mock(line_max_bytes=512, hermes_db=None, claude_jsonl=None))), \
                 mock.patch.object(cli, "WriterLock"), \
                 mock.patch.object(cli, "_open_db"), \
                 mock.patch.object(cli, "_redactor"), \
                 mock.patch("cos_memory.conversation.build.build_tree", side_effect=fake_build):
                args = argparse.Namespace(dry_run=False, retry_failed=False, limit=1, provider=None, model=None, effort=None)
                for k, v in ns.items():
                    setattr(args, k, v)
                cli.cmd_ct_build(args)
            return captured

    def test_default_is_apple_fm_with_luna_fallback_even_if_review_is_pi(self):
        got = self.run_build(None)
        provider = got["provider"]
        self.assertIsInstance(provider, FallbackSummaryProvider)
        self.assertIsInstance(provider.primary, AppleFmProvider)
        self.assertEqual(provider.fallback.model, "openai/gpt-6-luna")
        self.assertIsNone(got["kw"]["origin"])

    def test_explicit_function_setting_selects_pi(self):
        got = self.run_build('[functions.ct_summary]\nagent = "pi"\nmodel = "openai/gpt-6-luna"\n')
        self.assertEqual(got["provider"].name, "pi")
        self.assertEqual(got["kw"]["origin"][0], "pi")


if __name__ == "__main__":
    unittest.main()
