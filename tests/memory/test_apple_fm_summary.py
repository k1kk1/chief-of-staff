"""Apple FM adapter の単体テスト（subprocess は Mock・実 FM は起動しない）。"""

import json
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from cos_memory.conversation import apple_fm
from cos_memory.conversation.apple_fm import (
    AppleFmError,
    AppleFmRejected,
    AppleFmTimeout,
    summarize_line,
)


def _done(stdout="", returncode=0):
    return subprocess.CompletedProcess([], returncode, stdout=stdout, stderr="")


class AppleFmSummaryTest(unittest.TestCase):
    def run_with(self, stdout="", returncode=0):
        with mock.patch("subprocess.run", return_value=_done(stdout, returncode)) as run:
            return summarize_line("本文", timeout=5), run

    def test_plain_line(self):
        line, _ = self.run_with("要約です\n")
        self.assertEqual(line, "要約です")

    def test_object_with_line(self):
        line, _ = self.run_with(json.dumps({"line": "要約です"}))
        self.assertEqual(line, "要約です")

    def test_command_shape_and_schema(self):
        seen = {}

        def fake(cmd, **kw):
            seen["cmd"], seen["kw"] = cmd, kw
            seen["schema"] = json.loads(Path(cmd[cmd.index("--schema") + 1]).read_text())
            return _done("ok")

        with mock.patch("subprocess.run", side_effect=fake):
            summarize_line("本文", instructions="1行で", timeout=7)
        self.assertEqual(seen["cmd"][:3], ["/usr/bin/fm", "respond", "--no-stream"])
        self.assertIn("--instructions", seen["cmd"])
        self.assertEqual(seen["kw"]["timeout"], 7)
        self.assertEqual(seen["kw"]["input"], "本文")
        self.assertEqual(seen["schema"]["properties"], {"line": {"type": "string"}})

    def test_default_timeout_is_60(self):
        with mock.patch("subprocess.run", return_value=_done("ok")) as run:
            summarize_line("本文")
        self.assertEqual(run.call_args.kwargs["timeout"], 60.0)

    def test_rejects_json_shaped_line(self):
        for out in ('{"a": 1}', "[1, 2]", json.dumps({"line": '{"x": 1}'}), json.dumps({"line": "[a]"})):
            with self.subTest(out=out), self.assertRaises(AppleFmRejected):
                self.run_with(out)

    def test_accepts_explicit_bracketed_summary_prefixes(self):
        for out in ("[TODO] 対応方針を確認する", "{要点} 次の手順を確認する",
                    json.dumps({"line": "[TODO] 対応方針を確認する"}),
                    json.dumps({"line": "{要点} 次の手順を確認する"})):
            with self.subTest(out=out):
                line, _ = self.run_with(out)
                self.assertIn("確認", line)

    def test_rejects_json_with_trailing_text_and_incomplete_json(self):
        for out in ('{"line": "要約"} trailing', '{"line": "要約"', "{bad}"):
            with self.subTest(out=out), self.assertRaises(AppleFmRejected):
                self.run_with(out)

    def test_valid_json_with_brackets_inside_string_is_parsed(self):
        line, _ = self.run_with(json.dumps({"line": "要点 [] を確認する"}))
        self.assertEqual(line, "要点 [] を確認する")

    def test_rejects_empty_and_multiline(self):
        for out in ("", "  \n", "一行目\n二行目", json.dumps({"line": "a\nb"}), json.dumps({"line": 1}), "{bad"):
            with self.subTest(out=out), self.assertRaises(AppleFmRejected):
                self.run_with(out)

    def test_nonzero_exit_fails(self):
        with self.assertRaises(AppleFmError):
            self.run_with("x", returncode=1)

    def test_timeout_raises(self):
        with mock.patch("subprocess.run", side_effect=subprocess.TimeoutExpired("fm", 1)):
            with self.assertRaises(AppleFmTimeout):
                summarize_line("本文", timeout=1)

    def test_missing_binary_fails(self):
        with mock.patch("subprocess.run", side_effect=FileNotFoundError("fm")):
            with self.assertRaises(AppleFmError):
                summarize_line("本文")

    def test_failure_does_not_affect_next_call(self):
        with mock.patch("subprocess.run", side_effect=[subprocess.TimeoutExpired("fm", 1), _done("次")]):
            with self.assertRaises(AppleFmTimeout):
                summarize_line("1件目")
            self.assertEqual(summarize_line("2件目"), "次")


if __name__ == "__main__":
    unittest.main()
