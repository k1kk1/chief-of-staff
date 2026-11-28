"""AIDD-048：learn の実行役（pi / apple-fm / claude / codex）・モデル・effort の選択と知識への記録。実モデルは呼ばない。"""

import json
import os
import stat
import unittest
from unittest import mock

import helpers
from test_learn import LearnBase
from cos_memory.review.provider import EFFORTS, make_provider, resolve_selection
from cos_memory.store import db, migrate

_COMMON = r'''
import json, os, re, sys
prompt = sys.stdin.read()
log = os.environ["FAKE_PI_LOG"]
open(log, "a").write(json.dumps({"argv": sys.argv[1:], "api_key": [k for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY", "CODEX_API_KEY") if k in os.environ]}) + "\n")
mode = os.environ.get("FAKE_PI_MODE", "ok")
def answer():
    digest = re.search(r"digest_id: (\S+)", prompt).group(1)
    project = re.search(r"project_id: (\S+)", prompt).group(1)
    return json.dumps({"action": "propose_memory", "proposals": [{"type": "memory", "target_id": None, "scope": project,
        "summary": "s", "candidate_text": "設定を変えたら再読込の要否を確認する。" + digest[-4:], "evidence_refs": [digest],
        "uncertainties": []}], "needs_evidence": []})
'''
FAKE_CLAUDE = _COMMON + r'''
if mode == "limit":
    print(json.dumps({"type": "result", "subtype": "success", "is_error": True, "result": "LIMIT-SECRET You've hit your usage limit"}))
    sys.exit(1)
if mode == "noresp":
    print("not json"); sys.exit(0)
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": answer(),
    "usage": {"input_tokens": 10, "cache_creation_input_tokens": 20, "cache_read_input_tokens": 30, "output_tokens": 7},
    "modelUsage": {"claude-sonnet-5-5-20260101": {"outputTokens": 7}}}))
'''
FAKE_CODEX = _COMMON + r'''
if mode == "limit":
    sys.stderr.write("LIMIT-SECRET You've hit your usage limit"); sys.exit(1)
if mode == "exit1":
    sys.exit(3)
out = sys.argv[sys.argv.index("-o") + 1]
if mode != "noresp":
    open(out, "w").write(answer())
print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 40, "output_tokens": 9}}))
'''


