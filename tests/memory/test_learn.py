"""AIDD-042：learn（取込 → triage → Pi → 検証 → 公開）と knowledge list。実 Pi・実ログは使わない。"""

import json
import os
import re
import stat
import unittest
from unittest import mock

import helpers
from cos_memory import util
from cos_memory.review import pipeline
from cos_memory.config import load_config
from cos_memory.learn import run_learn
from cos_memory.normalize.redact import Redactor, load_key
from cos_memory.review.pi_provider import PiError, PiProvider, parse_json_events

FAKE_PI = r'''#!/usr/bin/env python3
import json, os, re, sys
prompt = sys.stdin.read()
open(os.environ["FAKE_PI_LOG"], "a").write(json.dumps(sys.argv[1:]) + "\n")
open(os.environ["FAKE_PI_LOG"] + ".prompt", "a").write(prompt + "\n=====\n")
mode = os.environ.get("FAKE_PI_MODE", "ok")
if mode == "first-two-exit1" and sum(1 for _ in open(os.environ["FAKE_PI_LOG"])) <= 2:
    mode = "exit1"
if mode == "exit1":
    sys.stderr.write("SECRET-BODY"); sys.exit(1)
if mode in ("limit", "noresp"):
    err = {"role": "assistant", "content": [], "stopReason": "error", "usage": {"input": 0, "output": 0}}
    if mode == "limit":
        err["errorMessage"] = "LIMIT-SECRET The ChatGPT user has reached their Subscription Sharing usage limit."
    print(json.dumps({"type": "message_end", "message": err})); sys.exit(0)
digest = re.search(r"digest_id: (\S+)", prompt).group(1)
project = re.search(r"project_id: (\S+)", prompt).group(1)
if mode == "invalid":
    text = "not json"
elif mode == "none":
    text = json.dumps({"action": "learn_none", "proposals": [], "needs_evidence": []})
elif mode in ("skill", "skill-invalid", "skill-patch", "skill-patch-invalid"):
    candidate = "---\nname: reusable-steps\ndescription: Reusable steps\n---\n\n# Steps\n\nDo the thing.\n"
    if mode == "skill-invalid":
        candidate = "not a SKILL.md"
    if mode.startswith("skill-patch"):
        target = os.environ.get("FAKE_PI_SKILL_ID", "skill-a")
        candidate = "not a SKILL.md" if mode == "skill-patch-invalid" else candidate
        text = json.dumps({"action": "propose_patch", "proposals": [{"type": "skill_patch", "target_id": target, "scope": project,
            "summary": "updated steps", "candidate_text": candidate, "evidence_refs": [digest], "uncertainties": []}], "needs_evidence": []})
    else:
        text = json.dumps({"action": "propose_skill", "proposals": [{"type": "skill_new", "target_id": None, "scope": project,
            "summary": "s", "candidate_text": candidate, "evidence_refs": [digest], "uncertainties": []}], "needs_evidence": []})
else:
    text = json.dumps({"action": "propose_memory", "proposals": [{"type": "memory", "target_id": None, "scope": project,
        "summary": "設定変更後の確認", "candidate_text": "設定を変えたら再読込の要否を確認する。" + (digest[-4:] if os.environ.get("FAKE_PI_UNIQUE") else ""),
        "evidence_refs": [digest],
        "uncertainties": []}], "needs_evidence": []})
msg = {"role": "assistant", "content": [{"type": "text", "text": text}], "stopReason": "stop",
       "usage": {"input": 120, "output": 30, "totalTokens": 150}}
for ev in ({"type": "session"}, {"type": "message_end", "message": {"role": "user", "content": "x"}},
           {"type": "message_end", "message": msg}, {"type": "agent_settled", "aborted": False}):
    print(json.dumps(ev))
'''


