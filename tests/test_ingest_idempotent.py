"""AT-03 test_ingest_idempotent：3 回取込でイベント数が不変（4 KiB 未満のファイルを含む）。"""

import json
import re
import unittest

import helpers
from ai_companion import util
from ai_companion.normalize import redact
from helpers import synth

CODEX_FIXTURES = ("codex_basic.jsonl", "codex_small.jsonl", "codex_fix_after_error.jsonl", "codex_multi_command.jsonl",
                  "codex_interrupted.jsonl", "unknown_format.jsonl")
CLAUDE_FIXTURES = ("claude_basic.jsonl", "claude_correction_once.jsonl", "claude_cwd_change.jsonl",
                   "claude_interrupted.jsonl", "claude_unknown_format.jsonl", "secrets.jsonl", "rotated/gen1.jsonl")


class ThreeIngestsTest(helpers.CompanionCase):
    def stage_all(self):
        paths = []
        for index, name in enumerate(CODEX_FIXTURES):
            paths.append(self.stage_codex(name, date=f"2026/01/{index + 1:02d}", session=synth.fake_uuid(f"idem-codex-{index}")))
        for index, name in enumerate(CLAUDE_FIXTURES):
            # 同じ session の fixture を複数置くため sessionId を分ける
            data = helpers.read_fixture(name)
            original = helpers.first_value(data, "sessionId")
            fake = synth.fake_uuid(f"idem-claude-{index}")
            paths.append(self.stage_claude(data.replace(original.encode(), fake.encode()), cwd=helpers.PROJECT_A, session=fake))
        return paths

    def test_three_ingests_leave_events_quarantine_and_stats_unchanged(self):
        self.init({"proj-a": [helpers.PROJECT_A, helpers.PROJECT_B, "/home/user"]})
        self.stage_all()
        self.ok("discover")
        self.ok("ingest")
        first = self.counts()
        self.assertGreater(first["events"], 50)
        self.assertGreater(first["quarantine"], 0)
        self.assertGreater(first["ingest_stats"], 0)
        for _ in range(2):
            self.ok("ingest")
            self.assertEqual(self.counts(), first)

    def test_three_runs_leave_every_table_unchanged(self):
        self.init({"proj-a": [helpers.PROJECT_A, helpers.PROJECT_B, "/home/user"]})
        self.stage_all()
        self.ok("run")
        snapshot = self.dump()
        for _ in range(2):
            self.ok("run")
            self.assertEqual(self.dump(), snapshot)

    def dump(self):
        conn = self.db()
        out = {}
        for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"):
            out[name] = [tuple(r) for r in conn.execute(f"SELECT * FROM {name} ORDER BY 1, 2").fetchall()]
        return out

    def test_small_file_under_4_KiB_is_idempotent_and_hashes_the_whole_committed_part(self):
        self.init()
        small = self.stage_codex("codex_small.jsonl")
        self.assertLess(small.stat().st_size, 4096)
        for _ in range(3):
            self.ok("run")
        wm = self.q("SELECT * FROM watermarks")
        self.assertEqual(len(wm), 1)
        self.assertEqual(wm[0]["committed_offset"], small.stat().st_size)
        self.assertEqual(wm[0]["head_len"], small.stat().st_size)             # head_len = min(4096, committed_offset)
        self.assertEqual(wm[0]["head_hash"], util.sha256_hex(small.read_bytes()))
        self.assertEqual(wm[0]["generation"], 1)
        self.assertEqual(wm[0]["ino"], str(small.stat().st_ino))
        self.assertEqual(wm[0]["dev"], str(small.stat().st_dev))

    def test_large_file_hashes_only_the_first_4096_bytes(self):
        self.init()
        big = self.stage_codex("codex_basic.jsonl")
        self.assertGreater(big.stat().st_size, 4096)
        self.ok("run")
        wm = self.q("SELECT * FROM watermarks")[0]
        self.assertEqual((wm["head_len"], wm["committed_offset"]), (4096, big.stat().st_size))
        self.assertEqual(wm["head_hash"], util.sha256_hex(big.read_bytes()[:4096]))

    def test_event_ids_follow_the_documented_form_and_are_unique(self):
        self.init()
        self.stage_codex("codex_basic.jsonl")
        self.stage_claude("claude_basic.jsonl")
        self.ok("run")
        rows = self.q("SELECT * FROM events")
        ids = [r["event_id"] for r in rows]
        self.assertEqual(len(ids), len(set(ids)))
        for row in rows:
            self.assertRegex(row["event_id"], r"^evt:[0-9a-f]{24}$")
        # 1 行から複数のイベントを作る場合は ordinal が違う（同じバイト範囲で別の event_id）
        by_range = {}
        for row in rows:
            by_range.setdefault((row["source_id"], row["byte_start"], row["byte_end"]), []).append(row["event_id"])
        multi = [v for v in by_range.values() if len(v) > 1]
        self.assertTrue(multi)
        pv = rows[0]["parser_version"]
        sample = self.q("SELECT * FROM events WHERE kind = 'user_message' LIMIT 1")[0]
        self.assertEqual(sample["event_id"], util.make_event_id(
            sample["source_id"], sample["generation"], sample["byte_start"], sample["byte_end"],
            sample["parser_version"], 0))
        self.assertTrue(pv.endswith("+r" + redact.REDACTION_VERSION))

    def test_every_event_keeps_a_reference_to_the_raw_log_range(self):
        self.init()
        codex = self.stage_codex("codex_basic.jsonl")
        claude = self.stage_claude("claude_basic.jsonl")
        self.ok("run")
        files = {self.source_id(p): p.read_bytes() for p in (codex, claude)}
        for row in self.q("SELECT * FROM events"):
            data = files[row["source_id"]]
            self.assertTrue(0 <= row["byte_start"] < row["byte_end"] <= len(data))
            self.assertEqual(data[row["byte_end"] - 1:row["byte_end"]], b"\n")
            json.loads(data[row["byte_start"]:row["byte_end"] - 1])                 # 完全な 1 行
        for payload in self.payloads("tool_result"):
            match = re.match(r"^(src:[0-9a-f]{16})#(\d+):(\d+)-(\d+)$", payload["ref"])
            self.assertIsNotNone(match, payload["ref"])
            source_id, generation, start, end = match.group(1), int(match.group(2)), int(match.group(3)), int(match.group(4))
            line = json.loads(files[source_id][start:end - 1])
            self.assertIn(payload["call_id"], json.dumps(line))                      # ref が指す行に call_id がある

    def test_row_values_have_the_documented_formats(self):
        self.init()
        self.stage_codex("codex_basic.jsonl")
        self.stage_claude("claude_basic.jsonl")
        self.ok("run")
        for row in self.q("SELECT * FROM events"):
            self.assertEqual(row["schema_version"], "1")
            self.assertRegex(row["parser_version"],
                             r"^(?:codex-1|claude_code-2)\+r%s$" % re.escape(redact.REDACTION_VERSION))
            self.assertEqual(row["generation"], 1)
            if row["occurred_at"] is not None:
                self.assertRegex(row["occurred_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$")
            self.assertIsInstance(json.loads(row["safe_payload"]), dict)
            self.assertEqual(row["redaction_hits"], 0)
        # Claude Code の一部のレコードには timestamp が無い：occurred_at は NULL を許す（permission-mode などは保存しない）
        self.assertTrue(all(r[0] is not None for r in self.q("SELECT occurred_at FROM events WHERE kind != 'usage'")))

    def test_codex_and_claude_code_events_share_one_schema(self):
        self.init()
        self.stage_codex("codex_basic.jsonl")
        self.stage_claude("claude_basic.jsonl")
        self.ok("run")
        shared = ("user_message", "assistant_message", "tool_call", "tool_result", "turn_end", "usage")
        for kind in shared:
            keys = {}
            for agent in ("codex", "claude_code"):
                rows = self.q("SELECT e.safe_payload FROM events e JOIN sessions s ON s.session_id = e.session_id"
                              " WHERE e.kind = ? AND s.agent_kind = ?", kind, agent)
                self.assertTrue(rows, f"{agent}:{kind}")
                keys[agent] = set(json.loads(rows[0]["safe_payload"]))
            from ai_companion.normalize.events import COMMON_KEYS, REQUIRED_KEYS
            for agent in keys:
                self.assertTrue(set(COMMON_KEYS + REQUIRED_KEYS[kind]) <= keys[agent], f"{agent}:{kind}")

    def test_blank_lines_are_skipped_without_events_or_quarantine(self):
        self.init()
        log = synth.ClaudeLog("blank")
        log.human("一行目")
        log.human("二行目")
        first, second = (synth.dumps(r) for r in log.rows)
        path = self.stage_claude((first + "\n\n   \n" + second + "\n").encode())
        self.ok("run")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM events"), 2)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM quarantine"), 0)
        self.assertEqual(self.q("SELECT committed_offset FROM watermarks")[0][0], path.stat().st_size)

    def test_zero_byte_file_is_registered_with_an_offset_of_zero(self):
        self.init()
        log = synth.ClaudeLog("emptyfile")
        log.human("あとで書かれる")
        path = self.stage_claude(b"", session=synth.fake_uuid("claude:emptyfile"))
        self.ok("discover")                                # cwd のレコードが無い → 隔離
        self.assertEqual(self.q("SELECT availability FROM log_sources")[0][0], "quarantined")
        path.write_bytes(log.bytes())
        self.ok("run")                                      # レコードが現れたら解決して取り込む
        self.assertEqual(self.q("SELECT availability FROM log_sources")[0][0], "active")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM events"), 1)
        self.assertIsNotNone(self.q("SELECT resolved_at FROM quarantine WHERE reason = 'unresolved_project'")[0][0])


class InterruptedPipelineTest(helpers.CompanionCase):
    def reasons(self):
        by_agent = {}
        for row in self.q("SELECT s.agent_kind AS agent, e.safe_payload AS p FROM events e"
                          " JOIN sessions s ON s.session_id = e.session_id WHERE e.kind = 'turn_end' ORDER BY e.byte_start"):
            by_agent.setdefault(row["agent"], []).append(json.loads(row["p"])["reason"])
        return by_agent

    def test_both_agents_give_turn_end_interrupted(self):
        self.init()
        self.stage_codex("codex_interrupted.jsonl")
        self.stage_claude("claude_interrupted.jsonl")
        self.ok("run")
        self.assertEqual(self.reasons(), {"codex": ["interrupted"], "claude_code": ["interrupted", "interrupted"]})
        codex_kinds = {r[0] for r in self.q("SELECT e.kind FROM events e JOIN sessions s ON s.session_id = e.session_id"
                                            " WHERE s.agent_kind = 'codex'")}
        self.assertIn("turn_start", codex_kinds)       # turn_start の後に task_complete は無く turn_end は interrupted だけ


if __name__ == "__main__":
    unittest.main()