class ProviderBase(LearnBase):
    def setUp(self):
        super().setUp()
        for name, body in (("claude", FAKE_CLAUDE), ("codex", FAKE_CODEX)):
            path = self.bin / name
            path.write_text("#!/usr/bin/env python3\n" + body)
            path.chmod(path.stat().st_mode | stat.S_IXUSR)
        patcher = mock.patch.dict(os.environ, {"FAKE_PI_UNIQUE": "1", "ANTHROPIC_API_KEY": "k", "OPENAI_API_KEY": "k", "CODEX_API_KEY": "k"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def last_call(self):
        call = json.loads(self.pi_log.read_text().splitlines()[-1])
        return call if isinstance(call, dict) else {"argv": call, "api_key": []}      # 偽の pi は argv だけを記録する

    def origin_of_published(self):
        return tuple(self.q("SELECT provider, model, effort FROM knowledge_origins")[0])


class SelectionTest(ProviderBase):
    def test_pi_defaults_and_apple_fm_uses_direct_fm_for_learn(self):      # 受け入れ 1
        self.stage_candidate(2)
        self.provider_config()
        self.ok("learn", "--limit", "1")
        argv = self.last_call()["argv"]
        self.assertEqual(argv[argv.index("--model") + 1], "openai/gpt-6-luna")
        self.assertEqual(argv[argv.index("--thinking") + 1], "medium")
        self.assertEqual(self.origin_of_published(), ("pi", "openai/gpt-6-luna", "medium"))
        import subprocess
        def fm_run(argv, **kwargs):
            self.assertEqual(argv[1:3], ["respond", "--no-stream"])
            self.assertIn("--schema", argv)
            prompt = kwargs["input"]
            digest = __import__("re").search(r"digest_id: (\S+)", prompt).group(1)
            project = __import__("re").search(r"project_id: (\S+)", prompt).group(1)
            result = {"action": "propose_memory", "proposals": [{"type": "memory", "target_id": None,
                "scope": project, "summary": "s", "candidate_text": "確認してから操作する" + digest[-4:],
                "evidence_refs": [digest], "uncertainties": []}], "needs_evidence": []}
            return subprocess.CompletedProcess(argv, 0, json.dumps(result), "")
        with mock.patch("cos_memory.review.apple_fm_provider.subprocess.run", side_effect=fm_run):
            self.ok("learn", "--provider", "apple-fm")
        self.assertEqual(len(self.pi_log.read_text().splitlines()), 1)  # 2件目を Pi に送らない
        self.assertEqual(self.q("SELECT provider, model, effort FROM knowledge_origins ORDER BY created_at DESC")[0][:3],
                         ("apple-fm", "fm/system", "off"))
        from cos_memory.review.provider import make_provider
        legacy = make_provider("apple-fm", purpose="conversation_summary")
        self.assertEqual(legacy.name, "apple-fm")
        self.assertEqual(legacy.model, "fm/system")

    def test_apple_fm_semantic_response_still_uses_existing_validator(self):
        self.stage_candidate()
        self.provider_config()
        import subprocess
        malformed_for_validator = json.dumps({"action": "unexpected", "proposals": [], "needs_evidence": []})
        with mock.patch("cos_memory.review.apple_fm_provider.subprocess.run", return_value=subprocess.CompletedProcess([], 0, malformed_for_validator, "")):
            out = self.ok("learn", "--provider", "apple-fm")
        self.assertIn("failed=1", out)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM knowledge_proposals"), 0)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM review_jobs WHERE state='quarantined'"), 1)

    def test_apple_fm_is_budget_exempt_and_audit_is_not_counted(self):
        self.stage_candidate()
        self.provider_config(extra="daily_token_budget = 1\n")
        conn = self.db()
        from cos_memory.util import now_iso
        conn.execute("INSERT INTO audit_metrics(job_kind,job_ref,input_tokens,output_tokens,retries,elapsed_ms,cpu_ms,recorded_at) VALUES('learn','preexisting',5,0,0,0,NULL,?)", (now_iso(),))
        conn.commit()
        import subprocess
        response = json.dumps({"action": "learn_none", "proposals": [], "needs_evidence": []})
        with mock.patch("cos_memory.review.apple_fm_provider.subprocess.run", return_value=subprocess.CompletedProcess([], 0, response, "")):
            out = self.ok("learn", "--provider", "apple-fm")
        self.assertIn("provider=apple-fm", out)
        kinds = {r[0] for r in self.q("SELECT DISTINCT job_kind FROM audit_metrics")}
        self.assertIn("apple_fm_learn", kinds)
        self.assertIn("apple_fm_learn_run", kinds)
        from cos_memory.learn import tokens_used_today
        from cos_memory.config import load_config
        self.assertEqual(tokens_used_today(self.db(), load_config(self.home / "config.toml").timezone), 5)

    def test_claude_argv_env_and_origin(self):
        self.stage_candidate(2)
        self.provider_config()
        self.ok("learn", "--limit", "1", "--provider", "claude")
        call = self.last_call()
        self.assertNotIn("--effort", call["argv"])                       # 未指定なら付けない
        self.assertEqual(call["argv"][call["argv"].index("--model") + 1], "claude-sonnet-5-5")
        for flag in ("--safe-mode", "--strict-mcp-config", "--no-session-persistence", "--system-prompt-file"):
            self.assertIn(flag, call["argv"])
        self.assertFalse({"ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"} & set(call["api_key"]))
        self.assertEqual(self.origin_of_published(), ("claude", "claude-sonnet-5-5", None))
        self.assertIn("by=claude/claude-sonnet-5-5/-", self.ok("knowledge", "list"))
        self.ok("learn", "--provider", "claude", "--effort", "high")
        argv = self.last_call()["argv"]
        self.assertEqual(argv[argv.index("--effort") + 1], "high")

    def test_codex_argv_env_and_origin(self):
        self.stage_candidate()
        self.provider_config()
        out = self.ok("learn", "--provider", "codex", "--effort", "medium")
        call = self.last_call()
        argv = call["argv"]
        self.assertEqual(argv[argv.index("-m") + 1], "gpt-6-luna")
        self.assertIn('model_reasoning_effort="medium"', argv)
        self.assertIn("--ephemeral", argv)
        self.assertIn("-s", argv)
        self.assertFalse({"OPENAI_API_KEY", "CODEX_API_KEY"} & set(call["api_key"]))
        self.assertEqual(self.origin_of_published(), ("codex", "gpt-6-luna", "medium"))
        self.assertIn("provider=codex", out)

    def test_cli_options_override_config_only_for_that_run(self):      # 受け入れ 1 優先順位
        self.stage_candidate(3)
        self.provider_config(extra='effort = "high"\n[review.models]\nreview = "custom/m"\n')
        self.ok("learn", "--limit", "1")
        self.assertEqual(self.origin_of_published(), ("pi", "custom/m", "high"))
        self.ok("learn", "--limit", "1", "--provider", "codex")           # 違う実行役は設定の model/effort を使わない
        self.assertEqual(self.last_call()["argv"][self.last_call()["argv"].index("-m") + 1], "gpt-6-luna")
        self.ok("learn", "--limit", "1", "--model", "other/m", "--effort", "minimal")
        self.assertEqual(self.origin_of_published()[1:], ("custom/m", "high"))    # 最初の版は変わらない
        self.assertIn(("pi", "other/m", "minimal"), {tuple(r) for r in self.q("SELECT provider,model,effort FROM knowledge_origins")})

    def test_invalid_effort_hermes_and_config_are_config_errors(self):
        self.stage_candidate()
        self.provider_config()
        for args in (("--provider", "claude", "--effort", "off"), ("--provider", "apple-fm", "--effort", "low"),
                     ("--provider", "hermes", "--model", "m"), ("--effort", "bogus")):   # hermes は choices エラー
            code, _, err = self.cli("learn", *args)
            self.assertEqual(code, 2, args)
        self.assertFalse(self.pi_log.exists())
        self.provider_config(extra='effort = "bogus"\n')
        self.assertEqual(self.cli("status")[0], 2)
        self.assertEqual(sorted(EFFORTS), ["apple-fm", "claude", "codex", "pi"])
        with self.assertRaises(ValueError):
            resolve_selection("unknown", "m", None)
        self.assertIsNone(make_provider("none"))