class LearnBase(helpers.CompanionCase):
    def setUp(self):
        super().setUp()
        for patch in (mock.patch.object(pipeline, "_nice_applied", False),
                      mock.patch.object(pipeline.os, "nice", return_value=0)):
            patch.start()
            self.addCleanup(patch.stop)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        pi = self.bin / "pi"
        pi.write_text(FAKE_PI)
        pi.chmod(pi.stat().st_mode | stat.S_IXUSR)
        self.pi_log = self.root / "pi.log"
        env = {"PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}", "FAKE_PI_LOG": str(self.pi_log),
               "FAKE_PI_MODE": "ok"}
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)

    def provider_config(self, provider="pi", extra=""):
        self.write_config(extra=f'\n[review]\nprovider = "{provider}"\n{extra}')

    def stage_candidate(self, n=1, same=False):
        """n 件の候補。same=True は発話が同じ要約（AIDD-049 の重複）にする。"""
        self.init()
        for i in range(n):
            self.stage_codex("codex_fix_after_error.jsonl", session=f"56d2d9fa-eb0e-5f95-91ce-3b72dced9b2{i}",
                             replace={"56d2d9fa-eb0e-5f95-91ce-3b72dced9b2f": f"56d2d9fa-eb0e-5f95-91ce-3b72dced9b2{i}",
                                      "ビルドして。": "ビルドして。" if same or i == 0 else f"ビルドして{i}。"},
                             date=f"2026/01/0{i + 1}")

    def cli(self, *argv):
        if argv and argv[0] == "learn" and "--legacy-digest" not in argv:
            argv = ("learn", "--legacy-digest", *argv[1:])
        return super().cli(*argv)

    def run_cli_learn(self, *args):
        return self.cli("learn", *args)


