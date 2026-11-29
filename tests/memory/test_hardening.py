"""AIDD-007：P1 の堅牢化（m-1〜m-8）の回帰試験。"""

import argparse
import json
import os
import unittest
from unittest import mock

import helpers
from cos_memory import cli, ingest, util
from cos_memory.adapters import claude_code, get_adapter
from cos_memory.cli import sanitize_hint_detail
from cos_memory.normalize.events import Line
from cos_memory.normalize.redact import Redactor
from cos_memory.trigger import reconcile
from helpers import PROJECT_A, PROJECT_B

UUID1 = "11111111-1111-4111-8111-111111111111"
UUID2 = "22222222-2222-4222-8222-222222222222"


def claude_line(**kw) -> bytes:
    rec = {"type": "user", "sessionId": UUID1, "cwd": PROJECT_A, "timestamp": "2026-01-01T00:00:00.000Z",
           "version": "2.1.0", "origin": {"kind": "human"}, "message": {"role": "user", "content": "こんにちは"}}
    rec.update(kw)
    return (json.dumps(rec) + "\n").encode()


class OutOfConfigProjectTest(helpers.CompanionCase):
    """m-1・m-2。"""

    def setUp(self):
        super().setUp()
        self.init({"proj-a": [PROJECT_A]})
        self.path = self.stage_claude(claude_line(), session=UUID1)

    def append(self):
        with open(self.path, "ab") as fh:
            fh.write(claude_line(message={"role": "user", "content": "追記"}))

    def test_m1_standalone_ingest_skips_a_project_removed_from_the_config(self):
        self.ok("run")
        before = self.scalar("SELECT COUNT(*) FROM events")
        self.write_config({"proj-b": [PROJECT_B]})
        self.append()
        self.ok("ingest")                                  # discover を挟まない単独の ingest
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM events"), before)

    def test_m2_narrowed_paths_quarantine_the_session_on_discover(self):
        self.ok("run")
        before = self.scalar("SELECT COUNT(*) FROM events")
        self.write_config({"proj-a": [PROJECT_A + "/sub"]})      # id は残るが cwd は許可外
        out = self.ok("discover")
        self.assertIn("unresolved=1", out)
        self.assertEqual(self.q("SELECT availability FROM log_sources")[0][0], "quarantined")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM quarantine WHERE reason = 'unresolved_project'"), 1)
        self.append()
        self.ok("run")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM events"), before)

    def test_m2_renamed_project_reattaches_the_session_to_the_new_id(self):
        self.ok("run")
        self.write_config({"proj-z": [PROJECT_A]})
        self.ok("discover")
        self.assertEqual(self.q("SELECT project_id FROM sessions")[0][0], "proj-z")
        self.assertEqual(self.q("SELECT availability FROM log_sources")[0][0], "active")
        self.append()
        self.ok("ingest")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM events WHERE kind = 'user_message'"), 2)


class PoisonedInputTest(helpers.CompanionCase):
    """m-3・m-4。"""

    def test_m3_poisoned_values_do_not_stop_discover_or_ingest(self):
        self.init()
        bad_claude = claude_line(sessionId="\ud800bad", cwd="file://[", timestamp="0001-01-01T00:00:00+14:00")
        good = claude_line(sessionId=UUID2)
        self.stage_claude(bad_claude + good, session=UUID2)
        codex = (json.dumps({"timestamp": "2026-01-01T00:00:00.000Z", "type": "event_msg",
                             "payload": {"type": ["x"], "cwd": PROJECT_A}}) + "\n").encode()
        meta = (json.dumps({"type": "session_meta", "payload": {"id": UUID1, "cwd": PROJECT_A}}) + "\n").encode()
        self.stage_codex(meta + codex, session=UUID1)
        self.ok("run")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM sessions"), 2)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM events WHERE kind = 'user_message'"), 2)

    def test_m3_convert_lines_isolates_a_raising_line_with_the_exception_type_only(self):
        adapter = get_adapter("codex")
        raw = ingest.RawLine(0, 5, b'{"a":1}', 7)
        with mock.patch.object(type(adapter), "convert", side_effect=TypeError("secret-body")):
            out = ingest.convert_lines(
                [raw], adapter=adapter, source_id="s", session_id="x", generation=1, parser_version="p",
                redactor=Redactor(b"k" * 32), ingest_cfg=mock.Mock())
        self.assertEqual([(q.reason, json.loads(q.safe_meta)) for q in out.quarantines],
                         [("unknown_format", {"type": "TypeError"})])

    def test_m3_util_survives_overflow_and_bad_uris(self):
        self.assertIsNone(util.to_utc_iso("0001-01-01T00:00:00+14:00"))
        self.assertIsNone(util.normalize_cwd("file://["))
        self.assertEqual(util.strip_file_uri("file://["), "file://[")
        self.assertIsNone(util.normalize_cwd("/a/\ud800"))

    def _two_sources(self):
        self.init()
        good = self.stage_claude(claude_line(sessionId=UUID1), session=UUID1)
        bad = self.stage_claude(claude_line(sessionId=UUID2), session=UUID2)
        return good, bad

    def test_m3_one_failing_source_is_counted_and_the_others_continue(self):
        _, bad = self._two_sources()
        real = reconcile.scan_source

        def flaky(cfg, adapter, task, lookup):
            if task.path == str(bad):
                raise RuntimeError("boom")
            return real(cfg, adapter, task, lookup)

        with mock.patch.object(reconcile, "scan_source", side_effect=flaky):
            code, out, _ = self.cli("discover")
        self.assertEqual(code, 1)
        self.assertIn("resolved=1", out)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM sessions"), 1)

    def test_m4_projects_hash_is_not_updated_when_a_scan_failed(self):
        _, bad = self._two_sources()
        with mock.patch.object(reconcile, "scan_source", side_effect=RuntimeError("boom")):
            self.assertEqual(self.cli("discover")[0], 1)
        self.assertIsNone(self.scalar("SELECT value FROM meta WHERE key = 'projects_hash'"))
        self.ok("discover")
        self.assertIsNotNone(self.scalar("SELECT value FROM meta WHERE key = 'projects_hash'"))


