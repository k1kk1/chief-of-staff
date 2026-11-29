"""AIDD-043：start codex・knowledge revoke・backup。偽の pi / codex だけを使い 実 Codex・Pi は起動しない。"""

import json
import os
import re
import sqlite3
import stat
import subprocess
import sys
import unittest

import helpers
from cos_memory import session_start
from test_learn import FAKE_PI, LearnBase

FAKE_CODEX = r'''#!/usr/bin/env python3
import json, os, sys
open(os.environ["FAKE_CODEX_LOG"], "w").write(json.dumps(sys.argv[1:]))
'''


class StartBase(LearnBase):
    def setUp(self):
        super().setUp()
        codex = self.bin / "codex"
        codex.write_text(FAKE_CODEX)
        codex.chmod(codex.stat().st_mode | stat.S_IXUSR)
        self.codex_log = self.root / "codex.log"
        os.environ["FAKE_CODEX_LOG"] = str(self.codex_log)
        self.addCleanup(os.environ.pop, "FAKE_CODEX_LOG", None)

    def run_start(self, *args):
        """子プロセスで実行（os.execvp が現プロセスを置き換えるため）。"""
        src = str(helpers.REPO / "src")
        env = dict(os.environ, PYTHONPATH=src)
        return subprocess.run([sys.executable, "-m", "cos_memory", "start", "codex", *args],
                              env=env, cwd=self.root, capture_output=True, text=True)

    def codex_args(self):
        return json.loads(self.codex_log.read_text())

    def learn_one(self):
        self.stage_candidate()
        self.provider_config()
        self.ok("learn")
        return self.scalar("SELECT memory_id FROM memory_entries WHERE status='published'")


