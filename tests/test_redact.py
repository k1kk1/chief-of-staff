"""redact：秘匿化（§8.1）の単体試験と「保存前に必ず適用」の確認（AT-06 の合否は P2）。"""

import json
import re
import unittest

import helpers
from ai_companion.normalize import redact
from ai_companion.normalize.redact import MAX_HITS_PER_EVENT, OVERFLOW_TEXT, Redactor

KEY = b"k" * 32
TAG = re.compile(r"\[REDACTED:([a-z_]+):([0-9a-f]{8})\]")

# ダミーの秘密（形式だけ模倣）。ソースに完全な形を書かないよう断片から組み立てる
SK = "sk" + "-" + "A" * 32
GHP = "gh" + "p_" + "B" * 36
GITHUB_PAT = "github" + "_pat_" + "C" * 30
XOXB = "xox" + "b-" + "1234567890-abcdefghij"
AKIA = "AKI" + "A" + "D" * 16
JWT = "ey" + "JhbGciOiJIUzI1NiJ9.eyJzdWIiOiJkdW1teSJ9.ZHVtbXlzaWc"
PEM = "-----BEGIN RSA PRIVATE KEY-----\nZHVtbXkga2V5\n-----END RSA PRIVATE KEY-----"


def redactor() -> Redactor:
    return Redactor(KEY)


