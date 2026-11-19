"""AT-04 test_ingest_catchup：取込後に追記 → 再実行で回収（4 KiB 未満のファイルへの追記でも新しい世代にならない）と世代の判定。"""

import contextlib
import os
import random
import re
import shutil
import unittest
from unittest import mock

import helpers
from ai_companion import util
from helpers import synth


class CatchupTest(helpers.CompanionCase):
    def append(self, path, data: bytes) -> None:
        with open(path, "ab") as fh:
            fh.write(data)

    def generations(self):
        return [(r["generation"], r["committed_offset"]) for r in self.q("SELECT * FROM watermarks ORDER BY generation")]

    def test_append_to_a_file_under_4_KiB_is_collected_in_the_same_generation(self):
        self.init()
        path = self.stage_codex("codex_small.jsonl")
        self.assertLess(path.stat().st_size, 4096)
        self.ok("run")
        base = self.counts()
        self.append(path, helpers.read_fixture("codex_small_append.jsonl"))
        self.assertLess(path.stat().st_size, 8192)
        self.ok("ingest")
        after = self.counts()
        self.assertGreater(after["events"], base["events"])
        self.assertEqual(after["watermarks"], 1)                       # 新しい世代にならない
        self.assertEqual(self.generations(), [(1, path.stat().st_size)])
        self.assertEqual(self.scalar("SELECT COUNT(DISTINCT generation) FROM events"), 1)

    def test_events_after_the_append_equal_a_single_pass_over_the_whole_file(self):
        import json
        from ai_companion.adapters.codex import CodexAdapter
        from ai_companion.normalize.events import Line

        self.init()
        path = self.stage_codex("codex_small.jsonl")
        self.ok("run")
        self.append(path, helpers.read_fixture("codex_small_append.jsonl"))
        self.ok("ingest")
        incremental = {(r["kind"], r["byte_start"]) for r in self.q("SELECT kind, byte_start FROM events")}

        data = path.read_bytes()
        adapter = CodexAdapter()
        adapter.begin_batch()
        expected = set()
        for start, stop in helpers.line_offsets(data):
            out = adapter.convert(Line(start, stop, json.loads(data[start:stop - 1]), "ref"))
            expected.update((e.kind, start) for e in out.events)
        self.assertEqual(incremental, expected)

    def test_append_that_crosses_4_KiB_stays_in_the_same_generation(self):
        self.init()
        path = self.stage_claude("claude_basic.jsonl")
        self.assertLess(path.stat().st_size, 4096)
        self.ok("run")
        before = self.q("SELECT head_len, head_hash FROM watermarks")[0]
        self.assertEqual(before["head_len"], path.stat().st_size)
        self.append(path, helpers.read_fixture("claude_basic_append.jsonl"))
        self.assertGreater(path.stat().st_size, 4096)
        self.ok("ingest")
        self.assertEqual(self.generations(), [(1, path.stat().st_size)])
        after = self.q("SELECT head_len, head_hash FROM watermarks")[0]
        self.assertEqual(after["head_len"], 4096)                       # 4 KiB を超えたら先頭 4096 バイト
        self.assertEqual(after["head_hash"], util.sha256_hex(path.read_bytes()[:4096]))
        self.append(path, helpers.read_fixture("claude_basic_append.jsonl").replace(b"claude", b"claudf"))
        self.ok("ingest")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM watermarks"), 1)

    def test_each_append_is_collected_exactly_once(self):
        self.init()
        log = synth.ClaudeLog("grow")
        path = self.stage_claude(b"", session=synth.fake_uuid("claude:grow"))
        total = 0
        for turn in range(5):
            log.human(f"追記 {turn}")
            if turn == 0:
                path.write_bytes(log.bytes())
            else:
                self.append(path, synth.to_bytes(log.rows[-1:]))
            self.ok("run")
            total += 1
            self.assertEqual(self.scalar("SELECT COUNT(*) FROM events"), total)
            self.assertEqual(self.scalar("SELECT COUNT(*) FROM watermarks"), 1)
        self.ok("run")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM events"), total)

    def test_ingest_picks_up_new_lines_only_and_updates_the_offset(self):
        self.init()
        path = self.stage_claude("claude_basic.jsonl")
        self.ok("run")
        size1 = path.stat().st_size
        self.append(path, helpers.read_fixture("claude_basic_append.jsonl"))
        out = self.ok("ingest")
        self.assertIn(f"bytes={path.stat().st_size - size1}", out)
        starts = [r[0] for r in self.q("SELECT byte_start FROM events WHERE kind = 'user_message' ORDER BY byte_start")]
        self.assertEqual(len(starts), 2)
        self.assertGreaterEqual(starts[1], size1)

    def test_status_reports_unprocessed_bytes_until_the_append_is_collected(self):
        self.init()
        path = self.stage_claude("claude_basic.jsonl")
        self.ok("run")
        self.assertIn("未処理バイト数: 0", self.ok("status"))
        extra = helpers.read_fixture("claude_basic_append.jsonl")
        self.append(path, extra)
        self.assertIn(f"未処理バイト数: {len(extra)}", self.ok("status"))
        self.ok("ingest")
        self.assertIn("未処理バイト数: 0", self.ok("status"))


