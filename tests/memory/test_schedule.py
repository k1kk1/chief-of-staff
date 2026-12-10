"""Tests for `cos schedule` (install / uninstall / status / run) with fake launchctl & pi."""
from __future__ import annotations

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
from cos_memory import cli, schedule

FAKE_PI = r'''#!/usr/bin/env python3
import hashlib, json, os, re, sys
prompt = sys.stdin.read()
with open(os.environ["FAKE_PI_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps(sys.argv[1:]) + "\n")
project = re.search(r"project_id: (\S+)", prompt).group(1)
cand = re.search(r"candidate_id: (\S+)", prompt)
if cand:
    evidence = cand.group(1)
else:
    log_id = re.search(r"log_id: (\S+)", prompt).group(1)
    start, end = map(int, re.search(r"interval: \[(\d+),(\d+)\]", prompt).groups())
    evidence = "chat-interval:" + hashlib.sha256(f"{log_id}|{start}|{end}".encode()).hexdigest()[:16]
proposal = {"type": "memory", "target_id": None, "scope": project, "summary": "synthetic chat learning",
            "candidate_text": f"Learned synthetic conversation {evidence[-4:]}", "evidence_refs": [evidence], "uncertainties": []}
message = {"role": "assistant", "content": [{"type": "text", "text": json.dumps({"action": "propose_memory", "proposals": [proposal], "needs_evidence": []})}],
           "stopReason": "stop", "usage": {"input": 120, "output": 30, "totalTokens": 150}}
for event in ({"type": "session"}, {"type": "message_end", "message": {"role": "user", "content": "x"}},
              {"type": "message_end", "message": message}, {"type": "agent_settled", "aborted": False}):
    print(json.dumps(event))
'''

FAKE_LAUNCHCTL = r'''#!/usr/bin/env python3
import json, os, sys
with open(os.environ["FAKE_LC_LOG"], "a", encoding="utf-8") as fh:
    fh.write(json.dumps(sys.argv[1:]) + "\n")
mode = os.environ.get("FAKE_LC_MODE", "ok")
reg = os.environ["FAKE_LC_LOG"] + ".registered"
cnt = os.environ["FAKE_LC_LOG"] + ".count"
if sys.argv[1] == "bootstrap":
    n = int(open(cnt).read()) + 1 if os.path.exists(cnt) else 1
    open(cnt, "w").write(str(n))
    if mode == "bootstrap_fail" or n <= int(os.environ.get("FAKE_LC_FAIL_COUNT", "0")):
        sys.stderr.write("boom")
        sys.exit(5)
    open(reg, "w").write("1")
elif sys.argv[1] == "bootout":
    if os.path.exists(reg):
        os.remove(reg)
        sys.exit(0)
    sys.exit(3)
elif sys.argv[1] == "print":
    if not os.path.exists(reg):
        sys.exit(113)
    if os.environ.get("FAKE_LC_PRINT_PATH"):
        print("gui/501/dev.chief-of-staff.learn = {\n\tpath = " + os.environ["FAKE_LC_PRINT_PATH"] + "\n\tstdout path = /dev/null\n}")
'''