class RulesTest(unittest.TestCase):
    def check(self, text: str, kind: str, secret: str, hits: int = 1):
        out, n = redactor().redact_text(text)
        self.assertEqual(n, hits, out)
        self.assertNotIn(secret, out)
        self.assertIn(f"[REDACTED:{kind}:", out)
        return out

    def test_private_key_pem_block(self):
        out = self.check(f"before\n{PEM}\nafter", "private_key", "ZHVtbXkga2V5")
        self.assertTrue(out.startswith("before\n") and out.endswith("\nafter"))

    def test_truncated_pem_without_end_marker_is_redacted_to_the_end(self):
        out = self.check("x -----BEGIN PRIVATE KEY-----\nZHVtbXkga2V5\nmore", "private_key", "ZHVtbXkga2V5")
        self.assertTrue(out.startswith("x "))

    def test_authorization_header_keeps_the_label(self):
        out = self.check("Authorization: Bearer abcDEF0123456789", "auth_header", "abcDEF0123456789")
        self.assertTrue(out.startswith("Authorization: [REDACTED:auth_header:"))
        self.check('curl -H "Authorization: Basic ZHVtbXk6ZHVtbXk=" https://example.invalid', "auth_header", "ZHVtbXk6")
        self.check('{"Authorization": "Bearer abc123"}', "auth_header", "abc123")
        self.check("Proxy-Authorization: Basic xyz123abc", "auth_header", "xyz123abc")

    def test_known_token_formats(self):
        for secret in (SK, GHP, GITHUB_PAT, XOXB, AKIA):
            self.check(f"use {secret} now", "token", secret)

    def test_jwt(self):
        self.check(f"token is {JWT}.", "jwt", JWT.split(".")[1])

    def test_url_embedded_credentials_keep_scheme_and_host(self):
        out = self.check("git clone https://alice:s3cretPass@example.invalid/repo.git", "url_credential", "s3cretPass")
        self.assertIn("https://[REDACTED:url_credential:", out)
        self.assertIn("@example.invalid/repo.git", out)
        out2, _ = redactor().redact_text("git clone ssh://git@example.invalid/repo.git")   # パスワードの無い URL
        self.assertNotIn("url_credential", out2)    # git@host はメールの形のため email として過検出される（安全側）

    def test_assignment_values_keep_the_name(self):
        out = self.check("api_key=SuperSecretValue", "secret_assignment", "SuperSecretValue")
        self.assertTrue(out.startswith("api_key=[REDACTED:"))
        self.check("export GITHUB_TOKEN=abcdef123", "secret_assignment", "abcdef123")
        self.check('{"password": "hunter2hunter2"}', "secret_assignment", "hunter2hunter2")
        self.check("password = 'p@ss w0rd'", "secret_assignment", "p@ss w0rd")
        self.check("client_secret: zzz999yyy", "secret_assignment", "zzz999yyy")
        self.check("accessToken: 'camelCaseValue'", "secret_assignment", "camelCaseValue")

    def test_names_that_only_contain_a_keyword_are_not_assignments(self):
        for text in ("max_tokens=4096", "token_count: 12", "input_tokens = 3", "the token was valid",
                     "tokens: 5", "passwordless login", "secretary: Ann"):
            out, n = redactor().redact_text(text)
            self.assertEqual((out, n), (text, 0), text)

    def test_email(self):
        out = self.check("連絡先 dummy.person+tag@example.invalid まで", "email", "dummy.person")
        self.assertTrue(out.startswith("連絡先 ") and out.endswith(" まで"))

    def test_hmac_tag_is_stable_for_the_same_value_and_depends_on_the_key(self):
        a1, _ = redactor().redact_text("api_key=SameValue1")
        a2, _ = redactor().redact_text("token: SameValue1")
        self.assertEqual(TAG.search(a1).group(2), TAG.search(a2).group(2))     # 同じ値の出現を追跡できる
        other, _ = Redactor(b"x" * 32).redact_text("api_key=SameValue1")
        self.assertNotEqual(TAG.search(a1).group(2), TAG.search(other).group(2))  # 鍵が無ければ照合できない
        different, _ = redactor().redact_text("api_key=OtherValue2")
        self.assertNotEqual(TAG.search(a1).group(2), TAG.search(different).group(2))

    def test_tag_is_not_the_plain_hash_of_the_value(self):
        import hashlib
        value = "SameValue1"
        out, _ = redactor().redact_text(f"api_key={value}")
        self.assertNotEqual(TAG.search(out).group(2), hashlib.sha256(value.encode()).hexdigest()[:8])

    def test_reapplying_is_stable(self):
        once, n1 = redactor().redact_text(f"token={SK} mail a@b.co {JWT}")
        twice, n2 = redactor().redact_text(once)
        self.assertGreater(n1, 0)
        self.assertEqual((twice, n2), (once, 0))   # LLM 送信前の 2 回目の適用でタグを入れ子にしない

    def test_overlapping_matches_count_once(self):
        out, n = redactor().redact_text(f"token={GHP}")    # 代入と既知のトークン形式が同じ値に重なる
        self.assertEqual(n, 1, out)
        self.assertNotIn(GHP, out)

    def test_limit_returns_overflow_text_and_never_the_original(self):
        text = " ".join(f"user{i}@example.invalid" for i in range(5))
        out, n = redactor().redact_text(text, limit=2)
        self.assertEqual((out, n), (OVERFLOW_TEXT, 3))
        self.assertNotIn("example.invalid", out)

    def test_redact_payload_walks_nested_values_and_counts(self):
        payload = {"text": f"a {SK}", "items": [{"x": "b@c.invalid"}, "plain"], "n": 3, "flag": True, "none": None}
        out, hits = redactor().redact_payload(payload)
        self.assertEqual(hits, 2)
        self.assertEqual(out["n"], 3)
        self.assertIs(out["flag"], True)
        self.assertIsNone(out["none"])
        self.assertNotIn(SK, json.dumps(out))
        self.assertEqual(out["items"][1], "plain")

    def test_redact_payload_limit_is_shared_across_values(self):
        payload = {"a": "x@y.invalid z@y.invalid", "b": "w@y.invalid v@y.invalid"}
        out, hits = redactor().redact_payload(payload, limit=3)
        self.assertGreater(hits, 3)
        self.assertIn(OVERFLOW_TEXT, json.dumps(out))

    def test_key_file_must_be_long_enough(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "short.key"
            path.write_bytes(b"short")
            with self.assertRaises(ValueError):
                redact.load_key(path)
            path.write_bytes(b"k" * 32)
            self.assertEqual(redact.load_key(path), b"k" * 32)

    def test_pathological_inputs_stay_fast(self):
        import time
        started = time.monotonic()
        for text in ("a." * 200_000, "-" * 400_000, "a_" * 200_000, "@" * 100_000, "token=" * 20_000):
            redactor().redact_text(text, limit=MAX_HITS_PER_EVENT)
        self.assertLess(time.monotonic() - started, 5.0)


class RedactionVersionTest(unittest.TestCase):
    def test_rules_changed_so_the_redaction_version_is_2(self):
        from ai_companion.adapters import parser_version_for
        self.assertEqual(redact.REDACTION_VERSION, "2")
        self.assertEqual(parser_version_for("codex"), "codex-1+r2")        # 再取込（replay）の対象になる
        self.assertEqual(parser_version_for("claude_code"), "claude_code-3+r2")


class EscapeBoundaryTest(unittest.TestCase):
    """M-2：ログにリテラルで残ったエスケープ（\\n \\t など）の直後の秘密も検出する。語の途中（risk-… task-…）は引き続き検出しない。"""

    ESCAPES = ("\\n", "\\t", "\\r", "\\f", "\\v", "\\u0020", "\\x20")
    CASES = (   # (秘密を含む文字列, 残ってはならない値)
        (SK, SK),
        (GHP, GHP),
        (GITHUB_PAT, GITHUB_PAT),
        (XOXB, XOXB),
        (AKIA, AKIA),
        (JWT, JWT.split(".")[1]),
        ("password=hunter2hunter2", "hunter2hunter2"),
        ("token: abc12345", "abc12345"),
        ("api_key=SuperSecretValue", "SuperSecretValue"),
        ("Authorization: Bearer abcDEF0123456789", "abcDEF0123456789"),
    )

    def test_secrets_right_after_a_literal_escape_are_redacted(self):
        for escape in self.ESCAPES:
            for text, secret in self.CASES:
                with self.subTest(escape=escape, secret=text[:12]):
                    source = "x" + escape + text
                    out, hits = redactor().redact_text(source)
                    self.assertGreaterEqual(hits, 1, source)
                    self.assertNotIn(secret, out)
                    self.assertTrue(out.startswith("x" + escape), out)      # エスケープ自体は残す

    def test_the_reported_examples(self):
        for secret in (SK, GHP, AKIA, JWT, "password=hunter2hunter2", "Authorization: Bearer abcDEF0123456789"):
            out, hits = redactor().redact_text("x\\n" + secret)
            self.assertGreaterEqual(hits, 1, secret)
            self.assertNotIn(secret.split("=")[-1].split(" ")[-1], out)
        self.assertEqual(redactor().redact_text("x\\n" + SK)[1], 1)

    def test_real_control_characters_were_already_a_boundary(self):
        for control in ("\n", "\t", "\r", " "):
            out, hits = redactor().redact_text("x" + control + SK)
            self.assertEqual(hits, 1, repr(control))

    def test_secrets_inside_a_word_are_still_not_detected(self):
        for prefix in ("ri", "ta", "x", "a", "9"):
            for text in (SK, GHP, AKIA, JWT, "password=hunter2hunter2", "Authorization: Bearer abcDEF0123456789"):
                source = prefix + text
                out, hits = redactor().redact_text(source)
                if text.startswith("password") or text.startswith("Authorization"):
                    self.assertEqual(hits, 0, source)         # mypassword=… xAuthorization:… は名前の途中
                else:
                    self.assertEqual((out, hits), (source, 0), source)
        self.assertEqual(redactor().redact_text("risk-" + "A" * 32), ("risk-" + "A" * 32, 0))
        self.assertEqual(redactor().redact_text("task-" + "A" * 32), ("task-" + "A" * 32, 0))

    def test_an_escape_that_ends_inside_a_word_is_not_a_boundary(self):
        source = "\\task-" + "A" * 32          # \t の直後ではなく 語（task）の途中から始まる
        self.assertEqual(redactor().redact_text(source), (source, 0))

    def test_hyphenated_header_name_is_still_detected(self):
        out, hits = redactor().redact_text("Proxy-Authorization: Basic xyz123abc")
        self.assertEqual(hits, 1)
        self.assertNotIn("xyz123abc", out)


class PathologicalInputTest(unittest.TestCase):
    """M-1：病的な入力でも 100 万文字を 1 秒未満（入力長に比例する時間）で処理する。"""

    N = 1_000_000
    LIMIT_SECONDS = 1.0

    def cases(self):
        n = self.N
        return {
            "Authorization: + 空白": "Authorization:" + " " * n,
            "Authorization: + タブと空白": "Authorization:" + "\t " * (n // 2),
            "authorization + 空白（コロンなし）": "authorization" + " " * n,
            "Authorization: x + 空白": "Authorization: x" + " " * n,
            "authorization: の連続": "authorization:" * (n // 14),
            "password= + 空白": "password=" + " " * n,
            "password=\" 閉じない": 'password="' + "a" * n,
            "sk- の長い連続": "sk-" + "A" * n,
            "AKIA + 小文字で終わる": "AKIA" + "A" * n + "a",
            "eyJ の連続": "eyJ" * (n // 3),
            "メールの形の連続": "a@" * (n // 2),
            "URL の形の連続": "x://" * (n // 4),
            "PEM の開始の連続": "-----BEGIN " * (n // 11),
            "エスケープの連続 + 秘密": "\\n" * (n // 2) + SK,
        }

    def test_each_input_finishes_in_under_a_second(self):
        import time
        for name, text in self.cases().items():
            with self.subTest(name):
                self.assertGreaterEqual(len(text), self.N - 20)
                started = time.perf_counter()
                redactor().redact_text(text, limit=MAX_HITS_PER_EVENT)
                self.assertLess(time.perf_counter() - started, self.LIMIT_SECONDS, name)

    def test_authorization_with_trailing_spaces_keeps_the_spaces_outside_the_tag(self):
        text = "Authorization: Bearer abc" + " " * 100_000 + "\nnext line"
        out, hits = redactor().redact_text(text)
        self.assertEqual(hits, 1)
        self.assertRegex(out, r"^Authorization: \[REDACTED:auth_header:[0-9a-f]{8}\] {100000}\nnext line$")

    def test_many_detections_without_a_limit_stay_linear(self):
        import time
        text = "a@b.co " * 100_000                       # 範囲の重なりの判定が二次時間だと終わらない
        started = time.perf_counter()
        out, hits = redactor().redact_text(text, limit=None)
        self.assertLess(time.perf_counter() - started, self.LIMIT_SECONDS)
        self.assertEqual(hits, 100_000)
        self.assertNotIn("b.co", out)

    def test_overflow_is_reported_without_scanning_everything(self):
        import time
        text = "a@b.co " * 200_000
        started = time.perf_counter()
        out, hits = redactor().redact_text(text, limit=MAX_HITS_PER_EVENT)
        self.assertEqual((out, hits), (OVERFLOW_TEXT, MAX_HITS_PER_EVENT + 1))
        self.assertLess(time.perf_counter() - started, self.LIMIT_SECONDS)


class StoredBeforeRedactionIsImpossibleTest(helpers.CompanionCase):
    """取込の経路で 保存前に必ず秘匿化され 平文が DB のどこにも残らないこと。"""

    SECRETS = ("dummyBearerValue0123456789", SK, GHP, AKIA, "dummy.person@example.invalid", "dummyApiKeyValue99",
               "ZHVtbXkga2V5IG1hdGVyaWFs", "ZHVtbXk6ZHVtbXk=", "dummyTokenValue12345", "eyJzdWIiOiJkdW1teSJ9")

    def dump_all_text(self) -> str:
        conn = self.db()
        parts = []
        for table in ("events", "quarantine", "ingest_stats", "sessions", "log_sources", "hints", "meta", "projects"):
            for row in conn.execute(f"SELECT * FROM {table}"):
                parts.append(" ".join(str(v) for v in tuple(row)))
        return "\n".join(parts)

    def test_secrets_fixture_leaves_no_plaintext_in_the_database(self):
        self.init()
        self.stage_claude("secrets.jsonl")
        self.ok("run")
        text = self.dump_all_text()
        for secret in self.SECRETS:
            self.assertNotIn(secret, text, secret)
        tags = TAG.findall(text)
        kinds = {kind for kind, _ in tags}
        self.assertTrue({"auth_header", "token", "email", "private_key", "secret_assignment", "jwt"} <= kinds, kinds)
        hits = self.scalar("SELECT SUM(redaction_hits) FROM events")
        self.assertGreaterEqual(hits, 10)

    def test_every_event_records_how_many_values_were_redacted(self):
        self.init()
        self.stage_claude("secrets.jsonl")
        self.ok("run")
        for row in self.q("SELECT safe_payload, redaction_hits FROM events"):
            self.assertEqual(len(TAG.findall(row["safe_payload"])), row["redaction_hits"])

    def test_secrets_after_literal_escapes_leave_no_plaintext_in_the_database(self):
        self.init()
        log = helpers.synth.ClaudeLog("escaped")
        secrets = (("Authorization: Bearer dummyBearerValue0123456789", "dummyBearerValue0123456789"), (SK, SK),
                   (GHP, GHP), ("password=hunter2hunter2", "hunter2hunter2"), (AKIA, AKIA), (JWT, JWT.split(".")[1]))
        for text, _ in secrets:                       # 規則ごとに別のメッセージ（1 つの規則が他を飲み込まないように）
            log.human("出力:\\n" + text)
        self.stage_claude(log.bytes())
        self.ok("run")
        dump = self.dump_all_text()
        for _, secret in secrets:
            self.assertNotIn(secret, dump, secret)
        rows = self.q("SELECT redaction_hits FROM events WHERE kind = 'user_message'")
        self.assertEqual([r["redaction_hits"] for r in rows], [1] * len(secrets))

    def test_redaction_happens_before_truncation(self):
        self.init(ingest={"max_body_bytes": 100})
        log = helpers.synth.ClaudeLog("trunc")
        log.human("x" * 84 + " " + SK)           # 切り詰め位置（100 バイト）の手前から秘密が始まる
        log.assistant_text("done", final=True)
        self.stage_claude(log.bytes())
        self.ok("run")
        text = self.payloads("user_message")[0]["text"]
        self.assertTrue(self.payloads("user_message")[0]["truncated"])
        # 先に切り詰めると sk-AAAAAAAAAAAA（16 文字未満で規則に当たらない断片）が残る
        self.assertNotIn("sk-", text)
        self.assertNotIn("AAAA", text)
        self.assertLessEqual(len(text.encode()), 100)

    def test_args_summary_is_redacted_then_cut_at_200_characters(self):
        self.init()
        log = helpers.synth.ClaudeLog("args")
        log.human("run it")
        log.tool_use("echo " + "z" * 150 + f" {SK} " + "q" * 200)
        log.assistant_text("done", final=True)
        self.stage_claude(log.bytes())
        self.ok("run")
        summary = self.payloads("tool_call")[0]["args_summary"]
        self.assertLessEqual(len(summary), 200)
        self.assertNotIn("sk-", summary)

    def test_event_with_too_many_detections_is_quarantined_without_its_text(self):
        self.init()
        log = helpers.synth.ClaudeLog("overflow")
        emails = " ".join(f"user{i}@example.invalid" for i in range(MAX_HITS_PER_EVENT + 5))
        log.human(emails)
        log.assistant_text("fine", final=True)
        self.stage_claude(log.bytes())
        self.ok("run")
        self.assertNotIn("user_message", self.event_kinds())                       # 保存しない
        self.assertEqual(self.event_kinds(), {"assistant_message": 1, "usage": 1})   # 同じ行の別のイベントは影響を受けない
        rows = self.q("SELECT reason, safe_meta, byte_start FROM quarantine WHERE reason = 'redaction_overflow'")
        self.assertEqual(len(rows), 1)
        meta = json.loads(rows[0]["safe_meta"])
        self.assertEqual(meta, {"kind": "user_message", "hits": MAX_HITS_PER_EVENT + 1})
        self.assertNotIn("example.invalid", self.dump_all_text())                  # 本文は保存しない
        self.assertIsNotNone(rows[0]["byte_start"])

    def test_exactly_the_limit_is_stored(self):
        self.init()
        log = helpers.synth.ClaudeLog("limit")
        log.human(" ".join(f"user{i}@example.invalid" for i in range(MAX_HITS_PER_EVENT)))
        self.stage_claude(log.bytes())
        self.ok("run")
        self.assertEqual(self.event_kinds(), {"user_message": 1})
        self.assertEqual(self.scalar("SELECT redaction_hits FROM events"), MAX_HITS_PER_EVENT)

    def test_redact_key_is_random_0600_and_not_in_the_database(self):
        self.init()
        key_path = self.home / "redact.key"
        self.assertEqual(oct(key_path.stat().st_mode & 0o777), "0o600")
        key = key_path.read_bytes()
        self.assertEqual(len(key), 32)
        self.assertNotEqual(key, b"\x00" * 32)
        before = key
        self.ok("init")   # 2 回目で作り直さない
        self.assertEqual(key_path.read_bytes(), before)
        self.assertNotIn(key, (self.home / "companion.sqlite3").read_bytes())


if __name__ == "__main__":
    unittest.main()