class GenerationJudgementTest(helpers.CompanionCase):
    def counts_by_generation(self):
        return {r["generation"]: r["n"] for r in self.q("SELECT generation, COUNT(*) AS n FROM events GROUP BY generation")}

    def test_changed_inode_is_a_new_generation_even_when_the_head_and_size_look_continuous(self):
        self.init()
        path = self.stage_claude("claude_basic.jsonl")
        self.ok("run")
        old = path.read_bytes()
        first = self.counts_by_generation()
        copy = path.with_name("copy.tmp")
        shutil.copyfile(path, copy)            # 元のファイルが在るうちに作る → 別の inode
        with open(copy, "ab") as fh:
            fh.write(helpers.read_fixture("claude_basic_append.jsonl"))
        old_ino = os.stat(path).st_ino
        os.replace(copy, path)
        self.assertNotEqual(os.stat(path).st_ino, old_ino)
        self.assertTrue(path.read_bytes().startswith(old))     # 先頭も 4 KiB 以内の内容も同じ サイズも増えている
        self.ok("ingest")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM watermarks"), 2)    # ino が変わった
        self.assertEqual(self.q("SELECT ino FROM watermarks WHERE generation = 2")[0][0], str(os.stat(path).st_ino))
        self.assertEqual(self.counts_by_generation()[1], first[1])             # 旧世代の行は残る
        gen1 = {(r["kind"], r["byte_start"]) for r in self.q("SELECT kind, byte_start FROM events WHERE generation = 1")}
        gen2 = {(r["kind"], r["byte_start"]) for r in self.q("SELECT kind, byte_start FROM events WHERE generation = 2")}
        self.assertLess(gen1, gen2)                                            # 世代 2 は先頭から読み 追記の分も含む

    def test_dev_alone_does_not_decide_the_generation(self):
        self.init()
        path = self.stage_claude("claude_basic.jsonl")
        self.ok("run")
        conn = self.db()
        conn.execute("UPDATE watermarks SET dev = 'some-other-device'")
        conn.commit()
        self.ok("ingest")
        with open(path, "ab") as fh:
            fh.write(helpers.read_fixture("claude_basic_append.jsonl"))
        self.ok("ingest")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM watermarks"), 1)    # dev は補助で 判定に使わない

    def test_head_change_is_a_new_generation(self):
        self.init()
        path = self.stage_codex("codex_basic.jsonl")                           # 4 KiB 以上
        self.ok("run")
        data = bytearray(path.read_bytes())
        data[10:14] = b"XXXX"                                                  # 先頭 4096 バイトの内容だけ変える（サイズ同じ）
        path.write_bytes(bytes(data))
        self.ok("ingest")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM watermarks"), 2)

    def test_change_after_the_first_4096_bytes_is_not_noticed(self):
        self.init()
        path = self.stage_codex("codex_basic.jsonl")
        self.ok("run")
        data = bytearray(path.read_bytes())
        data[5000:5004] = b"XXXX"                                              # 判定に使うのは先頭 head_len バイトと ino とサイズだけ
        path.write_bytes(bytes(data))
        self.ok("ingest")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM watermarks"), 1)

    def test_shrunk_file_is_a_new_generation(self):
        self.init()
        path = self.stage_claude("claude_correction_once.jsonl")
        self.ok("run")
        self.assertGreater(path.stat().st_size, 4096)
        with open(path, "r+b") as fh:
            fh.truncate(path.stat().st_size - 100)
        self.ok("ingest")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM watermarks"), 2)

    def test_unchanged_file_does_not_touch_the_database(self):
        self.init()
        self.stage_claude("claude_basic.jsonl")
        self.ok("run")
        before = self.q("SELECT updated_at FROM watermarks")[0][0]
        self.ok("ingest")
        self.assertEqual(self.q("SELECT updated_at FROM watermarks")[0][0], before)


