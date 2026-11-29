"""AIDD-052：schedule（install / uninstall / run / status）。偽の launchctl・pi と一時 HOME だけを使い 実物には触れない。"""

import json
import os
import plistlib
import sqlite3
import stat
import subprocess
import sys
import unittest
from unittest import mock

import helpers
from test_learn import LearnBase
from cos_memory import schedule

FAKE_SCHEDULE_PI = r'''#!/usr/bin/env python3
import hashlib, json, os, re, subprocess, sys
prompt = sys.stdin.read()
if "interval:" not in prompt:
    result = subprocess.run([os.environ["FAKE_PI_LEGACY"]], input=prompt, text=True, capture_output=True)
    sys.stdout.write(result.stdout)
    sys.stderr.write(result.stderr)
    raise SystemExit(result.returncode)
with open(os.environ["FAKE_PI_LOG"], "a") as log:
    log.write(json.dumps(sys.argv[1:]) + "\n")
with open(os.environ["FAKE_PI_LOG"] + ".prompt", "a") as log:
    log.write(prompt + "\n=====\n")
project = re.search(r"project_id: (\S+)", prompt).group(1)
log_id = re.search(r"log_id: (\S+)", prompt).group(1)
start, end = map(int, re.search(r"interval: \[(\d+),(\d+)\]", prompt).groups())
evidence = "chat-interval:" + hashlib.sha256(f"{log_id}|{start}|{end}".encode()).hexdigest()[:16]
proposal = {"type":"memory", "target_id":None, "scope":project, "summary":"synthetic chat learning",
            "candidate_text":f"Learned synthetic conversation {evidence[-4:]}", "evidence_refs":[evidence], "uncertainties":[]}
message = {"role":"assistant", "content":[{"type":"text", "text":json.dumps({"action":"propose_memory", "proposals":[proposal], "needs_evidence":[]})}],
           "stopReason":"stop", "usage":{"input":120,"output":30,"totalTokens":150}}
for event in ({"type":"session"}, {"type":"message_end", "message":{"role":"user", "content":"x"}},
              {"type":"message_end", "message":message}, {"type":"agent_settled", "aborted":False}):
    print(json.dumps(event))
'''

FAKE_LAUNCHCTL = r'''#!/usr/bin/env python3
import json, os, sys
open(os.environ["FAKE_LC_LOG"], "a").write(json.dumps(sys.argv[1:]) + "\n")
mode = os.environ.get("FAKE_LC_MODE", "ok")
reg = os.environ["FAKE_LC_LOG"] + ".registered"
cnt = os.environ["FAKE_LC_LOG"] + ".count"
if sys.argv[1] == "bootstrap":
    n = int(open(cnt).read()) + 1 if os.path.exists(cnt) else 1
    open(cnt, "w").write(str(n))
    if mode == "bootstrap_fail" or n <= int(os.environ.get("FAKE_LC_FAIL_COUNT", "0")):
        sys.stderr.write("boom"); sys.exit(5)
if sys.argv[1] == "bootout":
    if os.path.exists(reg):
        os.remove(reg); sys.exit(0)
    sys.exit(3)          # 未登録
if sys.argv[1] == "print":
    sys.exit(0 if os.path.exists(os.environ["FAKE_LC_LOG"] + ".registered") else 113)
if sys.argv[1] == "bootstrap":
    open(os.environ["FAKE_LC_LOG"] + ".registered", "w").write("1")
'''