class ScheduleBase(helpers.MemoryCase):
    def setUp(self):
        super().setUp()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.pi_log = self.root / "pi.log"
        fake_pi = self.bin / "pi"
        fake_pi.write_text(FAKE_PI, encoding="utf-8")
        fake_pi.chmod(0o755)
        lc = self.bin / "launchctl"
        lc.write_text(FAKE_LAUNCHCTL, encoding="utf-8")
        lc.chmod(0o755)
        self.lc_log = self.root / "lc.log"
        # PATH を絞るテストでも実 /bin/launchctl へ落ちないよう、_launchctl を偽物の絶対パスへ固定する。
        fake_lc = str(lc)

        def fake_launchctl(*args: str) -> subprocess.CompletedProcess:
            return subprocess.run([fake_lc, *args], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                  timeout=schedule.LAUNCHCTL_TIMEOUT, check=False)

        lc_patch = mock.patch.object(schedule, "_launchctl", fake_launchctl)
        lc_patch.start()
        self.addCleanup(lc_patch.stop)
        patcher = mock.patch.dict(os.environ, {
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "FAKE_PI_LOG": str(self.pi_log),
            "FAKE_LC_LOG": str(self.lc_log),
            "FAKE_LC_MODE": "ok",
        })
        patcher.start()
        self.addCleanup(patcher.stop)
        delay = mock.patch.object(schedule, "RETRY_DELAY", 0)
        delay.start()
        self.addCleanup(delay.stop)
        self.plist = self.user_home / "Library" / "LaunchAgents" / f"{schedule.LABEL}.plist"

    def lc_calls(self):
        return [json.loads(line) for line in self.lc_log.read_text(encoding="utf-8").splitlines()] if self.lc_log.exists() else []

    def configure_provider(self, provider: str = "pi"):
        self.write_config()
        (self.home / "config.toml").write_text(
            f'[functions.learn]\nagent = "{provider}"\nmodel = "synthetic"\n', encoding="utf-8")

    def stage_conversation(self):
        records = [
            {"type": "user", "uuid": f"u{i}", "sessionId": "sched-s", "cwd": helpers.PROJECT_A,
             "timestamp": f"2026-01-01T00:00:{i:02d}Z",
             "message": {"content": f"sched message {i} " + ("x" * 120)}}
            for i in range(4)
        ]
        self.stage_claude(records, session="sched-s")


@unittest.skipUnless(sys.platform == "darwin", "launchd is macOS only")
class InstallTest(ScheduleBase):
    def test_install_uninstall_and_idempotency(self):
        self.configure_provider()
        out = self.ok("schedule", "install", "--hour", "6", "--minute", "30", "--limit", "4")
        self.assertIn("06:30", out)
        data = plistlib.loads(self.plist.read_bytes())
        self.assertEqual(data["Label"], schedule.LABEL)
        self.assertEqual(data["ProgramArguments"][1:], ["-m", "cos_memory", "schedule", "run", "--limit", "4"])
        self.assertEqual(data["StartCalendarInterval"], {"Hour": 6, "Minute": 30})
        self.assertEqual(set(data["EnvironmentVariables"]), {"PYTHONPATH", "PATH", "HOME", "COS_HOME"})
        self.assertEqual(data["EnvironmentVariables"]["COS_HOME"], str(self.home))
        self.assertEqual(stat.S_IMODE(self.plist.stat().st_mode), 0o644)

        self.ok("schedule", "install")
        self.assertEqual(len([c for c in self.lc_calls() if c[0] == "bootstrap"]), 2)
        self.assertEqual(plistlib.loads(self.plist.read_bytes())["StartCalendarInterval"], {"Hour": 7, "Minute": 0})

        other = self.plist.parent / "other.plist"
        other.write_bytes(plistlib.dumps({"Label": "other"}))
        self.assertIn("削除した", self.ok("schedule", "uninstall"))
        self.assertFalse(self.plist.exists())
        self.assertTrue(other.exists())

    def test_install_validation_and_restore_on_bootstrap_failure(self):
        self.configure_provider()
        for bad in (("--hour", "24"), ("--minute", "60"), ("--limit", "0"), ("--limit", "51")):
            self.assertEqual(self.cli("schedule", "install", *bad)[0], 2)
        with mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):
            self.assertEqual(self.cli("schedule", "install")[0], 2)

        self.configure_provider("apple-fm")
        with mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}), \
                mock.patch("cos_memory.schedule.os.path.exists", side_effect=lambda p: p == schedule.FM_PATH):
            self.assertEqual(self.cli("schedule", "install")[0], 0)
        self.assertIn("bootstrap", [c[0] for c in self.lc_calls()])
        self.ok("schedule", "uninstall")
        self.configure_provider("pi")

        with mock.patch.dict(os.environ, {"FAKE_LC_MODE": "bootstrap_fail"}):
            self.assertEqual(self.cli("schedule", "install")[0], 2)
        self.assertFalse(self.plist.exists())

        self.ok("schedule", "install", "--hour", "5")
        with mock.patch.dict(os.environ, {"FAKE_LC_MODE": "bootstrap_fail"}):
            code, _, err = self.cli("schedule", "install", "--hour", "9")
        self.assertEqual(code, 2)
        self.assertIn("launchd へは戻せなかった", err)
        self.assertEqual(plistlib.loads(self.plist.read_bytes())["StartCalendarInterval"]["Hour"], 5)

    def test_other_home_plist_is_preserved(self):
        self.configure_provider()
        self.plist.parent.mkdir(parents=True)
        foreign = plistlib.dumps({"Label": schedule.LABEL,
                                  "EnvironmentVariables": {"HOME": str(self.root / "other"), "COS_HOME": "~/.cos"}})
        self.plist.write_bytes(foreign)
        code, _, err = self.cli("schedule", "install")
        self.assertEqual(code, 2)
        self.assertIn("別の home", err)
        self.assertEqual(self.plist.read_bytes(), foreign)
        status_out = self.ok("schedule", "status")
        self.assertIn("別の home", status_out)

    def test_status_warns_when_launchd_path_differs_or_is_missing(self):
        self.configure_provider()
        self.ok("schedule", "install")
        self.assertIn("schedule: launchd=登録あり", self.ok("schedule", "status"))
        with mock.patch.dict(os.environ, {"FAKE_LC_PRINT_PATH": str(self.plist)}):
            self.assertIn("schedule: launchd=登録あり", self.ok("schedule", "status"))
        stale = self.root / "gone" / f"{schedule.LABEL}.plist"
        with mock.patch.dict(os.environ, {"FAKE_LC_PRINT_PATH": str(stale)}):
            out = self.ok("schedule", "status")
        self.assertIn(f"schedule: launchd=別の plist が登録中（path={stale}", out)
        self.assertNotIn("登録あり", out)
        self.plist.unlink()
        with mock.patch.dict(os.environ, {"FAKE_LC_PRINT_PATH": str(self.plist)}):
            out = self.ok("schedule", "status")
        self.assertIn(f"schedule: launchd=登録中の plist が無い（path={self.plist}", out)