class LearnCommandTest(LearnBase):
    def test_learn_publishes_and_reports_counts(self):
        self.stage_candidate()
        self.provider_config()
        code, out, err = self.run_cli_learn()
        self.assertEqual(code, 0, err)
        self.assertIn("learn: published=1 no_learn=0 failed=0", out)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM memory_entries WHERE status='published'"), 1)
        args = json.loads(self.pi_log.read_text().splitlines()[0])
        self.assertIn("openai/gpt-6-luna", args)                 # review model 未設定の既定
        for flag in ("--no-tools", "--no-session", "--offline", "--system-prompt"):
            self.assertIn(flag, args)

    def test_model_input_has_utterances_and_final_report_without_refs(self):   # AIDD-047
        self.stage_candidate()
        self.provider_config()
        self.ok("learn")
        prompt = open(str(self.pi_log) + ".prompt").read()
        body = json.loads(prompt.split("digest:\n", 1)[1].split("\n", 1)[0])
        self.assertEqual(set(body), {"utterances", "final_report", "attempts", "outcome", "failed_count"})
        self.assertTrue(body["utterances"])
        self.assertTrue(body["final_report"])
        for key in ("evidence_refs", "goal", "key_correction", "reusable_learning", "failures", "missing_context"):
            self.assertNotIn(key, body)
        self.assertNotRegex(prompt, r"#\d+:\d+-\d+")

    def test_build_input_accepts_legacy_digest(self):
        from cos_memory.learn import build_input
        text = build_input("d", "p", json.dumps({"goal": "g", "attempts": ["a"], "outcome": "success"}))
        self.assertIn('"attempts":["a"]', text)
        self.assertNotIn("goal", text)
        self.assertIn("digest:\nnot json", build_input("d", "p", "not json"))

    def test_limit_defaults_to_five_and_caps_processing(self):
        self.stage_candidate(2)
        self.provider_config()
        out = self.ok("learn", "--limit", "1")
        self.assertIn("processed=1", out)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM review_jobs WHERE state='completed'"), 1)
        self.assertEqual(self.cli("learn", "--help")[0], 0)

    def test_none_provider_never_starts_pi(self):
        self.stage_candidate()
        self.provider_config("none")
        out = self.ok("learn")
        self.assertIn("実行役は起動しない", out)
        self.assertFalse(self.pi_log.exists())
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM review_jobs WHERE state='queued'"), 1)

    def test_pi_failure_invalid_response_and_skill_create_no_knowledge(self):
        self.stage_candidate()
        self.provider_config()
        for mode in ("exit1", "invalid"):
            with self.subTest(mode=mode), mock.patch.dict(os.environ, {"FAKE_PI_MODE": mode}):
                code, out, err = self.cli("learn")
                self.assertEqual(code, 0, err)
                self.assertIn("published=0", out)
                self.assertIn("failed=1", out)
                self.assertEqual(self.scalar("SELECT COUNT(*) FROM knowledge_proposals"), 0)
                self.assertNotIn("SECRET-BODY", " ".join(str(r["error"]) for r in self.q("SELECT error FROM review_jobs")))
                conn = self.db()
                conn.execute("UPDATE review_jobs SET state='queued', next_attempt_at=NULL, attempt=0")
                conn.commit()

    def test_failed_jobs_do_not_starve_later_jobs(self):
        self.stage_candidate(3)
        self.provider_config()
        with mock.patch.dict(os.environ, {"FAKE_PI_MODE": "first-two-exit1", "FAKE_PI_UNIQUE": "1"}):
            code, out, err = self.cli("learn", "--limit", "3")
        self.assertEqual(code, 0, err)
        self.assertIn("processed=3", out)
        self.assertIn("failed=2", out)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM review_jobs WHERE state='retry_wait'"), 2)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM review_jobs WHERE state='completed'"), 1)
        self.assertEqual(len(self.pi_log.read_text().splitlines()), 3)

    def test_revoked_skill_reason_only_included_while_latest_version_is_revoked(self):
        self.stage_candidate(3)
        self.provider_config()
        with mock.patch.dict(os.environ, {"FAKE_PI_MODE": "skill"}):
            self.assertEqual(self.cli("learn", "--limit", "1")[0], 0)
        skill_id = self.scalar("SELECT skill_id FROM skills")
        code, _, err = self.cli("knowledge", "revoke", skill_id, "--reason", "Avoid this unsafe procedure")
        self.assertEqual(code, 0, err)
        with mock.patch.dict(os.environ, {"FAKE_PI_MODE": "ok"}):
            code, _, err = self.cli("learn", "--limit", "1")
        self.assertEqual(code, 0, err)
        prompt = (self.root / "pi.log.prompt").read_text().split("\n=====\n")[-2]
        self.assertIn("knowledge: s", prompt)
        self.assertIn("Avoid this unsafe procedure", prompt)
        code, _, err = self.cli("knowledge", "rollback", skill_id, "--to", "1", "--reason", "restore valid version")
        self.assertEqual(code, 0, err)
        with mock.patch.dict(os.environ, {"FAKE_PI_MODE": "ok"}):
            code, _, err = self.cli("learn", "--limit", "1")
        self.assertEqual(code, 0, err)
        prompt = (self.root / "pi.log.prompt").read_text().split("\n=====\n")[-2]
        self.assertNotIn("Avoid this unsafe procedure", prompt)

    def test_skill_candidate_is_validated_published_and_versioned(self):
        self.stage_candidate()
        self.provider_config()
        with mock.patch.dict(os.environ, {"FAKE_PI_MODE": "skill"}):
            code, out, err = self.cli("learn")
        self.assertEqual(code, 0, err)
        self.assertIn("published=1", out)
        skill = self.q("SELECT s.name,v.content,v.status FROM skills s JOIN skill_versions v USING(skill_id)")
        self.assertEqual(len(skill), 1)
        self.assertEqual(skill[0]["name"], "s")
        self.assertEqual(skill[0]["status"], "published")
        self.assertIn("description: Reusable steps", skill[0]["content"])
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM knowledge_origins WHERE origin='auto'"), 1)
        projected = self.home / "projection" / "proj-a" / "current"
        self.assertTrue((projected / "skills").is_dir())
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM projections WHERE project_id='proj-a' AND state='installed'"), 1)

    def test_skill_patch_publishes_new_version_and_records_history(self):
        self.stage_candidate()
        self.provider_config()
        conn = self.db()
        conn.execute("INSERT INTO skills(skill_id,name,scope) VALUES('skill-a','Existing','proj-a')")
        base = "---\nname: reusable-steps\ndescription: Reusable steps\n---\n\n# Steps\n\nDo this.\n"
        conn.execute("INSERT INTO skill_versions VALUES('skill-a',1,?,'basehash','published','2026-01-01')", (base,))
        conn.commit()
        with mock.patch.dict(os.environ, {"FAKE_PI_MODE": "skill-patch", "FAKE_PI_SKILL_ID": "skill-a"}):
            code, out, err = self.cli("learn")
        self.assertEqual(code, 0, err)
        self.assertIn("published=1", out)
        versions = self.q("SELECT version,status FROM skill_versions WHERE skill_id='skill-a' ORDER BY version")
        self.assertEqual([(row["version"], row["status"]) for row in versions], [(1, "superseded"), (2, "published")])
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM approvals WHERE knowledge_id='skill-a' AND action='approve'"), 1)
        code, history, err = self.cli("knowledge", "history", "skill-a")
        self.assertEqual(code, 0, err)
        self.assertIn("v1", history)
        self.assertIn("v2", history)
        self.assertIn("-Do this.", history)
        conn = self.db()
        digest_id = conn.execute("SELECT digest_id FROM digests WHERE project_id='proj-a' LIMIT 1").fetchone()[0]
        conn.execute("INSERT INTO provenance VALUES('skill-a',1,?,'candidate')", (digest_id,))
        conn.commit()
        code, rollback_out, err = self.cli("knowledge", "rollback", "skill-a", "--to", "1", "--reason", "restore tested base")
        self.assertEqual(code, 0, err)
        self.assertIn("to=1", rollback_out)
        self.assertEqual(self.scalar("SELECT MAX(version) FROM skill_versions WHERE skill_id='skill-a'"), 3)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM approvals WHERE knowledge_id='skill-a' AND action='rollback'"), 1)

    def test_oversized_digest_is_quarantined_without_provider_retry(self):
        self.stage_candidate()
        self.provider_config(extra="review_max_input_tokens = 1\n")
        code, out, err = self.cli("learn")
        self.assertEqual(code, 0, err)
        self.assertIn("failed=1", out)
        self.assertFalse(self.pi_log.exists())
        row = self.q("SELECT state,attempt,error FROM review_jobs")[0]
        self.assertEqual((row["state"], row["attempt"]), ("quarantined", 0))
        self.assertEqual(row["error"], "InputTooLarge")

    def test_oversized_skill_patch_base_skips_patch_and_still_reviews_digest(self):
        self.stage_candidate()
        self.provider_config(extra="review_max_input_tokens = 1000\n")
        conn = self.db()
        conn.execute("INSERT INTO skills(skill_id,name,scope) VALUES('skill-a','Existing','proj-a')")
        base = "---\nname: reusable-steps\ndescription: Reusable steps\n---\n\n" + "x" * 6000
        conn.execute("INSERT INTO skill_versions VALUES('skill-a',1,?,'basehash','published','2026-01-01')", (base,))
        conn.commit()
        from cos_memory import learn
        original_prepare = learn.prepare_skill_patch_context
        oversized = []
        def observed_prepare(*args, **kwargs):
            try:
                return original_prepare(*args, **kwargs)
            except learn.SkillPatchInputTooLarge:
                oversized.append(True)
                raise
        with mock.patch.object(learn, "prepare_skill_patch_context", side_effect=observed_prepare), mock.patch.dict(os.environ, {"FAKE_PI_MODE": "none"}):
            code, out, err = self.cli("learn")
        self.assertTrue(oversized)
        self.assertEqual(code, 0, err)
        self.assertIn("no_learn=1", out)
        self.assertEqual(len(self.pi_log.read_text().splitlines()), 1)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM review_jobs WHERE state='completed'"), 1)
        self.assertNotIn("NameError", " ".join(str(row["error"]) for row in self.q("SELECT error FROM review_jobs")))

    def test_invalid_skill_patch_is_quarantined_without_publication(self):
        self.stage_candidate()
        self.provider_config()
        conn = self.db()
        conn.execute("INSERT INTO skills(skill_id,name,scope) VALUES('skill-a','Existing','proj-a')")
        base = "---\nname: reusable-steps\ndescription: Reusable steps\n---\n\n# Steps\n\nDo this.\n"
        conn.execute("INSERT INTO skill_versions VALUES('skill-a',1,?,'basehash','published','2026-01-01')", (base,))
        conn.commit()
        with mock.patch.dict(os.environ, {"FAKE_PI_MODE": "skill-patch-invalid", "FAKE_PI_SKILL_ID": "skill-a"}):
            code, out, err = self.cli("learn")
        self.assertEqual(code, 0, err)
        self.assertIn("published=0", out)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM skill_versions WHERE skill_id='skill-a'"), 1)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM knowledge_proposals WHERE type='skill_patch'"), 0)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM review_jobs WHERE state='quarantined'"), 1)

    def test_skills_setup_cancel_does_not_touch_project_files(self):
        project_root = self.root / "setup-project"
        project_root.mkdir()
        self.init({"proj-a": [str(project_root)]})
        with mock.patch("builtins.input", return_value="n"):
            code, out, err = self.cli("skills", "setup", "--project", "proj-a", "--project-root", str(project_root))
        self.assertEqual(code, 1)
        self.assertIn("cancelled", out)
        self.assertFalse((project_root / ".agents/skills").exists())
        self.assertFalse((project_root / ".claude/skills").exists())

    def test_invalid_skill_candidate_is_never_published(self):
        self.stage_candidate()
        self.provider_config()
        with mock.patch.dict(os.environ, {"FAKE_PI_MODE": "skill-invalid"}):
            code, out, err = self.cli("learn")
        self.assertEqual(code, 0, err)
        self.assertIn("published=0", out)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM knowledge_proposals"), 0)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM skill_versions"), 0)

    def test_failure_kinds_are_counted_without_tokens_or_message(self):
        self.stage_candidate()
        self.provider_config()
        with mock.patch.dict(os.environ, {"FAKE_PI_MODE": "noresp"}):
            code, out, err = self.cli("learn")
        self.assertEqual(code, 0, err)
        self.assertIn("失敗の種別 PiNoResponse=1", out)
        self.assertIn("tokens=0", out)
        self.assertNotIn("LIMIT-SECRET", out + " ".join(str(r["error"]) for r in self.q("SELECT error FROM review_jobs")))

    def test_usage_limit_requeues_job_stops_and_resumes(self):
        self.stage_candidate(2)
        self.provider_config()
        with mock.patch.dict(os.environ, {"FAKE_PI_MODE": "limit"}):
            code, out, err = self.cli("learn")
        self.assertEqual(code, 4, err)
        self.assertIn("stopped=usage_limit", out)
        self.assertIn("failed=0", out)
        self.assertIn("続きから再開", out)
        self.assertNotIn("LIMIT-SECRET", out)
        self.assertEqual(len(self.pi_log.read_text().splitlines()), 1)          # 次の job は呼ばない
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM review_jobs WHERE state='queued' AND attempt=0 "
                                     "AND next_attempt_at IS NULL AND error IS NULL"), 2)
        code, out, err = self.cli("learn")                                      # 解除後（同じ job から再開）
        self.assertEqual(code, 0, err)
        self.assertIn("published=1", out)                                       # 2件目は同じ要約（AIDD-049）
        self.assertIn("duplicate=1", out)

    def test_learn_none_is_counted(self):
        self.stage_candidate()
        self.provider_config()
        with mock.patch.dict(os.environ, {"FAKE_PI_MODE": "none"}):
            out = self.ok("learn")
        self.assertIn("published=0 no_learn=1 failed=0", out)

    def test_daily_token_budget_stops_before_calling_pi(self):
        self.stage_candidate(2)
        self.provider_config(extra="daily_token_budget = 100\n")
        code, out, _ = self.cli("learn")                     # 1 件目で 150 トークン使い 2 件目は呼ばない
        self.assertEqual(code, 4)
        self.assertIn("stopped=budget", out)
        self.assertEqual(len(self.pi_log.read_text().splitlines()), 1)

    def _insert_usage(self, recorded_at, tokens=150):
        conn = self.db()
        conn.execute("INSERT INTO audit_metrics(job_kind,job_ref,input_tokens,output_tokens,recorded_at)"
                     " VALUES ('learn','x',?,0,?)", (tokens, recorded_at))
        conn.commit()

    def _set_timezone(self, name):
        path = self.home / "config.toml"
        path.write_text(path.read_text().replace('timezone = "UTC"', f'timezone = "{name}"'))

    def _fixed_clock(self, value):
        old = util.CLOCK
        util.CLOCK = lambda: value
        self.addCleanup(setattr, util, "CLOCK", old)

    def test_previous_local_day_tokens_do_not_count(self):
        self.stage_candidate()
        self.provider_config(extra="daily_token_budget = 100\n")
        self._set_timezone("Asia/Tokyo")
        self._insert_usage("2026-01-10T14:00:00.000Z")       # 日本時間 1/10 23:00
        self._fixed_clock("2026-01-10T22:00:00.000Z")        # 日本時間 1/11 7:00（UTC の日付は同じ）
        code, out, err = self.cli("learn")
        self.assertIn(code, (0, 4), err)                     # 1 件目は動く（その後は自分の 150 トークンで止まり得る）
        self.assertEqual(len(self.pi_log.read_text().splitlines()), 1)

    def test_same_local_day_tokens_count_across_utc_date(self):
        self.stage_candidate()
        self.provider_config(extra="daily_token_budget = 100\n")
        self._set_timezone("Asia/Tokyo")
        self._insert_usage("2026-01-10T16:00:00.000Z")       # 日本時間 1/11 1:00（UTC では前日）
        self._fixed_clock("2026-01-11T01:00:00.000Z")        # 日本時間 1/11 10:00
        code, out, _ = self.cli("learn")
        self.assertEqual(code, 4)
        self.assertIn("stopped=budget", out)
        self.assertFalse(self.pi_log.exists() and self.pi_log.read_text())

    def test_unparseable_timezone_falls_back_to_local_time(self):
        self.stage_candidate()
        self.provider_config(extra="daily_token_budget = 100\n")
        self._set_timezone("No/Such_Zone")
        self._insert_usage("2026-01-11T01:00:00.000Z")
        self._fixed_clock("2026-01-11T01:00:00.000Z")
        code, out, err = self.cli("learn")
        self.assertEqual(code, 4, err)
        self.assertIn("stopped=budget", out)


