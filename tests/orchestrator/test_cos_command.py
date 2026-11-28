from __future__ import annotations

import contextlib
import io
import unittest
from unittest.mock import patch

from cos_command import dispatcher


class DispatcherTests(unittest.TestCase):
    def test_memory_verbs_forward_argv_and_exit_code(self):
        for verb in sorted(dispatcher.MEMORY_VERBS):
            with self.subTest(verb=verb), patch("cos_memory.cli.main", return_value=17) as run:
                self.assertEqual(dispatcher.main([verb, "--some-option", "value"]), 17)
                run.assert_called_once_with([verb, "--some-option", "value"])

    def test_knowledge_reject_maps_to_top_level_judge_reject(self):
        with patch("cos_memory.cli.main", return_value=4) as run:
            self.assertEqual(dispatcher.main(["knowledge", "reject", "TEST-ID"]), 4)
        run.assert_called_once_with(["judge-reject", "TEST-ID"])

    def test_orchestrator_verbs_forward_complete_argv_and_exit(self):
        for verb in sorted(dispatcher.ORCHESTRATOR_VERBS):
            with self.subTest(verb=verb), patch("cos_orchestrator.__main__.main", return_value=23) as run:
                self.assertEqual(dispatcher.main([verb, "--flag"]), 23)
                run.assert_called_once_with([verb, "--flag"])

    def test_start_forwards_to_orchestrator(self):
        with patch("cos_orchestrator.__main__.main", return_value=9) as run:
            self.assertEqual(dispatcher.main(["start", "--print"]), 9)
        run.assert_called_once_with(["start", "--print"])

    def test_deferred_verbs_fail_with_followup_ticket(self):
        for verb, ticket in (("restart", "AIDD-089"), ("setup", "AIDD-090"), ("launch", "AIDD-090")):
            stderr = io.StringIO()
            with self.subTest(verb=verb), contextlib.redirect_stderr(stderr):
                self.assertNotEqual(dispatcher.main([verb]), 0)
            self.assertIn(ticket, stderr.getvalue())

    def test_unknown_verb_fails(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertNotEqual(dispatcher.main(["not-a-command"]), 0)

    def test_legacy_memory_module_entry_remains_unchanged(self):
        from cos_memory import __main__ as legacy
        from cos_memory import cli
        self.assertIs(legacy.main, cli.main)
        self.assertIs(legacy.main, cli.main)
        import runpy
        with patch("cos_memory.cli.main", return_value=31) as run, patch(
            "sys.argv", ["cos_memory", "judge-reject", "TEST-ID"]
        ), self.assertRaises(SystemExit) as raised:
            runpy.run_module("cos_memory", run_name="__main__")
        self.assertEqual(raised.exception.code, 31)
        run.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