class ScheduleBase(LearnBase):
    def setUp(self):
        super().setUp()
        legacy_pi = self.bin / "pi-legacy"
        (self.bin / "pi").rename(legacy_pi)
        fake_pi = self.bin / "pi"
        fake_pi.write_text(FAKE_SCHEDULE_PI)
        fake_pi.chmod(fake_pi.stat().st_mode | stat.S_IXUSR)
        lc = self.bin / "launchctl"
        lc.write_text(FAKE_LAUNCHCTL)
        lc.chmod(lc.stat().st_mode | stat.S_IXUSR)
        self.fake_home = self.root / "fakehome"
        self.fake_home.mkdir()
        self.lc_log = self.root / "lc.log"
        patcher = mock.patch.dict(os.environ, {"HOME": str(self.fake_home), "COS_HOME": str(self.root / "cos"),
                                               "COS_MEMORY_HOME": str(self.home),
                                               "CODEX_HOME": str(self.codex_root),
                                               "AI_COMPANION_HOME": str(self.root / "legacy-home"),
                                               "FAKE_PI_LEGACY": str(legacy_pi),
                                               "FAKE_LC_LOG": str(self.lc_log), "FAKE_LC_MODE": "ok",
                                               "FAKE_PI_UNIQUE": "1"})
        patcher.start()
        self.addCleanup(patcher.stop)
        delay = mock.patch.object(schedule, "RETRY_DELAY", 0)
        delay.start()
        self.addCleanup(delay.stop)
        self.plist = self.fake_home / "Library" / "LaunchAgents" / f"{schedule.LABEL}.plist"

    def lc_calls(self):
        return [json.loads(l) for l in self.lc_log.read_text().splitlines()] if self.lc_log.exists() else []

    def ready(self, n=1):
        self.stage_candidate(n)
        self.provider_config()


@unittest.skipUnless(sys.platform == "darwin", "launchd は macOS だけ")
class InstallTest(ScheduleBase):
    def test_install_writes_plist_registers_and_is_idempotent(self):
        self.ready()
        out = self.ok("schedule", "install", "--hour", "6", "--minute", "30", "--limit", "4")
        self.assertIn("06:30", out)
        data = plistlib.loads(self.plist.read_bytes())
        self.assertEqual(data["Label"], schedule.LABEL)
        self.assertEqual(data["ProgramArguments"][1:], ["-m", "cos_memory", "schedule", "run", "--limit", "4"])
        self.assertEqual(data["StartCalendarInterval"], {"Hour": 6, "Minute": 30})
        self.assertNotIn("RunAtLoad", data)
        env = data["EnvironmentVariables"]
        self.assertEqual(set(env), {"PYTHONPATH", "PATH", "HOME", "COS_MEMORY_HOME"})
        self.assertNotIn("OPENAI_API_KEY", env)
        self.assertEqual(stat.S_IMODE(self.plist.stat().st_mode), 0o644)
        self.ok("schedule", "install")
        self.assertEqual(len(list(self.plist.parent.iterdir())), 1)
        boots = [c for c in self.lc_calls() if c[0] == "bootstrap"]
        self.assertEqual(len(boots), 2)
        self.assertEqual(plistlib.loads(self.plist.read_bytes())["StartCalendarInterval"], {"Hour": 7, "Minute": 0})

    def test_install_rejects_bad_numbers_missing_provider_and_foreign_plist(self):
        self.ready()
        for args in (("--hour", "24"), ("--minute", "60"), ("--limit", "0"), ("--limit", "51")):
            self.assertEqual(self.cli("schedule", "install", *args)[0], 2)
        self.provider_config("none")
        self.assertEqual(self.cli("schedule", "install")[0], 2)
        self.provider_config()
        with mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):
            self.assertEqual(self.cli("schedule", "install")[0], 2)        # pi が PATH に無い
        self.plist.parent.mkdir(parents=True)
        self.plist.write_bytes(plistlib.dumps({"Label": "other.agent"}))
        self.assertEqual(self.cli("schedule", "install")[0], 2)
        self.assertEqual(plistlib.loads(self.plist.read_bytes())["Label"], "other.agent")
        self.plist.unlink()
        self.plist.symlink_to(self.root / "target")
        self.assertEqual(self.cli("schedule", "install")[0], 2)
        self.assertTrue(self.plist.is_symlink())

    def test_other_home_does_not_replace_or_report_the_default_home_plist(self):
        self.ready()
        self.plist.parent.mkdir(parents=True)
        default_job = plistlib.dumps({"Label": schedule.LABEL, "EnvironmentVariables": {"HOME": str(self.fake_home)},
                                      "StartCalendarInterval": {"Hour": 7, "Minute": 0}})
        self.plist.write_bytes(default_job)
        code, _, err = self.cli("schedule", "install")
        self.assertEqual(code, 2)
        self.assertIn("別の home", err)
        self.assertEqual(self.plist.read_bytes(), default_job)
        self.assertEqual([c for c in self.lc_calls() if c[0] in ("bootstrap", "bootout")], [])
        out = self.ok("schedule", "status")
        self.assertIn("plist=なし（", out)
        self.assertIn("launchd=-（別の home の登録）", out)
        self.assertNotIn("plist=あり", out)

    def test_bootstrap_failure_restores_previous_state(self):
        self.ready()
        with mock.patch.dict(os.environ, {"FAKE_LC_MODE": "bootstrap_fail"}):
            self.assertEqual(self.cli("schedule", "install")[0], 2)
        self.assertFalse(self.plist.exists())
        self.ok("schedule", "install", "--hour", "5")
        before = self.plist.read_bytes()
        with mock.patch.dict(os.environ, {"FAKE_LC_MODE": "bootstrap_fail"}):
            self.assertEqual(self.cli("schedule", "install", "--hour", "9")[0], 2)
        self.assertEqual(self.plist.read_bytes(), before)

    def reset_count(self):
        (self.root / "lc.log.count").unlink(missing_ok=True)

    def test_reinstall_failure_restores_old_job_in_launchd(self):
        self.ready()
        self.ok("schedule", "install", "--hour", "5")
        self.reset_count()
        env = {"FAKE_LC_FAIL_COUNT": "3"}                      # 新しい登録の3回は失敗 復元の4回目は成功
        with mock.patch.dict(os.environ, env):
            code, _, err = self.cli("schedule", "install", "--hour", "9")
        self.assertEqual(code, 2)
        self.assertIn("launchd へ戻した", err)
        self.assertTrue((self.root / "lc.log.registered").exists())
        self.assertEqual(plistlib.loads(self.plist.read_bytes())["StartCalendarInterval"]["Hour"], 5)

    def test_reinstall_failure_reports_when_restore_also_fails(self):
        self.ready()
        self.ok("schedule", "install", "--hour", "5")
        with mock.patch.dict(os.environ, {"FAKE_LC_MODE": "bootstrap_fail"}):
            code, _, err = self.cli("schedule", "install", "--hour", "9")
        self.assertEqual(code, 2)
        self.assertIn("launchd へは戻せなかった", err)
        self.assertEqual(plistlib.loads(self.plist.read_bytes())["StartCalendarInterval"]["Hour"], 5)
        self.assertFalse((self.root / "lc.log.registered").exists())

    def test_bootstrap_retries_until_second_attempt_succeeds(self):
        self.ready()
        with mock.patch.dict(os.environ, {"FAKE_LC_FAIL_COUNT": "1"}):
            self.ok("schedule", "install")
        self.assertEqual(len([c for c in self.lc_calls() if c[0] == "bootstrap"]), 2)
        self.assertTrue(self.plist.exists())

    def test_uninstall_removes_only_own_plist(self):
        self.ready()
        self.ok("schedule", "install")
        other = self.plist.parent / "other.plist"
        other.write_bytes(plistlib.dumps({"Label": "other"}))
        self.assertIn("削除した", self.ok("schedule", "uninstall"))
        self.assertFalse(self.plist.exists())
        self.assertTrue(other.exists())
        self.assertIn("登録されていない", self.ok("schedule", "uninstall"))
        self.assertTrue(other.exists())


