"""AIDD-119: retired public commands explain their replacements without side effects."""
from __future__ import annotations

import contextlib
import io
import unittest
from unittest import mock

from cos_command import dispatcher
from cos_orchestrator import __main__ as orchestrator
from cos_orchestrator import delegate, pi_delegate, pi_task_return
from cos_memory import cli as memory


class RetiredCommandsTest(unittest.TestCase):
    def check(self, call, replacement):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = call()
        self.assertEqual(code, 2)
        self.assertEqual(out.getvalue(), "")
        self.assertIn("廃止", err.getvalue())
        self.assertIn(replacement, err.getvalue())

    def test_public_cos_retired_commands_and_legacy_arguments(self):
        cases = {
            "delegate": (["--goal", "g", "--context", "c", "--constraints", "x", "--done-when", "d"], "task-brief"),
            "collect": (["--workspace", "/tmp/task", "--session", "s"], "returns/"),
            "verify": (["--workspace", "/tmp/task", "--session", "s", "--done-when-met", "yes", "--evidence", "x"], "task-brief"),
            "launch": (["--", "--help"], "cos hook install codex"),
            "hint": (["pane.created", "--pane", "p", "--detail", "{}"], "代替手順はありません"),
        }
        for verb, (args, replacement) in cases.items():
            with self.subTest(verb=verb):
                with mock.patch("cos_memory.cli.main", side_effect=AssertionError("must not dispatch")), \
                     mock.patch.object(orchestrator, "main", side_effect=AssertionError("must not dispatch")):
                    self.check(lambda: dispatcher.main([verb, *args]), replacement)

    def test_module_entries_are_retired_without_parsing_or_side_effects(self):
        self.check(lambda: orchestrator.main(["delegate", "--goal", "g"]), "task-brief")
        self.check(lambda: orchestrator.main(["collect", "--workspace", "/tmp/x"]), "returns/")
        self.check(lambda: orchestrator.main(["verify", "--help"]), "task-brief")
        self.check(lambda: delegate.main(["--goal", "g"]), "task-brief")
        self.check(lambda: pi_delegate.main(["--goal", "g"]), "task-brief")
        self.check(lambda: pi_task_return.main(["collect", "--workspace", "/tmp/x"]), "returns/")

    def test_memory_hint_is_retired(self):
        self.check(lambda: memory.main(["hint", "pane.created", "--detail", "{}"]), "ありません")

    def test_active_help_and_cos_start_route_remain(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(dispatcher.main(["--help"]), 0)
        self.assertIn("start | restart", out.getvalue())
        self.assertNotIn("delegate |", out.getvalue())
        with mock.patch.object(dispatcher, "first_run", return_value=17) as start:
            self.assertEqual(dispatcher.main(["start", "--print"]), 17)
            start.assert_called_once_with(["--print"], restart=False)


if __name__ == "__main__":
    unittest.main()
