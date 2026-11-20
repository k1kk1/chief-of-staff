"""test_replay：parser_version を上げて replay すると旧 events は残り新 events が追加され watermarks.parser_version が更新される
quarantine(unknown_format) が解消する 同じ版の再実行は件数不変（詳細設計 §7.4・§7.5）。"""

import unittest
from unittest import mock

import helpers
from ai_companion import replay as replay_module
from ai_companion.adapters import codex as codex_module
from ai_companion.adapters.base import LineBuilder
from ai_companion.adapters.codex import CodexAdapter
from ai_companion.normalize import redact
from helpers import synth

RV = redact.REDACTION_VERSION                       # 秘匿化の版（parser_version に含まれる）
OLD = f"codex-1+r{RV}"
NEW = f"codex-2+r{RV}"


def bump(version: str = "codex-2"):
    return mock.patch.object(codex_module, "PARSER_VERSION", version)


class ReplayBase(helpers.CompanionCase):
    def setUp(self):
        super().setUp()
        self.init()

    def source_id_of(self, path):
        return self.source_id(path)

    def versions(self):
        return {r["parser_version"]: r["n"] for r in self.q(
            "SELECT parser_version, COUNT(*) AS n FROM events GROUP BY parser_version")}

    def stats(self, version):
        return {r["name"]: r["count"] for r in self.q(
            "SELECT name, count FROM ingest_stats WHERE parser_version = ?", version)}

    def watermark(self, generation=1):
        return self.q("SELECT * FROM watermarks WHERE generation = ?", generation)[0]