class RunTest(ScheduleBase):
    def make_backups(self, names):
        self.home.joinpath("backups").mkdir(exist_ok=True)
        for n in names:
            (self.home / "backups" / n).write_bytes(b"x")

    def test_schedule_run_uses_default_ct_sync_limit(self):
        self.ready()
        from cos_memory import cli
        calls = []
        with mock.patch.object(cli, "cmd_learn", return_value=0), mock.patch.object(
                cli, "cmd_ct_sync", side_effect=lambda args: calls.append(args.limit) or 0):
            self.ok("schedule", "run", "--limit", "1")
        self.assertEqual(calls, [5])
        self.assertFalse(self.plist.exists())

    def test_schedule_run_uses_configured_ct_sync_limit(self):
        self.ready()
        from cos_memory import cli
        config_path = self.home / "config.toml"
        config_path.write_text(config_path.read_text() + '\n[conversation]\nschedule_sync_limit = 30\n')
        calls = []
        with mock.patch.object(cli, "cmd_learn", return_value=0), mock.patch.object(
                cli, "cmd_ct_sync", side_effect=lambda args: calls.append(args.limit) or 0):
            self.ok("schedule", "run", "--limit", "1")
        self.assertEqual(calls, [30])
        self.assertFalse(self.plist.exists())

    def test_schedule_run_summarizes_view_without_printing_conversation_body(self):
        self.ready()
        from cos_memory import cli
        body = "PRIVATE CONVERSATION BODY"
        conn = self.db()
        conn.execute("INSERT INTO ct_conversations(conv_id, created_at) VALUES('main', CURRENT_TIMESTAMP)")
        conn.execute("INSERT INTO ct_sources(source_key, kind, created_at) VALUES('test', 'hermes', CURRENT_TIMESTAMP)")
        conn.execute("INSERT INTO ct_items(conv_id, seq, source_key, session_id, message_uid, part, role, occurred_at, appended_at, content_hash, byte_len) VALUES('main', 0, 'test', 's', 'm', '0', 'user', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, 'hash', ?)", (len(body.encode()),))
        conn.execute("INSERT INTO ct_nodes(conv_id, level, idx, kind, line, line_bytes, created_at) VALUES('main', 0, 0, 'verbatim', ?, ?, CURRENT_TIMESTAMP)", (body, len(body.encode())))
        conn.commit()
        conn.close()
        with (mock.patch.object(cli, "cmd_learn", return_value=0),
              mock.patch.object(cli, "cmd_ct_ingest", return_value=0),
              mock.patch.object(cli, "cmd_ct_build", return_value=0),
              mock.patch.object(cli, "cmd_ct_index", return_value=0)):
            output = self.ok("schedule", "run", "--limit", "1")
        self.assertIn("ct view: entries=1", output)
        self.assertNotIn(body, output)

    def test_run_backs_up_prunes_to_seven_and_leaves_others(self):
        self.ready()
        old = [f"auto-2026010{i}T000000Z.sqlite3" for i in range(1, 9)]
        keep = ["companion-20260101T000000Z.sqlite3", "auto-2026-bad.sqlite3", "auto-20260101T000000Z.sqlite3.bak"]
        self.make_backups(old + keep)
        (self.home / "backups" / "auto-20260109T000000Z.sqlite3").mkdir()           # ディレクトリは触れない
        (self.home / "backups" / "auto-20260110T000000Z.sqlite3").symlink_to(self.root)
        out = self.ok("schedule", "run", "--limit", "1")
        self.assertIn("learn: published=1", out)
        self.assertGreater(self.scalar("SELECT COUNT(*) FROM logs WHERE project='proj-a'"), 0)
        autos = sorted(p.name for p in (self.home / "backups").iterdir() if schedule.AUTO_BACKUP_RE.match(p.name))
        self.assertEqual(len([n for n in autos if (self.home / "backups" / n).is_file() and not (self.home / "backups" / n).is_symlink()]), 7)
        self.assertNotIn(old[0], autos)
        for n in keep:
            self.assertTrue((self.home / "backups" / n).exists())
        self.assertTrue((self.home / "backups" / "auto-20260109T000000Z.sqlite3").is_dir())
        self.assertTrue((self.home / "backups" / "auto-20260110T000000Z.sqlite3").is_symlink())

    def test_backup_is_taken_before_migration(self):     # AIDD-056
        self.ready()
        for command, pattern in ((("backup",), "companion-*.sqlite3"), (("schedule", "run", "--limit", "1"), "auto-*.sqlite3")):
            with self.subTest(command=command):
                conn = self.db()
                conn.execute("UPDATE meta SET value='7' WHERE key='schema_version'")
                conn.commit()
                self.ok(*command)
                (dest,) = (self.home / "backups").glob(pattern)
                copy = sqlite3.connect(dest)
                self.addCleanup(copy.close)
                self.assertEqual(copy.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0], "7")
        self.ok("learn")
        self.assertEqual(self.scalar("SELECT value FROM meta WHERE key='schema_version'"), "14")

    def test_backup_failure_skips_learn_and_lock_returns_3(self):
        self.ready()
        with mock.patch("cos_memory.cli._write_backup", side_effect=OSError("disk")):
            code, _, err = self.cli("schedule", "run")
        self.assertEqual(code, 1)
        self.assertFalse(self.pi_log.exists())
        state = json.loads((self.home / "logs" / "schedule-run.json").read_text())
        self.assertEqual(state["exit_code"], 1)
        from cos_memory.store.db import WriterLock
        with WriterLock(self.home / "lock"):
            self.assertEqual(self.cli("schedule", "run")[0], 3)
        state = json.loads((self.home / "logs" / "schedule-run.json").read_text())
        self.assertEqual(state["exit_code"], 3)

    def test_config_error_is_recorded_without_changing_exit_code(self):
        self.ready()
        self.provider_config("bogus")
        code, _, _ = self.cli("schedule", "run")
        self.assertEqual(code, 2)
        state = json.loads((self.home / "logs" / "schedule-run.json").read_text())
        self.assertEqual(state["exit_code"], 2)

    def test_rotate_log_truncates_head_only_when_over_one_mb(self):
        log = self.root / "s.log"
        log.write_bytes(b"a\n" * 10)
        self.assertFalse(schedule.rotate_log(log))
        log.write_bytes(b"line\n" * 300_000)
        self.assertTrue(schedule.rotate_log(log))
        self.assertLessEqual(log.stat().st_size, schedule.LOG_KEEP_BYTES)
        self.assertTrue(log.read_bytes().startswith(b"line\n"))


