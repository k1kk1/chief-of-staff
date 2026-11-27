"""AIDD-051：Claude Code の SessionStart フック。実 Claude は起動せず 設定のコマンドを /bin/sh で実行する。"""

import json
import os
import subprocess
import sys
import unittest
from unittest import mock

import helpers
from cos_memory import claude_hook
from test_learn import LearnBase

SETTINGS = ".claude/settings.local.json"


class HookBase(LearnBase):
    def setUp(self):
        super().setUp()
        self.proj = (self.root / "work").resolve()
        self.proj.mkdir()
        self.settings = self.proj / SETTINGS

    def learn_one(self):
        self.stage_candidate()
        self.provider_config()
        self.ok("learn")
        self.write_config({"proj-a": [str(self.proj)]}, extra='\n[review]\nprovider = "pi"\n')
        return self.scalar("SELECT memory_id FROM memory_entries WHERE status='published'")

    def read(self):
        return json.loads(self.settings.read_text())

    def install(self):
        return self.cli("hook", "install", "claude", "--project-dir", str(self.proj))

    def run_command(self, stdin, cwd=None):
        cmd = self.read()["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "COS_MEMORY_HOME", "AI_COMPANION_HOME")}
        return subprocess.run(["/bin/sh", "-c", cmd], input=stdin, env=env, cwd=cwd or self.root,
                              capture_output=True, text=True)

    def context(self, stdin=None):
        stdin = json.dumps({"cwd": str(self.proj)}) if stdin is None else stdin
        res = self.run_command(stdin)
        self.assertEqual(res.returncode, 0, res.stderr)
        return res


class InstallTest(HookBase):
    def test_install_keeps_other_settings_and_is_idempotent(self):
        self.init({"proj-a": [str(self.proj)]})
        self.settings.parent.mkdir()
        other = {"matcher": "startup", "hooks": [{"type": "command", "command": "echo other"}]}
        self.settings.write_text(json.dumps({"permissions": {"allow": ["Bash(ls)"]},
                                             "hooks": {"SessionStart": [other], "Stop": [{"hooks": []}]}}))
        os.chmod(self.settings, 0o640)
        for _ in range(2):
            self.assertEqual(self.install()[0], 0)
        data = self.read()
        self.assertEqual(data["permissions"], {"allow": ["Bash(ls)"]})
        self.assertEqual(data["hooks"]["Stop"], [{"hooks": []}])
        lst = data["hooks"]["SessionStart"]
        self.assertEqual(lst[0], other)
        self.assertEqual(len(lst), 2)
        self.assertEqual(lst[1]["matcher"], "startup|clear|compact")
        self.assertIn("cos_memory hook context claude", lst[1]["hooks"][0]["command"])
        self.assertEqual(lst[1]["hooks"][0]["timeout"], 10)
        self.assertEqual(os.stat(self.settings).st_mode & 0o777, 0o640)

    def test_command_has_pythonpath_executable_and_home(self):
        self.init({"proj-a": [str(self.proj)]})
        self.install()
        cmd = self.read()["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        self.assertIn(str(helpers.REPO / "src"), cmd)
        self.assertIn(sys.executable, cmd)
        self.assertIn(f"COS_MEMORY_HOME={self.home}", cmd)

    def test_refuses_unsafe_targets_without_changing(self):
        self.init({"proj-a": [str(self.proj)]})
        out = self.root / "outside"
        out.mkdir()
        code, _, _ = self.cli("hook", "install", "claude", "--project-dir", str(out))
        self.assertEqual(code, 2)
        self.assertFalse((out / SETTINGS).exists())
        self.settings.parent.mkdir()
        for text in ("{broken", "[1]", '{"hooks": []}', '{"hooks": {"SessionStart": {}}}',
                     '{"hooks": {"SessionStart": [1]}}'):
            self.settings.write_text(text)
            self.assertEqual(self.install()[0], 2, text)
            self.assertEqual(self.settings.read_text(), text)
        real = self.root / "real.json"
        real.write_text("{}")
        self.settings.unlink()
        self.settings.symlink_to(real)
        self.assertEqual(self.install()[0], 2)
        self.assertEqual(real.read_text(), "{}")

    def test_uninstall_removes_only_own_hook(self):
        self.init({"proj-a": [str(self.proj)]})
        self.assertIn("見つからない", self.ok("hook", "uninstall", "claude", "--project-dir", str(self.proj)))
        self.settings.parent.mkdir()
        self.settings.write_text(json.dumps({"model": "x", "hooks": {"SessionStart": [
            {"hooks": [{"type": "command", "command": "echo other"}]}]}}))
        self.install()
        self.ok("hook", "uninstall", "claude", "--project-dir", str(self.proj))
        self.assertEqual(self.read(), {"model": "x", "hooks": {"SessionStart": [
            {"hooks": [{"type": "command", "command": "echo other"}]}]}})
        self.settings.write_text("{}")
        self.install()
        self.ok("hook", "uninstall", "claude", "--project-dir", str(self.proj))
        self.assertEqual(self.read(), {})


class ContextTest(HookBase):
    def test_json_with_knowledge_and_uncertainty_then_revoke(self):
        mid = self.learn_one()
        conn = self.db()
        conn.execute("UPDATE knowledge_proposals SET uncertainties=?", (json.dumps(["要確認 A"]),))
        conn.commit()
        self.assertEqual(self.install()[0], 0)
        res = self.context()
        self.assertEqual(len(res.stdout.splitlines()), 1)
        out = json.loads(res.stdout)["hookSpecificOutput"]
        self.assertEqual(out["hookEventName"], "SessionStart")
        self.assertIn(mid, out["additionalContext"])
        self.assertIn("未確認: 要確認 A", out["additionalContext"])
        self.assertEqual(res.stderr, "")
        self.ok("knowledge", "revoke", mid, "--reason", "不要")
        self.assertEqual(self.context().stdout, "")

    def test_session_start_records_claude_transcript_and_orca_id_without_affecting_context(self):
        self.init({"proj-a": [str(self.proj)]})
        self.install()
        cmd = self.read()["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "COS_MEMORY_HOME", "AI_COMPANION_HOME")}
        env["COS_MEMORY_HOME"] = str(self.home)
        env["ORCA_AGENT_SESSION_ID"] = "orca_session_id:manager"
        payload = json.dumps({"cwd": str(self.proj), "session_id": "claude-session", "transcript_path": "/tmp/manager.jsonl"})
        result = subprocess.run(["/bin/sh", "-c", cmd], input=payload, env=env, cwd=self.root, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0)
        record = json.loads((self.home / "conversation" / "claude-sessions.json").read_text())["sessions"]["claude-session"]
        self.assertEqual((record["transcript_path"], record["orca_id"], record["pending"]),
                         ("/tmp/manager.jsonl", "orca_session_id:manager", True))

    def test_budget_newest_first_and_omitted_line(self):
        items = [("memory", f"m{i}", "あ" * 300) for i in range(60)]
        text = claude_hook.compose_context("p", items, {}, {})
        self.assertLessEqual(len(text), 9000)
        self.assertIn("件を省略", text.splitlines()[-1])
        shown = text.count("[memory ")
        self.assertIn(f"{60 - shown} 件を省略", text)
        self.assertTrue(text.index("m0 ") < text.index("m1 "))

    def test_newest_published_comes_first(self):
        mid = self.learn_one()
        conn = self.db()
        conn.execute("INSERT INTO memory_entries (memory_id, version, scope, statement, status, created_at) "
                     "VALUES ('mem-new', 1, 'proj-a', '新しい知識', 'published', '2999-01-01T00:00:00Z')")
        conn.commit()
        items = claude_hook.ss.published_items(conn, "proj-a")
        self.assertEqual([i[1] for i in claude_hook._newest_first(conn, items)][0], "mem-new")

    def test_silent_exit_zero_cases(self):
        mid = self.learn_one()
        self.install()
        for stdin in ("", "{broken", "[]", json.dumps({"cwd": str(self.root / "elsewhere")}), json.dumps({"cwd": 5})):
            res = self.context(stdin)
            self.assertEqual((res.stdout, res.stderr), ("", ""), stdin)
        # cwd なしは実行時の cwd（許可 project の外）で何も出ない / project 内なら出る
        self.assertEqual(self.run_command("{}").stdout, "")
        self.assertIn(mid, self.run_command("{}", cwd=self.proj).stdout)

    def spawn(self, cwd):
        """閉じない stdin のパイプを持つ子プロセスでフックのコマンドを実行する。"""
        cmd = self.read()["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "COS_MEMORY_HOME", "AI_COMPANION_HOME")}
        return subprocess.Popen(["/bin/sh", "-c", cmd], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, env=env, cwd=cwd, text=True)

    def test_unclosed_stdin_does_not_hang(self):
        mid = self.learn_one()
        self.install()
        for payload, cwd in ((None, self.proj), (json.dumps({"cwd": str(self.proj)}), self.root)):
            proc = self.spawn(cwd)
            try:
                if payload:
                    proc.stdin.write(payload)      # 書いたあとも閉じない
                    proc.stdin.flush()
                code = proc.wait(timeout=5)
                out = proc.stdout.read()
            finally:
                proc.kill()
                proc.wait()
                for f in (proc.stdin, proc.stdout, proc.stderr):
                    f.close()
            self.assertEqual(code, 0)
            self.assertIn(mid, out)

    def test_no_db_no_knowledge_old_schema_and_exceptions(self):
        self.init({"proj-a": [str(self.proj)]})
        self.install()
        self.assertEqual(self.context().stdout, "")            # 知識 0 件
        (self.home / "companion.sqlite3").rename(self.home / "x.bak")
        self.assertEqual(self.context().stdout, "")            # DB なし
        (self.home / "x.bak").rename(self.home / "companion.sqlite3")
        conn = self.db()
        conn.execute("UPDATE meta SET value='1' WHERE key='schema_version'")
        conn.commit()
        self.assertEqual(self.context().stdout, "")            # 移行せず何も出さない
        self.assertEqual(self.scalar("SELECT value FROM meta WHERE key='schema_version'"), "1")
        with mock.patch.object(claude_hook, "build_context", side_effect=RuntimeError("x")):
            self.assertEqual(claude_hook.run_context(), 0)

    def test_does_not_write_db_or_log(self):
        self.learn_one()
        self.install()
        before = sorted(p.name for p in self.home.rglob("*") if p.is_file() and p.suffix not in ("-wal", "-shm"))
        db_bytes = (self.home / "companion.sqlite3").read_bytes()
        self.assertNotEqual(self.context().stdout, "")
        after = sorted(p.name for p in self.home.rglob("*") if p.is_file() and p.suffix not in ("-wal", "-shm"))
        self.assertEqual(before, after)
        self.assertEqual(db_bytes, (self.home / "companion.sqlite3").read_bytes())


if __name__ == "__main__":
    unittest.main()
