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
from ai_companion import session_start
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
        return subprocess.run([sys.executable, "-m", "ai_companion", "start", "codex", *args],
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
        self.assertIn("knowledge revoke", args[1])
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
        res = subprocess.run([sys.executable, "-m", "ai_companion", "start", "codex"],
                             env=dict(os.environ, PYTHONPATH=src), cwd=cwd, capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("developer_instructions=", self.codex_args()[1])

    def test_toml_string_is_valid_basic_string(self):
        import tomllib
        text = "a\"b\\c\nd\te\x01\x7f日本語"
        self.assertEqual(tomllib.loads("v = " + session_start.toml_string(text))["v"], text)


class RevokeAndBackupTest(StartBase):
    def test_revoke_removes_from_start_and_unknown_id_errors(self):
        mid = self.learn_one()
        code, _, err = self.cli("knowledge", "revoke", "nope", "--reason", "x")
        self.assertEqual(code, 2)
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


if __name__ == "__main__":
    unittest.main()