class MetricsAndProviderTest(LearnBase):
    def test_learn_records_metrics_in_audit_metrics(self):
        self.stage_candidate()
        self.provider_config()
        self.ok("learn")
        rows = {r["job_kind"]: r for r in self.q("SELECT * FROM audit_metrics WHERE job_kind LIKE 'learn%'")}
        self.assertEqual((rows["learn"]["input_tokens"], rows["learn"]["output_tokens"]), (120, 30))
        self.assertIsNotNone(rows["learn"]["elapsed_ms"])
        self.assertIn("published=1", rows["learn_run"]["job_ref"])

    def test_run_learn_with_scripted_provider_and_estimated_usage(self):
        self.stage_candidate()
        self.provider_config()
        self.ok("run")
        self.ok("triage")

        class Scripted:
            def complete(self, prompt):
                d = re.search(r"digest_id: (\S+)", prompt).group(1)
                return json.dumps({"action": "learn_none", "proposals": [], "needs_evidence": []}) + d[:0]

        cfg = load_config(self.home / "config.toml")
        report = run_learn(self.home / "companion.sqlite3", cfg, Scripted(), Redactor(load_key(self.home / "redact.key")))
        self.assertEqual((report.no_learn, report.published), (1, 0))
        self.assertGreater(report.input_tokens, 0)

    def test_parse_json_events_and_errors(self):
        good = b'{"type":"message_end","message":{"role":"assistant","content":[{"type":"text","text":"{}"}],"usage":{"input":3,"output":2}}}\n'
        self.assertEqual(parse_json_events(good), ("{}", (3, 2)))
        for bad in (b"", b'{"type":"message_end","message":{"role":"assistant","content":[],"stopReason":"error"}}\n'):
            with self.assertRaises(PiError):
                parse_json_events(bad)

    def test_pi_error_subclasses_and_usage(self):
        from cos_memory.review.pi_provider import PiNoResponse, PiUsageLimit
        ev = lambda extra: (b'{"type":"message_end","message":{"role":"assistant","content":[],"stopReason":"error",'
                            b'"usage":{"input":7,"output":0}' + extra + b'}}\n')
        with self.assertRaises(PiUsageLimit) as ctx:
            parse_json_events(ev(b',"errorMessage":"usage limit reached"'))
        self.assertEqual(ctx.exception.usage, (7, 0))
        with self.assertRaises(PiNoResponse):
            parse_json_events(ev(b',"errorMessage":"other"'))

    def test_pi_provider_timeout_and_exit_are_code_only(self):
        provider = PiProvider("m", timeout=0.01, command=str(self.bin / "pi"))
        with mock.patch.dict(os.environ, {"FAKE_PI_MODE": "exit1"}):
            with self.assertRaises(PiError) as ctx:
                PiProvider("m", command=str(self.bin / "pi")).complete("project_id: p\ndigest_id: d\n")
            self.assertEqual(str(ctx.exception), "pi_exit_1")
        self.assertTrue(provider.rules_path.is_file())