class StartTest(StartBase):
    def test_start_passes_knowledge_and_extra_args(self):
        mid = self.learn_one()
        res = self.run_start("--project", "proj-a", "--", "--model", "x")
        self.assertEqual(res.returncode, 0, res.stderr)
        args = self.codex_args()
        self.assertEqual(args[0], "-c")
        self.assertTrue(args[1].startswith("developer_instructions="))
        self.assertIn("設定を変えたら再読込の要否を確認する。", args[1])
        self.assertIn(mid, args[1])
        self.assertIn("`cos knowledge revoke <id>", args[1])
        self.assertEqual(args[2:], ["--model", "x"])

    def test_start_with_no_knowledge_still_launches_without_c(self):
        self.init()
        res = self.run_start("--project", "proj-a")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.codex_args(), [])

    def test_print_does_not_launch_and_unknown_project_is_config_error(self):
        self.learn_one()
        code, out, _ = self.cli("start", "codex", "--project", "proj-a", "--print")
        self.assertEqual(code, 0)
        self.assertIn("設定を変えたら", out)
        self.assertFalse(self.codex_log.exists())
        code, _, err = self.cli("start", "codex", "--project", "nope", "--print")
        self.assertEqual(code, 2)
        code, _, err = self.cli("start", "codex", "--print")      # cwd は許可 project の外
        self.assertEqual(code, 2)

    def test_project_resolved_from_cwd(self):
        self.learn_one()
        cwd = self.root / "work"
        cwd.mkdir()
        cwd = cwd.resolve()
        self.write_config({"proj-a": [str(cwd)]}, extra='\n[review]\nprovider = "pi"\n')
        src = str(helpers.REPO / "src")
        res = subprocess.run([sys.executable, "-m", "cos_memory", "start", "codex"],
                             env=dict(os.environ, PYTHONPATH=src), cwd=cwd, capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("developer_instructions=", self.codex_args()[1])

    def test_toml_string_is_valid_basic_string(self):
        import tomllib
        text = "a\"b\\c\nd\te\x01\x7f日本語"
        self.assertEqual(tomllib.loads("v = " + session_start.toml_string(text))["v"], text)


class UncertaintyTest(StartBase):
    def set_unc(self, raw):
        conn = self.db()
        conn.execute("UPDATE knowledge_proposals SET uncertainties=?", (raw,))
        conn.commit()

    def test_shown_in_list_and_start_after_knowledge(self):
        mid = self.learn_one()
        self.set_unc(json.dumps(["要確認 A", "B\n  c", "C", "D"]))
        out = self.ok("knowledge", "list")
        self.assertIn("  未確認: 要確認 A", out)
        self.assertIn("  未確認: B c", out)
        self.assertNotIn("未確認: D", out)
        res = self.run_start("--project", "proj-a", "--print")
        self.assertRegex(res.stdout, rf"\[memory {mid} 自動\]\s.*\n  未確認: 要確認 A\n  未確認: B c\n  未確認: C\n")
        self.assertNotIn("未確認: D", res.stdout)

    def test_absent_empty_or_broken_json_shows_nothing(self):
        self.learn_one()
        for raw in ("[]", "{broken", '{"a":1}', "[1, null, \"  \"]"):
            self.set_unc(raw)
            self.assertNotIn("未確認", self.ok("knowledge", "list"), raw)
            self.assertNotIn("未確認", self.run_start("--project", "proj-a", "--print").stdout, raw)

    def test_truncates_to_150_chars_and_build_instructions_default(self):
        self.learn_one()
        self.set_unc(json.dumps(["あ" * 200]))
        self.assertIn("  未確認: " + "あ" * 150 + "\n", self.ok("knowledge", "list"))
        self.assertNotIn("あ" * 151, self.ok("knowledge", "list"))
        self.assertNotIn("未確認", session_start.build_instructions("p", [("memory", "m1", "t")]))


class RevokeAndBackupTest(StartBase):
    def test_revoke_removes_from_start_and_unknown_id_errors(self):
        mid = self.learn_one()
        code, _, err = self.cli("knowledge", "revoke", "nope", "--reason", "x")
        self.assertEqual(code, 2)
        self.assertIn("指定が見つからない: 知識 id nope は無い", err)
        self.assertNotIn("設定の誤り", err)
        self.ok("knowledge", "revoke", mid, "--reason", "もう当てはまらない")
        self.assertEqual(self.scalar("SELECT status FROM memory_entries WHERE memory_id=?", mid), "revoked")
        self.assertEqual(self.scalar("SELECT note FROM approvals WHERE action='revoke'"), "もう当てはまらない")
        code, _, err = self.cli("knowledge", "revoke", mid, "--reason", "again")   # 取り消し済み
        self.assertEqual(code, 2)
        res = self.run_start("--project", "proj-a")
        self.assertEqual(self.codex_args(), [])

    def test_backup_copies_db_0600_and_never_overwrites(self):
        self.learn_one()
        out = self.root / "copy.sqlite3"
        self.ok("backup", "--output", str(out))
        self.assertEqual(stat.S_IMODE(out.stat().st_mode), 0o600)
        conn = sqlite3.connect(out)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM memory_entries").fetchone()[0], 1)
        conn.close()
        code, _, _ = self.cli("backup", "--output", str(out))
        self.assertEqual(code, 2)
        self.ok("backup")
        self.assertEqual(len(list((self.home / "backups").glob("*.sqlite3"))), 1)


class SessionEndToEndTest(StartBase):
    def test_learn_start_revoke_start_learn(self):
        prompts = self.root / "prompts.log"
        (self.bin / "pi").write_text(FAKE_PI.replace(
            "prompt = sys.stdin.read()\n",
            "prompt = sys.stdin.read()\nopen(os.environ['FAKE_PI_PROMPT'], 'a').write(prompt + '\\n=====\\n')\n"))
        os.environ["FAKE_PI_PROMPT"] = str(prompts)
        self.addCleanup(os.environ.pop, "FAKE_PI_PROMPT", None)
        self.stage_candidate(2)
        self.provider_config()
        self.ok("learn", "--limit", "1")
        mid = self.scalar("SELECT memory_id FROM memory_entries WHERE status='published'")
        self.assertEqual(self.run_start("--project", "proj-a").returncode, 0)
        self.assertIn(mid, self.codex_args()[1])
        self.ok("knowledge", "revoke", mid, "--reason", "この手順は古い")
        self.assertEqual(self.run_start("--project", "proj-a").returncode, 0)
        self.assertEqual(self.codex_args(), [])
        self.ok("learn", "--limit", "1")
        second = prompts.read_text().split("=====")[1]
        self.assertIn("revoked_knowledge", second)
        self.assertIn("設定を変えたら再読込の要否を確認する。", second)
        self.assertIn("この手順は古い", second)
        self.assertNotIn("revoked_knowledge", prompts.read_text().split("=====")[0])


class ManualKnowledgeTest(StartBase):
    TEXT = "手動で追加した決まり事"

    def add(self, *extra, text=None):
        return self.cli("knowledge", "add", text or self.TEXT, "--project", "proj-a", *extra)

    def test_add_publishes_records_origin_and_starts_with_label(self):
        self.init()
        code, out, _ = self.add("--note", "根拠メモ")
        self.assertEqual(code, 0)
        kid = self.scalar("SELECT memory_id FROM memory_entries")
        self.assertTrue(kid.startswith("manual:"))
        self.assertEqual(self.q("SELECT origin,author,note FROM knowledge_origins WHERE knowledge_id=? AND version=1", kid)[0][:], ("manual", "owner", "根拠メモ"))
        self.assertEqual(self.scalar("SELECT count(*) FROM knowledge_proposals"), 0)
        self.assertEqual(self.scalar("SELECT count(*) FROM review_jobs"), 0)
        self.assertEqual(self.scalar("SELECT state FROM projections WHERE target_id='proj-a|all'"), "planned")
        self.assertEqual(self.scalar("SELECT actor FROM approvals WHERE action='approve' AND proposal_id IS NULL"), "owner")
        self.assertEqual(self.run_start("--project", "proj-a").returncode, 0)
        self.assertIn(f"[memory {kid} 手動] {self.TEXT}", self.codex_args()[1])

    def test_add_rejects_long_empty_secret_duplicate_and_bad_project(self):
        self.init()
        self.assertEqual(self.add(text="あ" * 301)[0], 2)
        self.assertEqual(self.add(text="   ")[0], 2)
        self.assertEqual(self.add(text="key sk-abcdefghijklmnopqrstuvwxyz0123456789ABCD")[0], 2)
        self.assertEqual(self.scalar("SELECT count(*) FROM memory_entries"), 0)
        self.assertEqual(self.add()[0], 0)
        self.assertEqual(self.add()[0], 2)   # 公開中の同じ文
        self.assertEqual(self.cli("knowledge", "add", "x", "--project", "nope")[0], 2)

    def test_revoke_then_readd_and_revoked_section(self):
        self.init()
        self.ok("knowledge", "add", self.TEXT, "--project", "proj-a", "--by", "me")
        kid = self.scalar("SELECT memory_id FROM memory_entries")
        self.ok("knowledge", "revoke", kid, "--reason", "古い")
        from cos_memory import learn
        conn = sqlite3.connect(self.home / "companion.sqlite3")
        conn.row_factory = sqlite3.Row
        self.assertIn(self.TEXT, learn.revoked_section(conn, "proj-a", "base", 100000))
        conn.close()
        self.assertEqual(self.run_start("--project", "proj-a").returncode, 0)
        self.assertEqual(self.codex_args(), [])
        self.ok("knowledge", "add", self.TEXT, "--project", "proj-a")
        self.assertEqual(self.scalar("SELECT max(version) FROM memory_entries WHERE memory_id=?", kid), 2)
        self.assertEqual(self.scalar("SELECT origin FROM knowledge_origins WHERE knowledge_id=? AND version=2", kid), "manual")

    def test_list_shows_and_filters_origin_and_auto_start_label(self):
        mid = self.learn_one()
        self.ok("knowledge", "add", self.TEXT, "--project", "proj-a")
        self.assertEqual(self.scalar("SELECT origin FROM knowledge_origins WHERE knowledge_id=?", mid), "auto")
        out = self.ok("knowledge", "list")
        self.assertIn("手動", out)
        self.assertIn("自動", out)
        manual = self.ok("knowledge", "list", "--origin", "manual")
        self.assertIn(self.TEXT, manual)
        self.assertNotIn(mid, manual)
        self.assertIn("published=1", self.ok("knowledge", "list", "--origin", "auto"))
        res = self.run_start("--project", "proj-a")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn(f"[memory {mid} 自動]", self.codex_args()[1])

    def test_schema6_db_is_migrated_on_read_only_commands(self):
        self.init()
        conn = sqlite3.connect(self.home / "companion.sqlite3")
        conn.execute("INSERT INTO memory_entries VALUES('old1',1,'proj-a','古い知識','published','t')")
        conn.execute("DROP TABLE knowledge_origins")
        conn.execute("UPDATE meta SET value='6' WHERE key='schema_version'")
        conn.commit()
        conn.close()
        out = self.ok("knowledge", "list")
        self.assertIn("自動", out)
        self.assertEqual(self.scalar("SELECT value FROM meta WHERE key='schema_version'"), "11")
        self.assertEqual(self.scalar("SELECT origin FROM knowledge_origins WHERE knowledge_id='old1'"), "auto")

    def test_schema6_db_start_print(self):
        self.init()
        conn = sqlite3.connect(self.home / "companion.sqlite3")
        conn.execute("INSERT INTO memory_entries VALUES('old1',1,'proj-a','古い知識','published','t')")
        conn.execute("DROP TABLE knowledge_origins")
        conn.execute("UPDATE meta SET value='6' WHERE key='schema_version'")
        conn.commit()
        conn.close()
        self.assertIn("[memory old1 自動]", self.ok("start", "codex", "--project", "proj-a", "--print"))

    def test_rollback_inherits_origin_and_evidence_allows_manual(self):
        from cos_memory import distribute
        from cos_memory.store import db
        from cos_memory.store.knowledge import rollback
        self.init()
        self.ok("knowledge", "add", self.TEXT, "--project", "proj-a", "--note", "n")
        kid = self.scalar("SELECT memory_id FROM memory_entries")
        conn = db.connect(self.home / "companion.sqlite3", create=False)
        try:
            rollback(conn, kid, 1, actor="owner", reason="r")
            self.assertEqual(conn.execute("SELECT origin FROM knowledge_origins WHERE knowledge_id=? AND version=2", (kid,)).fetchone()[0], "manual")
            files = distribute.generate(conn, "proj-a", include_evidence=True)
        finally:
            conn.close()
        ev = json.loads(files["evidence.json"])[kid]
        self.assertEqual((ev[0]["origin"], ev[0]["note"], ev[0]["knowledge_version"]), ("manual", "n", 2))


if __name__ == "__main__":
    unittest.main()