class ChunkedAppendPropertyTest(helpers.CompanionCase):
    """ファイルを任意のバイト位置（文字・行の途中を含む）で刻んで追記し 毎回 run しても
    一度に取り込んだ結果と同じになる（書きかけ行を進めない・二重に取り込まない AT-03・04・05 の核）。"""

    SEED = 20260119

    @contextlib.contextmanager
    def fresh_home(self, label):
        home = self.root / label
        with mock.patch.dict(os.environ, {"AI_COMPANION_HOME": str(home)}):
            previous, self.home = self.home, home
            try:
                self.ok("init")
                self.write_config()
                yield
            finally:
                self.home = previous

    def snapshot(self):
        # 秘匿化のタグはホームごとの鍵（init が乱数で作る）で変わるため ハッシュ部分を除いて比べる
        events = sorted((r["kind"], r["byte_start"], r["byte_end"],
                         re.sub(r"(\[REDACTED:[a-z_]+:)[0-9a-f]{8}\]", r"\1HASH]", r["safe_payload"])) for r in self.q(
            "SELECT kind, byte_start, byte_end, safe_payload FROM events"))
        quarantine = sorted((r["reason"], r["byte_start"], r["byte_end"]) for r in self.q(
            "SELECT reason, byte_start, byte_end FROM quarantine WHERE byte_start IS NOT NULL"))
        return events, quarantine

    def check(self, name, stage, exact):
        data = helpers.read_fixture(name)
        rng = random.Random(self.SEED)
        with self.fresh_home("chunked"):
            path = stage(b"")
            position = 0
            while position < len(data):
                chunk = data[position:position + rng.choice([1, 2, 3, 7, 50, 200, 1000])]
                position += len(chunk)
                with open(path, "ab") as fh:
                    fh.write(chunk)
                self.ok("run")
            self.ok("run")
            chunked_events, chunked_quarantine = self.snapshot()
            self.assertEqual(self.scalar("SELECT COUNT(*) FROM watermarks"), 1)     # 刻んだだけでは新しい世代にならない
            self.assertEqual(self.q("SELECT committed_offset FROM watermarks")[0][0], len(data))
        with self.fresh_home("single"):
            stage(data)
            self.ok("run")
            single_events, single_quarantine = self.snapshot()
        self.assertGreater(len(single_events), 0)
        if exact:
            self.assertEqual(chunked_events, single_events)
        else:   # Codex の終了コードの対応づけはバッチの境界で変わるため 種類と位置だけを比べる
            self.assertEqual([e[:3] for e in chunked_events], [e[:3] for e in single_events])
        self.assertEqual(chunked_quarantine, single_quarantine)

    def claude(self, name):
        session = helpers.first_value(helpers.read_fixture(name), "sessionId")
        self.check(name, lambda content: self.stage_claude(content, session=session), exact=True)

    def codex(self, name, exact=False):
        session = helpers.first_value(helpers.read_fixture(name), "payload", "id")
        self.check(name, lambda content: self.stage_codex(content, session=session), exact=exact)

    def test_claude_correction_once(self):
        self.claude("claude_correction_once.jsonl")

    def test_claude_with_unknown_and_broken_lines(self):
        self.claude("claude_unknown_format.jsonl")

    def test_claude_secrets(self):
        self.claude("secrets.jsonl")

    def test_claude_interrupted_with_japanese_text(self):
        self.claude("claude_interrupted.jsonl")

    def test_codex_basic(self):
        self.codex("codex_basic.jsonl")

    def test_codex_multi_command(self):
        self.codex("codex_multi_command.jsonl")

    def test_codex_with_unknown_and_broken_lines(self):
        self.codex("unknown_format.jsonl")


class BacklogWindowTest(helpers.CompanionCase):
    def test_backlog_larger_than_max_read_bytes_is_caught_up_over_several_runs(self):
        self.init(ingest={"max_read_bytes": 2000, "max_line_bytes": 1500})
        path = self.stage_codex("codex_basic.jsonl")
        self.ok("discover")
        offsets = []
        for _ in range(20):
            self.ok("ingest")
            offsets.append(self.q("SELECT committed_offset FROM watermarks")[0][0])
            if offsets[-1] == path.stat().st_size:
                break
        self.assertEqual(offsets[-1], path.stat().st_size)
        self.assertGreater(len(offsets), 3)                                    # 1 回の取込で読む上限がある
        self.assertEqual(offsets, sorted(offsets))
        self.assertTrue(all(b - a <= 2000 for a, b in zip([0] + offsets, offsets)))
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM watermarks"), 1)
        self.assertEqual(self.event_kinds()["user_message"], 1)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM events"), 12)

    def test_max_bytes_option_overrides_the_configured_limit(self):
        self.init()
        path = self.stage_codex("codex_basic.jsonl")
        self.ok("discover")
        self.ok("ingest", "--max-bytes", "3000")
        offset = self.q("SELECT committed_offset FROM watermarks")[0][0]
        self.assertLessEqual(offset, 3000)
        self.assertGreater(offset, 0)
        self.ok("ingest")
        self.assertEqual(self.q("SELECT committed_offset FROM watermarks")[0][0], path.stat().st_size)

    def test_max_bytes_too_small_for_one_line_makes_no_progress_and_says_so(self):
        self.init()
        self.stage_codex("codex_basic.jsonl")
        self.ok("discover")
        out = self.ok("ingest", "--max-bytes", "10")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM events"), 0)
        self.assertEqual(self.q("SELECT committed_offset FROM watermarks")[0][0], 0)    # 位置は進まない
        self.assertIn("no_progress=1", out)
        out = self.ok("ingest", "--max-bytes", "10")
        self.assertIn("no_progress=1", out)
        self.ok("ingest")                                                                # 上限を戻せば進む
        self.assertGreater(self.scalar("SELECT COUNT(*) FROM events"), 0)

    def test_ingest_with_a_source_option_touches_only_that_source(self):
        self.init()
        codex = self.stage_codex("codex_small.jsonl")
        self.stage_claude("claude_basic.jsonl")
        self.ok("discover")
        self.ok("ingest", "--source", self.source_id(codex))
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM watermarks"), 1)
        self.assertEqual(self.q("SELECT source_id FROM watermarks")[0][0], self.source_id(codex))


if __name__ == "__main__":
    unittest.main()