class ParserVersionBumpTest(ReplayBase):
    def setUp(self):
        super().setUp()
        self.path = self.stage_codex("codex_basic.jsonl")
        self.ok("run")
        self.sid = self.source_id(self.path)
        self.baseline_events = [tuple(r) for r in self.q("SELECT * FROM events ORDER BY event_id")]
        self.baseline_stats = self.stats(OLD)
        self.baseline_wm = tuple(self.watermark())

    def test_ingest_does_not_process_a_generation_with_an_old_parser_version(self):
        with bump():
            with open(self.path, "ab") as fh:
                fh.write(helpers.read_fixture("codex_small_append.jsonl"))
            out = self.ok("ingest")
            self.assertIn("stale=1", out)
            self.assertEqual(self.versions(), {OLD: len(self.baseline_events)})        # 何も追加されない
            self.assertIn("再取込が要る世代（parser_version が現行と異なる）: 1", self.ok("status"))

    def test_replay_keeps_the_old_events_adds_new_ones_and_updates_the_watermark(self):
        with bump():
            out = self.ok("replay", "--source", self.sid)
            self.assertIn("generations_reingested=1", out)
            n = len(self.baseline_events)
            self.assertEqual(self.versions(), {OLD: n, NEW: n})                         # 旧い events は残り 新しい events が加わる
            old_now = [tuple(r) for r in self.q("SELECT * FROM events WHERE parser_version = ? ORDER BY event_id", OLD)]
            self.assertEqual(old_now, self.baseline_events)                              # 変更も削除もしない（不変）
            wm = self.watermark()
            self.assertEqual(wm["parser_version"], NEW)
            self.assertEqual((wm["generation"], wm["committed_offset"], wm["head_len"], wm["head_hash"], wm["ino"]),
                             (self.baseline_wm[1], self.baseline_wm[6], self.baseline_wm[4], self.baseline_wm[5],
                              self.baseline_wm[2]))                                      # 位置と世代は進めない
            self.assertEqual(self.stats(NEW), self.baseline_stats)                       # 件数も新しい版で数え直す
            self.assertEqual(self.stats(OLD), self.baseline_stats)
            # 同じ内容のイベントが別の event_id で追加される（event_id に parser_version が入る）
            key = lambda r: (r["kind"], r["byte_start"], r["safe_payload"])  # noqa: E731
            old_keys = sorted(key(r) for r in self.q("SELECT * FROM events WHERE parser_version = ?", OLD))
            new_keys = sorted(key(r) for r in self.q("SELECT * FROM events WHERE parser_version = ?", NEW))
            self.assertEqual(old_keys, new_keys)

    def test_status_counts_only_the_current_parser_version(self):
        with bump():
            self.ok("replay", "--source", self.sid)
            status = self.ok("status")
            n = len(self.baseline_events)
            self.assertIn(f"イベント: {n}（", status)              # 旧版を足さない（2n にならない）
            self.assertIn("再取込が要る世代（parser_version が現行と異なる）: 0", status)
            self.assertIn(f"保存しなかった件数: {sum(self.baseline_stats.values())}", status)

    def test_replay_again_with_the_same_version_changes_nothing(self):
        with bump():
            self.ok("replay", "--source", self.sid)
            before = (self.counts(), self.versions(), tuple(self.watermark()))
            out = self.ok("replay", "--source", self.sid)
            self.assertIn("generations_reingested=0", out)
            self.assertIn("events_added=0", out)
            self.assertEqual((self.counts(), self.versions(), tuple(self.watermark())), before)

    def test_replay_with_the_current_version_changes_nothing(self):
        before = self.counts()
        out = self.ok("replay", "--source", self.sid)
        self.assertIn("generations_reingested=0", out)
        self.assertEqual(self.counts(), before)

    def test_run_reingests_the_stale_generation_before_ingesting_new_lines(self):
        with bump():
            with open(self.path, "ab") as fh:
                fh.write(helpers.read_fixture("codex_small_append.jsonl"))
            out = self.ok("run")
            self.assertIn("reingest:", out)
            versions = self.versions()
            self.assertEqual(versions[OLD], len(self.baseline_events))
            self.assertGreater(versions[NEW], len(self.baseline_events))              # 再取込 + 追記の分
            self.assertEqual(self.watermark()["parser_version"], NEW)
            self.assertEqual(self.watermark()["committed_offset"], self.path.stat().st_size)
            self.ok("run")
            self.assertEqual(self.versions(), versions)

    def test_changing_the_redaction_rules_version_makes_the_generation_stale(self):
        bumped = str(int(RV) + 1)
        with mock.patch.object(redact, "REDACTION_VERSION", bumped):
            self.assertIn("再取込が要る世代（parser_version が現行と異なる）: 1", self.ok("status"))
            self.ok("run")
            self.assertEqual(self.versions().get(f"codex-1+r{bumped}"), len(self.baseline_events))
            self.assertEqual(self.watermark()["parser_version"], f"codex-1+r{bumped}")

    def test_reingest_is_one_transaction_and_a_failure_leaves_everything_unchanged(self):
        # 窓を小さくして複数回に分けて読む（途中で失敗させる）
        self.write_config(ingest={"max_read_bytes": 2000, "max_line_bytes": 1500})
        before = (self.counts(), self.versions(), tuple(self.watermark()), self.stats(NEW))
        calls = {"n": 0}
        real = replay_module.convert_lines

        def flaky(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 2:
                raise RuntimeError("途中で失敗")
            return real(*args, **kwargs)

        with bump(), mock.patch.object(replay_module, "convert_lines", side_effect=flaky):
            code, _, err = self.cli("replay", "--source", self.sid)
            self.assertEqual(code, 1, err)
            self.assertEqual(calls["n"], 2)
            self.assertEqual((self.counts(), self.versions(), tuple(self.watermark()), self.stats(NEW)), before)
        with bump():
            self.ok("replay", "--source", self.sid)                                    # やり直すと一度だけ数える
            self.assertEqual(self.stats(NEW), self.baseline_stats)                      # 二重加算にならない
            self.assertEqual(self.versions()[NEW], len(self.baseline_events))

    def test_going_back_to_the_old_version_and_replaying_does_not_double_the_stats(self):
        with bump():
            self.ok("replay", "--source", self.sid)
        self.assertEqual(self.watermark()["parser_version"], NEW)
        # コードを元に戻す（旧版の events と件数が残っている状態で 旧版の再取込になる）
        out = self.ok("replay", "--source", self.sid)
        self.assertIn("generations_reingested=1", out)
        self.assertEqual(self.watermark()["parser_version"], OLD)
        self.assertEqual(self.stats(OLD), self.baseline_stats)            # 数え直すので二重にならない
        self.assertEqual(self.stats(NEW), self.baseline_stats)
        self.assertEqual(self.versions(), {OLD: len(self.baseline_events), NEW: len(self.baseline_events)})   # events も増えない

    def test_unknown_source_is_a_configuration_error(self):
        code, _, err = self.cli("replay", "--source", "src:does-not-exist")
        self.assertEqual(code, 2)
        self.assertIn("src:does-not-exist", err)

    def test_replay_requires_a_source(self):
        code, _, _ = self.cli("replay")
        self.assertEqual(code, 2)


class QuarantineReevaluationTest(ReplayBase):
    def test_unknown_format_is_resolved_when_the_new_parser_understands_the_record(self):
        path = self.stage_codex("unknown_format.jsonl")
        self.ok("run")
        sid = self.source_id(path)
        rows = self.q("SELECT reason FROM quarantine WHERE resolved_at IS NULL ORDER BY byte_start")
        self.assertEqual([r[0] for r in rows], ["unknown_format", "parse_error", "unknown_format"])
        base_events = self.scalar("SELECT COUNT(*) FROM events")
        real_convert = CodexAdapter.convert

        def convert(adapter, line):
            record = line.record
            if isinstance(record, dict) and record.get("type") == "future_record_kind":
                b = LineBuilder()
                b.event("error", None, {"cwd": None, "sidechain": False, "uuid": None, "turn_id": None,
                                        "text": "now understood"}, type_name="future_record_kind")
                return b.out
            return real_convert(adapter, line)

        with bump(), mock.patch.object(CodexAdapter, "convert", convert):
            out = self.ok("replay", "--source", sid)
            self.assertIn("quarantine_checked=3", out)
            self.assertIn("quarantine_resolved=1", out)
            resolved = self.q("SELECT safe_meta, resolved_at FROM quarantine WHERE resolved_at IS NOT NULL")
            self.assertEqual(len(resolved), 1)
            self.assertIn("future_record_kind", resolved[0]["safe_meta"])               # 未知の種別の項目が解消
            open_reasons = [r[0] for r in self.q(
                "SELECT reason FROM quarantine WHERE resolved_at IS NULL ORDER BY byte_start")]
            self.assertEqual(open_reasons, ["parse_error", "unknown_format"])           # 同じ理由のままの項目は未解消
            self.assertEqual(self.scalar("SELECT COUNT(*) FROM events WHERE kind = 'error'"), 1)
            self.assertEqual(self.scalar("SELECT COUNT(*) FROM events WHERE parser_version = ?", NEW), base_events + 1)
            self.assertEqual(self.scalar("SELECT COUNT(*) FROM events WHERE parser_version = ?", OLD), base_events)
            self.assertIn("隔離（未解消）: 2", self.ok("status"))
            before = self.counts()
            self.ok("replay", "--source", sid)                                           # 同じ版の再実行は件数不変
            self.assertEqual(self.counts(), before)

    def test_run_also_resolves_quarantine_items_the_new_parser_no_longer_produces(self):
        path = self.stage_codex("unknown_format.jsonl")
        self.ok("run")
        real_convert = CodexAdapter.convert

        def convert(adapter, line):
            record = line.record
            if isinstance(record, dict) and record.get("type") == "future_record_kind":
                out = LineBuilder()
                out.count("future_record_kind")
                return out.out
            return real_convert(adapter, line)

        with bump(), mock.patch.object(CodexAdapter, "convert", convert):
            self.ok("run")
            self.assertEqual(self.scalar("SELECT COUNT(*) FROM quarantine WHERE resolved_at IS NULL"), 2)
            self.assertEqual(self.scalar("SELECT COUNT(*) FROM quarantine WHERE resolved_at IS NOT NULL"), 1)
            self.assertEqual(self.stats(NEW).get("future_record_kind"), 1)
        self.assertGreater(path.stat().st_size, 0)

    def test_oversize_is_resolved_after_raising_the_limit_without_a_parser_change(self):
        self.write_config(ingest={"max_line_bytes": 1000, "max_read_bytes": 8192})
        log = synth.ClaudeLog("os")
        log.human("前の行")
        log.human("長い行 " + "z" * 2000)
        log.human("後の行")
        path = self.stage_claude(log.bytes())
        self.ok("run")
        sid = self.source_id(path)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM events"), 2)
        self.assertEqual(self.q("SELECT reason FROM quarantine")[0][0], "oversize")
        stats_before = self.scalar("SELECT COALESCE(SUM(count), 0) FROM ingest_stats")

        out = self.ok("replay", "--source", sid)                                         # 上限が同じ → 未解消
        self.assertIn("quarantine_resolved=0", out)
        self.write_config(ingest={"max_line_bytes": 100000, "max_read_bytes": 100000})
        out = self.ok("replay", "--source", sid)
        self.assertIn("quarantine_resolved=1", out)
        self.assertIn("generations_reingested=0", out)                                    # parser_version は同じ
        self.assertIsNotNone(self.q("SELECT resolved_at FROM quarantine")[0][0])
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM events"), 3)
        long_event = [p for p in self.payloads("user_message") if p["text"].startswith("長い行")]
        self.assertEqual(len(long_event), 1)
        self.assertEqual(self.q("SELECT committed_offset FROM watermarks")[0][0], path.stat().st_size)   # 位置は進めない
        self.assertEqual(self.scalar("SELECT COALESCE(SUM(count), 0) FROM ingest_stats"), stats_before)
        before = self.counts()
        self.ok("replay", "--source", sid)
        self.assertEqual(self.counts(), before)

    def test_redaction_overflow_stays_unresolved_with_the_same_rules(self):
        log = synth.ClaudeLog("ro")
        log.human(" ".join(f"u{i}@example.invalid" for i in range(30)))
        path = self.stage_claude(log.bytes())
        self.ok("run")
        out = self.ok("replay", "--source", self.source_id(path))
        self.assertIn("quarantine_checked=1", out)
        self.assertIn("quarantine_resolved=0", out)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM events WHERE kind = 'user_message'"), 0)

    def test_parse_error_stays_unresolved(self):
        path = self.stage_claude("claude_unknown_format.jsonl")
        self.ok("run")
        out = self.ok("replay", "--source", self.source_id(path))
        self.assertIn("quarantine_resolved=0", out)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM quarantine WHERE resolved_at IS NULL"), 3)


class RotatedGenerationsTest(ReplayBase):
    def test_generations_whose_raw_log_is_gone_are_skipped(self):
        module = __import__("ai_companion.adapters.claude_code", fromlist=["x"])
        with mock.patch.object(module, "PARSER_VERSION", "claude_code-1"):
            path = self.stage_claude("rotated/gen1.jsonl", session=synth.fake_uuid("claude:rotated"))
            self.ok("run")
            path.write_bytes(helpers.read_fixture("rotated/gen2.jsonl"))
            self.ok("run")
        sid = self.source_id(path)
        gen1_before = [tuple(r) for r in self.q("SELECT * FROM events WHERE generation = 1 ORDER BY event_id")]
        out = self.ok("replay", "--source", sid)   # 現行 claude_code-2 で旧版世代を再処理
        self.assertIn("generations_reingested=1", out)       # 現存する世代 2 だけ
        self.assertIn("generations_skipped=1", out)           # 世代 1 の生ログは無い
        self.assertEqual([tuple(r) for r in self.q("SELECT * FROM events WHERE generation = 1 AND parser_version LIKE 'claude_code-1%' ORDER BY event_id")],
                         gen1_before)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM events WHERE generation = 1 AND parser_version LIKE 'claude_code-2%'"), 0)
        self.assertEqual({r["generation"]: r["parser_version"] for r in self.q("SELECT * FROM watermarks")},
                         {1: f"claude_code-1+r{RV}", 2: f"claude_code-2+r{RV}"})
        self.assertIn("再取込が要る世代（parser_version が現行と異なる）: 0", self.ok("status"))   # 最新の世代だけを数える

    def test_from_generation_limits_the_reprocessing(self):
        module = __import__("ai_companion.adapters.claude_code", fromlist=["x"])
        with mock.patch.object(module, "PARSER_VERSION", "claude_code-1"):
            path = self.stage_claude("rotated/gen1.jsonl", session=synth.fake_uuid("claude:rotated"))
            self.ok("run")
            path.write_bytes(helpers.read_fixture("rotated/gen2.jsonl"))
            self.ok("run")
        sid = self.source_id(path)
        out = self.ok("replay", "--source", sid, "--from-generation", "3")
        self.assertIn("generations_reingested=0", out)
        out = self.ok("replay", "--source", sid, "--from-generation", "2")
        self.assertIn("generations_reingested=1", out)
        self.assertEqual(self.watermark(generation=2)["parser_version"], f"claude_code-2+r{RV}")
        code, _, _ = self.cli("replay", "--source", sid, "--from-generation", "0")
        self.assertEqual(code, 2)


class ReplayLeavesEventsAloneTest(ReplayBase):
    def test_events_are_never_updated_or_deleted(self):
        module = __import__("ai_companion.adapters.claude_code", fromlist=["x"])
        with mock.patch.object(module, "PARSER_VERSION", "claude_code-1"):
            path = self.stage_claude("claude_basic.jsonl")
            self.ok("run")
        before = {r["event_id"]: tuple(r) for r in self.db().execute("SELECT * FROM events")}
        self.ok("replay", "--source", self.source_id(path))
        after = {r["event_id"]: tuple(r) for r in self.db().execute("SELECT * FROM events")}
        for event_id, row in before.items():
            self.assertEqual(after[event_id], row)
        self.assertGreater(len(after), len(before))


if __name__ == "__main__":
    unittest.main()