class AppleFmProviderTest(unittest.TestCase):
    def test_synthetic_valid_actions_pass_existing_validator(self):
        import subprocess
        from cos_memory.review.apple_fm_provider import AppleFmLearnProvider
        from cos_memory.review.validate import validate_response

        provider = AppleFmLearnProvider()
        cases = [
            {"action": "learn_none", "proposals": [], "needs_evidence": []},
            {"action": "propose_memory", "proposals": [{"type": "memory", "target_id": "",
             "scope": "project-1", "summary": "memory", "candidate_text": "Reusable fact.",
             "evidence_refs": ["digest-1"], "uncertainties": []}], "needs_evidence": []},
            {"action": "propose_skill", "proposals": [{"type": "skill_new", "target_id": "",
             "scope": "project-1", "summary": "skill", "candidate_text": "---\nname: example\ndescription: example\n---\n",
             "evidence_refs": ["digest-1"], "uncertainties": []}], "needs_evidence": []},
        ]
        for response in cases:
            with self.subTest(action=response["action"]), mock.patch(
                "cos_memory.review.apple_fm_provider.subprocess.run",
                return_value=subprocess.CompletedProcess([], 0, json.dumps(response), ""),
            ):
                normalized = provider.complete("synthetic prompt")
                result = validate_response(normalized, digest_id="digest-1", project_id="project-1",
                                          input_text="synthetic input", max_input_tokens=100)
                self.assertEqual(result.action, response["action"])
                self.assertEqual(len(result.proposals), len(response["proposals"]))

    def test_schema_success_timeout_exit_and_bad_json_are_mapped(self):
        import subprocess
        from cos_memory.review.apple_fm_provider import AppleFmLearnProvider, REVIEW_SCHEMA
        from cos_memory.review.provider import ProviderError, ProviderTimeout
        provider = AppleFmLearnProvider(timeout=0.25)
        body = json.dumps({"action": "learn_none", "proposals": [], "needs_evidence": []})
        def success(argv, **kwargs):
            schema_path = argv[argv.index("--schema") + 1]
            from pathlib import Path
            self.assertEqual(json.loads(Path(schema_path).read_text()), REVIEW_SCHEMA)
            fixture = Path(__file__).parent / "schema_fixtures" / "apple_fm_learn.schema.json"
            self.assertEqual(REVIEW_SCHEMA, json.loads(fixture.read_text()))
            self.assertIn("--instructions", argv)
            self.assertEqual(kwargs["timeout"], 0.25)
            return subprocess.CompletedProcess(argv, 0, body, "")
        with mock.patch("cos_memory.review.apple_fm_provider.subprocess.run", side_effect=success):
            self.assertEqual(json.loads(provider.complete("prompt"))["action"], "learn_none")
        with mock.patch("cos_memory.review.apple_fm_provider.subprocess.run", side_effect=subprocess.TimeoutExpired("fm", 0.25)):
            with self.assertRaises(ProviderTimeout): provider.complete("prompt")
        with mock.patch("cos_memory.review.apple_fm_provider.subprocess.run", return_value=subprocess.CompletedProcess([], 2, "", "secret")):
            with self.assertRaises(ProviderError): provider.complete("prompt")
        with mock.patch("cos_memory.review.apple_fm_provider.subprocess.run", return_value=subprocess.CompletedProcess([], 0, "not-json", "")):
            with self.assertRaises(ProviderError): provider.complete("prompt")
        proposal_response = {"action": "propose_memory", "proposals": [{"type": "memory", "target_id": "",
            "scope": "p", "summary": "s", "candidate_text": "c", "evidence_refs": ["d"],
            "uncertainties": []}], "needs_evidence": []}
        with mock.patch("cos_memory.review.apple_fm_provider.subprocess.run", return_value=subprocess.CompletedProcess([], 0, json.dumps(proposal_response), "")):
            normalized = json.loads(provider.complete("prompt"))
        self.assertIsNone(normalized["proposals"][0]["target_id"])