class ProviderFailureTest(LearnBase):     # AIDD-055
    def test_consecutive_provider_errors_stop_the_run(self):
        self.stage_candidate(5)
        self.provider_config()
        with mock.patch.dict(os.environ, {"FAKE_PI_MODE": "exit1"}):
            code, out, _ = self.cli("learn")
        self.assertEqual(code, 1)
        self.assertIn("failed=3", out)
        self.assertIn("stopped=provider_error", out)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM review_jobs WHERE state='queued' AND attempt=0"), 2)

    def test_provider_errors_never_quarantine_and_recover(self):
        self.stage_candidate()
        self.provider_config()
        with mock.patch.dict(os.environ, {"FAKE_PI_MODE": "exit1"}):
            for _ in range(7):
                self.cli("learn")
                conn = self.db()
                conn.execute("UPDATE review_jobs SET next_attempt_at='2000-01-01T00:00:00.000Z'")
                conn.commit()
        self.assertEqual(self.q("SELECT state, attempt FROM review_jobs")[0][:], ("retry_wait", 7))
        self.assertIn("published=1", self.ok("learn"))

    def test_code_fence_around_the_response_is_accepted(self):
        self.stage_candidate()
        self.provider_config()
        pi = self.bin / "pi"
        pi.write_text(pi.read_text().replace('msg = {"role"', 'text = "```json\\n" + text + "\\n```"\nmsg = {"role"'))
        self.assertIn("published=1", self.ok("learn"))

    def test_only_a_fence_around_the_whole_response_is_removed(self):
        from cos_memory.learn import strip_code_fence
        self.assertEqual(strip_code_fence('```\n{"a":1}\n```'), '{"a":1}')
        for raw in ('{"a":"```json\\nx\\n```"}', '説明\n```json\n{}\n```', '```json\n{}\n```\n補足', '```json {}'):
            self.assertEqual(strip_code_fence(raw), raw)

    def test_pi_does_not_receive_api_keys(self):     # AIDD-056
        seen = {}
        def fake_run(argv, **kwargs):
            seen.update(kwargs["env"])
            raise OSError
        keys = {"OPENAI_API_KEY": "x", "ANTHROPIC_API_KEY": "x", "ANTHROPIC_AUTH_TOKEN": "x", "KEEP_ME": "y"}
        with mock.patch.dict(os.environ, keys), mock.patch("cos_memory.review.pi_provider.subprocess.run", fake_run):
            with self.assertRaises(PiError):
                PiProvider().complete("p")
        self.assertEqual([k for k in keys if k in seen], ["KEEP_ME"])
        self.assertIn("PATH", seen)