class WrapperTagTest(unittest.TestCase):
    """m-5。"""

    def convert(self, content):
        rec = json.loads(claude_line(message={"role": "user", "content": content}))
        return get_adapter("claude_code").convert(Line(0, 1, rec, "ref"))

    def kinds(self, content):
        return [e.kind for e in self.convert(content).events]

    def test_m5_unknown_tag_start_is_a_human_message(self):
        self.assertEqual(self.kinds("<foo>これは人の発話</foo>"), ["user_message"])
        self.assertEqual(self.kinds("<T> を使う型の質問"), ["user_message"])

    def test_m5_known_wrapper_tag_is_not_human(self):
        self.assertEqual(self.kinds("<local-command-stdout>x</local-command-stdout>"), [])
        self.assertEqual(self.kinds("<command-name>/x</command-name>"), [])

    def test_m5_is_decided_per_text_part(self):
        out = self.convert([{"type": "text", "text": "<system-reminder>r</system-reminder>"},
                            {"type": "text", "text": "本当の発話"}])
        self.assertEqual([e.payload["text"] for e in out.events], ["本当の発話"])


class HintAndIdTest(helpers.CompanionCase):
    """m-6。"""

    def test_m6_hint_detail_keeps_only_allowed_keys_redacted_and_capped(self):
        redactor = Redactor(b"k" * 32)
        detail = sanitize_hint_detail({
            "pane_id": "w1:p1", "status": "idle", "prompt": "秘密の本文", "nested": {"a": 1},
            "agent_status": "x" * 1000, "agent": "token=sk-abcdefghijklmnopqrstuvwxyz0123456789"}, redactor)
        self.assertEqual(set(detail), {"pane_id", "status", "agent_status", "agent"})
        self.assertLessEqual(len(detail["agent_status"]), 200)
        self.assertNotIn("sk-abcdefghijklmnopqrstuvwxyz0123456789", detail["agent"])

    def test_m6_cli_hint_stores_only_allowed_detail(self):
        self.init()
        cli.cmd_hint(argparse.Namespace(name="pane.created", pane=None,
                                       detail='{"status":"idle","text":"漏れてはいけない"}'))
        row = self.q("SELECT detail FROM hints")[0]
        self.assertEqual(json.loads(row["detail"]), {"status": "idle"})

    def test_m6_unsafe_identifiers_are_not_stored(self):
        self.assertIsNone(util.safe_id("a b\n"))
        self.assertIsNone(util.safe_id("\ud800"))
        self.assertEqual(util.safe_id("2.1.311"), "2.1.311")
        out = claude_code.ClaudeCodeAdapter().scan_record({"sessionId": "bad id/あ", "version": "x y"})
        self.assertEqual((out.native_id, out.version), (None, None))
        self.init()
        self.stage_claude(claude_line(version="v 1 <x>"), session=UUID1)
        self.ok("run")
        self.assertIsNone(self.scalar("SELECT format_version FROM log_sources"))


class HeadHashTest(helpers.CompanionCase):
    """m-8。"""

    def test_m8_a_file_changed_while_reading_the_head_is_an_error_not_a_stale_hash(self):
        self.init()
        path = self.stage_claude(claude_line(), session=UUID1)
        self.ok("run")
        with open(path, "ab") as fh:
            fh.write(claude_line(message={"role": "user", "content": "追記"}))
        offset = self.scalar("SELECT committed_offset FROM watermarks")
        real = ingest.pread_full
        calls = {"head": 0}

        def racing(fd, n, off):
            data = real(fd, n, off)
            if off == 0:
                calls["head"] += 1
                if calls["head"] == 2:        # judge_generation の次 = head_hash 用の読み直し
                    os.truncate(path, 0)
            return data

        with mock.patch.object(ingest, "pread_full", side_effect=racing):
            code, out, _ = self.cli("ingest")
        self.assertEqual(code, 1)
        self.assertEqual(self.scalar("SELECT committed_offset FROM watermarks"), offset)

    def test_m8_head_hash_of_a_first_read_matches_the_bytes_read(self):
        self.init()
        path = self.stage_claude(claude_line(), session=UUID1)
        self.ok("run")
        row = self.q("SELECT head_len, head_hash FROM watermarks")[0]
        self.assertEqual(row["head_hash"], util.sha256_hex(path.read_bytes()[:row["head_len"]]))


if __name__ == "__main__":
    unittest.main()