class InitDefaultTest(helpers.CompanionCase):
    def test_init_template_defaults_to_pi_luna_and_learn_still_needs_projects(self):    # 受け入れ 1 init
        from cos_memory.config import CONFIG_TEMPLATE, parse_config
        import tomllib
        cfg = parse_config(tomllib.loads(CONFIG_TEMPLATE), require_projects=False)
        self.assertEqual((cfg.review.provider, cfg.review.model("review"), cfg.review.effort), ("pi", "openai/gpt-6-luna", ""))
        self.ok("init")
        self.assertNotEqual(self.cli("learn")[0], 0)                 # projects が空なら従来どおり拒否


class FailureKindTest(ProviderBase):
    def check_usage_limit(self, name):    # 受け入れ 3
        self.stage_candidate(2)
        self.provider_config()
        with mock.patch.dict(os.environ, {"FAKE_PI_MODE": "limit"}):
            code, out, err = self.cli("learn", "--provider", name)
        self.assertEqual(code, 4, err)
        self.assertIn("stopped=usage_limit", out)
        self.assertIn(f"{name} の利用上限", out)
        self.assertNotIn("LIMIT-SECRET", out + err)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM review_jobs WHERE state='queued' AND attempt=0 AND error IS NULL"), 2)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM memory_entries"), 0)
        self.assertIn("published=2", self.ok("learn", "--provider", name))          # 解除後に続きから

    def test_claude_usage_limit_stops_without_consuming_job(self):
        self.check_usage_limit("claude")

    def test_codex_usage_limit_stops_without_consuming_job(self):
        self.check_usage_limit("codex")

    def check_failure(self, mode, kind):
        self.stage_candidate()
        self.provider_config()
        with mock.patch.dict(os.environ, {"FAKE_PI_MODE": mode}):
            _, out, _ = self.cli("learn", "--provider", "codex")
        self.assertIn(f"{kind}=1", out)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM memory_entries"), 0)

    def test_codex_limit_judged_only_from_stderr_and_error_events(self):
        from cos_memory.review.cli_provider import _codex_error_text, is_usage_limit
        out = (b'{"type":"item.completed","item":{"text":"usage limit"}}\n'
               b'{"type":"turn.failed","error":{"message":"You hit your usage limit"}}\n')
        self.assertTrue(is_usage_limit(_codex_error_text(out)))
        self.assertFalse(is_usage_limit(_codex_error_text(b'{"type":"item.completed","item":{"text":"usage limit"}}\n')))

    def test_codex_exit_kind(self):
        self.check_failure("exit1", "CodexExit")

    def test_codex_no_response_kind(self):
        self.check_failure("noresp", "CodexNoResponse")

    def test_claude_no_response_and_unavailable(self):
        self.stage_candidate()
        self.provider_config()
        with mock.patch.dict(os.environ, {"FAKE_PI_MODE": "noresp"}):
            _, out, _ = self.cli("learn", "--provider", "claude")
        self.assertIn("ClaudeNoResponse=1", out)
        with mock.patch.dict(os.environ, {"PATH": "/nonexistent"}):
            from cos_memory.review.cli_provider import ClaudeProvider, CLAUDE_ERRORS
            with self.assertRaises(CLAUDE_ERRORS["Unavailable"]):
                ClaudeProvider("m").complete("x")