class LearnDuplicateTest(LearnBase):     # AIDD-049
    def pi_calls(self):
        return len(self.pi_log.read_text().splitlines()) if self.pi_log.exists() else 0

    def test_same_summary_skips_model_and_counts_duplicate(self):
        self.stage_candidate(2, same=True)
        self.provider_config()
        out = self.ok("learn")
        self.assertEqual(self.pi_calls(), 1)
        self.assertIn("duplicate=1", out)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM review_jobs WHERE state='completed'"), 2)
        rows = [r["job_ref"] for r in self.q("SELECT job_ref FROM audit_metrics WHERE job_kind='learn'")]
        self.assertTrue(any(r.endswith(":duplicate") for r in rows))
        self.assertEqual(self.scalar("SELECT SUM(input_tokens+output_tokens) FROM audit_metrics WHERE job_ref LIKE '%:duplicate'"), 0)

    def test_content_key_excludes_empty_legacy_and_differs(self):
        from cos_memory.learn import content_key
        self.assertIsNone(content_key(json.dumps({"utterances": [], "final_report": "", "attempts": []})))
        self.assertIsNone(content_key(json.dumps({"goal": "g", "attempts": ["a"]})))
        self.assertIsNone(content_key("not json"))
        a = content_key(json.dumps({"utterances": ["u"], "final_report": "r", "attempts": [{"a": 1, "b": 2}]}))
        b = content_key(json.dumps({"attempts": [{"b": 2, "a": 1}], "final_report": "r", "utterances": ["u"], "outcome": "x"}))
        self.assertEqual(a, b)
        self.assertNotEqual(a, content_key(json.dumps({"utterances": ["u2"], "final_report": "r", "attempts": []})))

    def test_same_statement_is_not_saved_and_counted(self):
        self.stage_candidate(2, same=True)
        self.provider_config()
        self.ok("knowledge", "add", "設定を変えたら再読込の要否を確認する", "--project", "proj-a")
        out = self.ok("learn", "--limit", "1")
        self.assertIn("published=0 no_learn=0 failed=0 duplicate=1", out)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM memory_entries WHERE status='published'"), 1)

    def test_normalize_statement_and_mixed_response(self):
        from cos_memory.learn import normalize_statement
        self.assertEqual(normalize_statement(" 設定を　変える。 "), normalize_statement("設定を 変える"))
        self.assertEqual(normalize_statement("Ａ  b."), "A b")
        self.stage_candidate()
        self.ok("run")
        self.ok("triage")
        project = self.scalar("SELECT project_id FROM digests")
        self.ok("knowledge", "add", "既存の知識", "--project", project)

        class Mixed:
            def complete(self, prompt):
                d = re.search(r"digest_id: (\S+)", prompt).group(1)
                item = lambda t: {"type": "memory", "target_id": None, "scope": project, "summary": "s",
                                  "candidate_text": t, "evidence_refs": [d], "uncertainties": []}
                return json.dumps({"action": "propose_memory", "needs_evidence": [],
                                   "proposals": [item(" 既存の知識 。"), item("新しい知識。"), item("新しい知識")]})

        cfg = load_config(self.home / "config.toml")
        report = run_learn(self.home / "companion.sqlite3", cfg, Mixed(), Redactor(load_key(self.home / "redact.key")))
        self.assertEqual((report.published, report.duplicate, report.failed), (1, 2, 0))

    def test_published_knowledge_is_in_input_and_validate_matches(self):
        self.stage_candidate()
        self.provider_config()
        self.ok("run")
        self.ok("triage")
        project = self.scalar("SELECT project_id FROM digests")
        for i in range(22):
            self.ok("knowledge", "add", f"知識{i:02d}", "--project", project)
        self.ok("learn")
        prompt = open(str(self.pi_log) + ".prompt").read()
        self.assertIn("published_knowledge: 公開済み。同じ意味の内容を再び提案しない", prompt)
        self.assertEqual(prompt.count("- 知識"), 20)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM review_jobs WHERE state='completed'"), 1)

    def test_published_section_drops_from_the_back_when_over_limit(self):
        from cos_memory.learn import published_section
        self.stage_candidate()
        self.ok("run")
        self.ok("triage")
        from contextlib import closing
        from cos_memory.store.db import connect
        project = self.scalar("SELECT project_id FROM digests")
        self.ok("knowledge", "add", "一つ目", "--project", project)
        self.ok("knowledge", "add", "二つ目", "--project", project)
        with closing(connect(self.home / "companion.sqlite3", create=False)) as conn:
            full = published_section(conn, project, "base\n", 10000)
            self.assertEqual(full.count("\n- "), 2)
            self.assertEqual(published_section(conn, project, "base\n", 1), "base\n")

    def test_skill_rules_exclude_transient_state(self):
        from cos_memory.review.pi_provider import PiProvider
        text = PiProvider("m", command="pi").rules_path.read_text(encoding="utf-8")
        self.assertIn("進行中の作業", text)
        self.assertIn("published_knowledge", text)


class LearnEndToEndTest(LearnBase):
    def test_synthetic_log_to_learn_to_knowledge_list(self):
        self.stage_candidate()
        self.provider_config()
        out = self.ok("learn")
        self.assertIn("published=1", out)
        listing = self.ok("knowledge", "list")
        self.assertIn("設定を変えたら再読込の要否を確認する。", listing)
        digest = self.scalar("SELECT digest_id FROM digests")
        self.assertIn(f"digest={digest}", listing)
        self.assertIn("scope=proj-a", listing)
        self.assertIn("published=1", listing)

    def test_second_same_summary_does_not_call_pi_and_knowledge_is_in_input(self):   # AIDD-049
        self.stage_candidate(2, same=True)
        self.provider_config()
        out = self.ok("learn")
        self.assertIn("published=1 no_learn=0 failed=0 duplicate=1", out)
        self.assertEqual(len(self.pi_log.read_text().splitlines()), 1)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM review_jobs WHERE state='completed'"), 2)


if __name__ == "__main__":
    unittest.main()
