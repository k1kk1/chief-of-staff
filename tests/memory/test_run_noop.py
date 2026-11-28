"""AT-12 test_run_noop（P1：取込部分）：無変更で LLM（Provider）の呼出が 0 回。

P1 の run は取込まで：Provider を初期化せず 外部ネットワークにも触れない。無変更なら DB の内容も変わらない。
"""

import sys
import unittest
from unittest import mock

import helpers


class RunNoopTest(helpers.CompanionCase):
    def setUp(self):
        super().setUp()
        self.init()
        self.stage_codex("codex_basic.jsonl")
        self.stage_claude("claude_basic.jsonl")

    def dump(self):
        conn = self.db()
        out = {}
        for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"):
            out[name] = [tuple(r) for r in conn.execute(f"SELECT * FROM {name} ORDER BY 1, 2").fetchall()]
        return out

    def forbid_everything_external(self):
        """ネットワーク・外部プロセス・Provider への到達を禁じる（呼ばれたら試験が落ちる）。"""
        stack = contextlib_stack()
        fail = AssertionError("P1 の run が外部へ到達した")
        for target in ("socket.socket.connect", "socket.create_connection", "urllib.request.urlopen",
                       "subprocess.Popen", "subprocess.run"):
            stack.enter_context(mock.patch(target, side_effect=fail))
        return stack

    def test_nothing_changes_and_no_external_access_when_nothing_changed(self):
        self.ok("run")
        first = self.dump()
        self.assertGreater(len(first["events"]), 0)
        with self.forbid_everything_external():
            for _ in range(3):
                out = self.ok("run")
                self.assertIn("events=0", out)
                self.assertIn("quarantined=0", out)
        self.assertEqual(self.dump(), first)

    def test_run_never_imports_a_provider_or_review_module(self):
        for name in list(sys.modules):
            if (name.startswith("cos_memory.review") or name.startswith("cos_memory.compress")
                    or name == "cos_memory.distribute"):
                del sys.modules[name]
        self.ok("run")
        self.ok("run")
        loaded = [m for m in sys.modules if m.startswith(("cos_memory.review", "cos_memory.compress",
                                                          "cos_memory.knowledge", "cos_memory.distribute"))]
        self.assertEqual(loaded, [])

    def test_existing_review_provider_is_not_invoked_by_p1_run(self):
        from cos_memory.review import provider

        self.assertTrue((helpers.REPO / "src" / "cos_memory" / "review").is_dir())
        self.assertIsNone(provider.make_provider("none"))
        with mock.patch.object(provider, "make_provider", wraps=provider.make_provider) as make_provider:
            self.ok("run")
            make_provider.assert_not_called()

    def test_run_with_no_logs_at_all_is_a_success(self):
        for path in list(self.codex_root.rglob("*.jsonl")) + list(self.claude_root.rglob("*.jsonl")):
            path.unlink()
        out = self.ok("run")
        self.assertIn("found=0", out)
        self.assertIn("sources=0", out)

    def test_a_new_line_is_the_only_thing_that_changes_a_second_run(self):
        self.ok("run")
        before = self.dump()
        claude = next(self.claude_root.rglob("*.jsonl"))
        with open(claude, "ab") as fh:
            fh.write(helpers.read_fixture("claude_basic_append.jsonl"))
        self.ok("run")
        after = self.dump()
        self.assertGreater(len(after["events"]), len(before["events"]))
        self.assertEqual(after["quarantine"], before["quarantine"])
        self.assertEqual(len(after["sessions"]), len(before["sessions"]))
        self.assertEqual(len(after["watermarks"]), len(before["watermarks"]))

    def test_exit_code_is_zero_for_no_work(self):
        self.ok("run")
        code, out, err = self.cli("run")
        self.assertEqual((code, err), (0, ""))
        self.assertNotIn("provider", out.lower())


def contextlib_stack():
    import contextlib
    return contextlib.ExitStack()


if __name__ == "__main__":
    unittest.main()