class OriginStorageTest(helpers.CompanionCase):
    def test_knowledge_add_records_provider_model_effort_and_list_shows(self):    # 受け入れ 2
        self.init()
        self.ok("knowledge", "add", "--project", "proj-a", "確認してから実行する。", "--provider", "codex",
                "--model", "gpt-6-luna", "--effort", "low")
        self.ok("knowledge", "add", "--project", "proj-a", "手動だけの知識。")
        listing = self.ok("knowledge", "list")
        self.assertIn("by=codex/gpt-6-luna/low", listing)
        self.assertIn("by=-", listing)
        self.ok("knowledge", "add", "--project", "proj-a", "別の実行役の由来。", "--provider", "  my  agent ")
        self.assertIn("by=my agent/-/-", self.ok("knowledge", "list"))
        self.assertEqual(self.cli("knowledge", "add", "--project", "proj-a", "長い。", "--provider", "x" * 65)[0], 2)

    def test_schema7_to_8_adds_columns_in_fresh_order(self):
        fresh = db.connect(self.root / "fresh.sqlite3")
        self.addCleanup(fresh.close)
        migrate.ensure_schema(fresh)
        want = [r[1] for r in fresh.execute("PRAGMA table_info(knowledge_origins)")]
        old = db.connect(self.root / "old.sqlite3")
        self.addCleanup(old.close)
        migrate.ensure_schema(old)
        for column in ("provider", "model", "effort"):
            old.execute(f"ALTER TABLE knowledge_origins DROP COLUMN {column}")
        old.execute("UPDATE meta SET value='7' WHERE key='schema_version'")
        old.execute("INSERT INTO memory_entries VALUES('m',1,'p','t','published','x')")
        old.execute("INSERT INTO knowledge_origins VALUES('m',1,'auto','auto',NULL,'x')")
        self.assertEqual(migrate.ensure_schema(old), (10, "migrated"))
        self.assertEqual([r[1] for r in old.execute("PRAGMA table_info(knowledge_origins)")], want)
        self.assertEqual(tuple(old.execute("SELECT provider,model,effort FROM knowledge_origins").fetchone()), (None, None, None))
        self.assertEqual(want[-3:], ["provider", "model", "effort"])


if __name__ == "__main__":
    unittest.main()