class StatusTest(ScheduleBase):
    def assert_last_learn_fields(self, output):
        lines = [line for line in output.splitlines() if line.startswith("前回の learn: ")]
        self.assertEqual(len(lines), 1)
        self.assertRegex(lines[0], r"^前回の learn: at=\d{4}-\d\d-\d\d \d\d:\d\d:\d\d UTC(?: |$)")
        fields = dict(part.split("=", 1) for part in lines[0].split() if "=" in part)
        for key, value in {"exit_code": "0", "published": "1", "no_learn": "0", "failed": "0",
                           "duplicate": "0", "processed": "1", "tokens": "150"}.items():
            self.assertEqual(fields.get(key), value, key)

    def test_last_learn_fields_allow_extra_and_reordered_fields(self):
        prefix = "前回の learn: at=2026-01-01 09:00:00 UTC "
        fields = "tokens=150 processed=1 duplicate=0 failed=0 no_learn=0 published=1 exit_code=0"
        self.assert_last_learn_fields(prefix + "extra=42 " + fields)
        for changed in (fields.replace("processed=1 ", ""), fields.replace("processed=1", "processed=10")):
            with self.assertRaises(AssertionError):
                self.assert_last_learn_fields(prefix + changed)

    def test_plist_home_tracks_unset_legacy_fallback_and_migration(self):
        legacy = self.root / ".cos-memory"
        legacy.mkdir()
        (legacy / "companion.sqlite3").touch()
        launch_home = self.root / "launch-home"
        launch_legacy = launch_home / ".cos-memory"
        launch_legacy.mkdir(parents=True)
        (launch_legacy / "companion.sqlite3").touch()
        with mock.patch.dict(os.environ, {"HOME": str(self.root)}, clear=False):
            self.assertEqual(schedule.plist_home({"EnvironmentVariables": {}}), legacy)
            self.assertEqual(schedule.plist_home({"EnvironmentVariables": {"HOME": str(launch_home)}}), launch_legacy)
            launch_default = launch_home / ".cos"
            launch_default.mkdir()
            (launch_default / "cos.sqlite3").touch()
            self.assertEqual(schedule.plist_home({"EnvironmentVariables": {"HOME": str(launch_home)}}), launch_default)
            explicit = launch_home / "explicit-home"
            self.assertEqual(schedule.plist_home({"EnvironmentVariables": {"HOME": str(launch_home), "COS_MEMORY_HOME": "~/explicit-home"}}), explicit)
            old_explicit = launch_home / "old-explicit"
            self.assertEqual(schedule.plist_home({"EnvironmentVariables": {"HOME": str(launch_home), "AI_COMPANION_HOME": "~/old-explicit"}}), old_explicit)

    def test_status_and_install_preserve_plist_for_another_home(self):
        self.ready()
        other_home = self.root / "other-home"
        self.plist.parent.mkdir(parents=True)
        original = plistlib.dumps({"Label": schedule.LABEL, "EnvironmentVariables": {"HOME": str(other_home), "COS_MEMORY_HOME": "~/.cos"}})
        self.plist.write_bytes(original)
        out = self.ok("schedule", "status")
        self.assertIn(f"別の home {other_home / '.cos'} の登録", out)
        with mock.patch.object(schedule, "_require_macos"), mock.patch.object(schedule, "_launchctl") as launchctl:
            code, _, err = self.cli("schedule", "install")
        self.assertEqual(code, 2)
        self.assertIn("別の home", err)
        self.assertEqual(self.plist.read_bytes(), original)
        launchctl.assert_not_called()

    def test_last_learn_prefers_newest_legacy_or_v2_run_log_by_timestamp(self):
        logs = self.home / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        db = self.home / "cos.sqlite3"
        conn = sqlite3.connect(db)
        conn.execute("CREATE TABLE audit_metrics (metric_id INTEGER PRIMARY KEY, job_kind TEXT, job_ref TEXT, input_tokens INTEGER, output_tokens INTEGER, elapsed_ms INTEGER, recorded_at TEXT)")
        conn.execute("INSERT INTO audit_metrics(job_kind,job_ref,input_tokens,output_tokens,elapsed_ms,recorded_at) VALUES('learn_run','old',2,3,4,'2026-01-01T08:00:00+00:00')")
        conn.commit()
        conn.close()
        (logs / "2026-01-01.log").write_text(
            "2026-01-01T09:00:00+00:00 command=learn exit=0 published=0 no_learn=0 failed=0 provider=v2\n"
            "2026-01-01T07:00:00+00:00 command=learn exit=1 published=1 provider=legacy\n", encoding="utf-8")
        result = schedule.last_learn(db, "UTC")
        self.assertIn("09:00:00 UTC", result)
        self.assertIn("exit_code=0 published=0", result)
        self.assertNotIn("old", result)

    def test_status_shows_plist_launchd_and_last_learn_read_only(self):
        self.ready()
        out = self.ok("schedule", "status")
        self.assertIn("plist=なし", out)
        self.assertIn("launchd=登録なし", out)
        self.assertIn("前回の learn: 記録なし", out)
        self.ok("learn", "--limit", "1")
        if sys.platform == "darwin":
            self.ok("schedule", "install", "--hour", "8", "--minute", "5")
            out = self.ok("schedule", "status")
            self.assertIn("plist=あり time=08:05 limit=10", out)
            self.assertIn("launchd=登録あり", out)
        # 同秒では DB のミリ秒精度が秒精度のログより新しいため、ログ側を確実に選ぶ。
        conn = self.db()
        conn.execute("UPDATE audit_metrics SET recorded_at='2000-01-01T00:00:00+00:00' WHERE job_kind='learn_run'")
        conn.commit()
        conn.close()
        self.assert_last_learn_fields(self.ok("schedule", "status"))
        self.assertIn("自動 schedule run: 記録なし", self.ok("schedule", "status"))
        self.ok("schedule", "run", "--limit", "1")
        self.assertRegex(self.ok("schedule", "status"), r"自動 schedule run: at=\d{4}-\d\d-\d\d \d\d:\d\d:\d\d UTC exit_code=0")


@unittest.skipUnless(sys.platform == "darwin", "launchd は macOS だけ")
class EndToEndTest(ScheduleBase):
    def test_install_run_from_plist_status_uninstall(self):
        self.ready()
        self.ok("schedule", "install", "--limit", "1")
        data = plistlib.loads(self.plist.read_bytes())
        env = dict(data["EnvironmentVariables"])
        env.update({k: os.environ[k] for k in ("FAKE_PI_LOG", "FAKE_PI_MODE", "FAKE_PI_UNIQUE")})
        proc = subprocess.run(data["ProgramArguments"], env=env, stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=120, cwd=str(self.root))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("published=1", proc.stdout)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM memory_entries WHERE status='published'"), 1)
        self.assertEqual(len(list((self.home / "backups").glob("auto-*.sqlite3"))), 1)
        status = self.ok("schedule", "status")
        self.assertIn("自動 schedule run:", status)
        self.assertIn("exit_code=0", status)
        self.ok("schedule", "uninstall")
        self.assertFalse(self.plist.exists())


if __name__ == "__main__":
    unittest.main()