class RunTest(ScheduleBase):
    def test_schedule_run_executes_backup_chat_sync_and_learn_in_order(self):
        self.configure_provider()
        self.stage_conversation()
        self.ok("chat", "sync")
        # Seed old backups so pruning to 7 is verified.
        (self.home / "backups").mkdir(exist_ok=True)
        old = [f"auto-2026010{i}T000000Z.sqlite3" for i in range(1, 9)]
        for name in old:
            (self.home / "backups" / name).write_bytes(b"x")

        order = []
        orig_backup = cli._write_backup
        with mock.patch.object(cli, "_write_backup", side_effect=lambda *a, **k: (order.append("backup"), orig_backup(*a, **k))[1]), \
                mock.patch.object(cli, "cmd_chat_sync", side_effect=lambda a: (order.append("chat_sync"), 0)[1]), \
                mock.patch.object(cli, "cmd_learn", side_effect=lambda a: (order.append("learn"), 0)[1]):
            out = self.ok("schedule", "run", "--limit", "1")
        self.assertEqual(order, ["backup", "chat_sync", "learn"])
        self.assertIn("pruned=2", out)
        autos = [p.name for p in (self.home / "backups").iterdir() if schedule.AUTO_BACKUP_RE.match(p.name)]
        self.assertEqual(len(autos), 7)

    def test_backup_failure_aborts_learn_and_lock_returns_3(self):
        self.configure_provider()
        self.ok("chat", "sync")
        with mock.patch("cos_memory.cli._write_backup", side_effect=OSError("disk")):
            code, _, _ = self.cli("schedule", "run")
        self.assertEqual(code, 1)
        self.assertFalse(self.pi_log.exists())
        self.assertEqual(json.loads((self.home / "logs" / "schedule-run.json").read_text())["exit_code"], 1)

        from cos_memory.store.db import WriterLock
        with WriterLock(self.home / "lock"):
            self.assertEqual(self.cli("schedule", "run")[0], 3)
        self.assertEqual(json.loads((self.home / "logs" / "schedule-run.json").read_text())["exit_code"], 3)

    def seed_auto_backups(self):
        backups = self.home / "backups"
        backups.mkdir(exist_ok=True)
        for day in range(1, 15):
            (backups / f"auto-202601{day:02d}T000000Z.sqlite3").write_bytes(b"x")
        return lambda: sorted(p.name for p in backups.iterdir())

    def test_symlinked_db_is_not_created_and_backups_are_kept(self):
        self.configure_provider()
        names = self.seed_auto_backups()
        before = names()
        target = self.root / "elsewhere" / "cos.sqlite3"
        target.parent.mkdir()
        (self.home / "cos.sqlite3").symlink_to(target)
        for argv in (("schedule", "run"), ("backup",)):
            with self.subTest(argv=argv):
                code, _, err = self.cli(*argv)
                self.assertEqual(code, 2, err)
                self.assertIn("シンボリックリンク", err)
                self.assertFalse(target.exists())
                self.assertEqual(names(), before)
        (self.home / "cos.sqlite3").unlink()
        self.assertEqual(self.cli("backup")[0], 2)
        self.assertFalse((self.home / "cos.sqlite3").exists())
        self.assertEqual(names(), before)

    def test_db_of_another_version_stops_before_pruning_backups(self):
        self.configure_provider()
        self.ok("chat", "sync")
        conn = sqlite3.connect(self.home / "cos.sqlite3")
        conn.execute("UPDATE meta SET value='0' WHERE key='schema_version'")
        conn.commit()
        conn.close()
        names = self.seed_auto_backups()
        before = names()
        code, _, err = self.cli("schedule", "run")
        self.assertEqual(code, 1)
        self.assertIn("DB は変えていない", err)
        self.assertEqual(names(), before)
        self.assertFalse(self.pi_log.exists())

    def test_config_error_and_plist_home(self):
        self.configure_provider("bogus")
        self.assertEqual(self.cli("schedule", "run")[0], 2)
        self.assertEqual(json.loads((self.home / "logs" / "schedule-run.json").read_text())["exit_code"], 2)

        self.assertEqual(schedule.plist_home({"EnvironmentVariables": {"HOME": "/h"}}),
                         schedule.Path("/h/.cos"))
        self.assertEqual(schedule.plist_home({"EnvironmentVariables": {"HOME": "/h", "COS_HOME": "/c"}}),
                         schedule.Path("/c"))

    @unittest.skipUnless(sys.platform == "darwin", "launchd is macOS only")
    def test_end_to_end_install_run_from_plist_status_uninstall(self):
        self.configure_provider()
        self.stage_conversation()
        self.ok("chat", "sync")
        self.ok("schedule", "install", "--limit", "1")
        data = plistlib.loads(self.plist.read_bytes())
        env = {**data["EnvironmentVariables"], "FAKE_PI_LOG": str(self.pi_log)}
        proc = subprocess.run(data["ProgramArguments"], env=env, stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=60, cwd=str(self.root))
        self.assertEqual(proc.returncode, 0, f"stdout={proc.stdout!r}\nstderr={proc.stderr!r}")
        self.assertIn("published=1", proc.stdout)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM memory_entries WHERE status='published'"), 1)
        status = self.ok("schedule", "status")
        self.assertIn("前回の learn:", status)
        self.assertIn("自動 schedule run:", status)
        self.assertIn("exit_code=0", status)
        self.ok("schedule", "uninstall")
        self.assertFalse(self.plist.exists())


if __name__ == "__main__":
    unittest.main()
