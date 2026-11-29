from __future__ import annotations

import contextlib
import io
import unittest
from unittest.mock import patch

from cos_command import dispatcher


class DispatcherTests(unittest.TestCase):
    def test_memory_verbs_forward_argv_and_exit_code(self):
        for verb in sorted(dispatcher.MEMORY_VERBS - {"project"}):
            with self.subTest(verb=verb), patch("cos_memory.cli.main", return_value=17) as run:
                self.assertEqual(dispatcher.main([verb, "--some-option", "value"]), 17)
                run.assert_called_once_with([verb, "--some-option", "value"], prog="cos")

    def test_project_list_and_remove_are_cos_and_the_rest_is_memory(self):
        """COS-019: one `cos project`; list and remove cover registrations, add/merge/access stay Memory's."""
        for argv in (["project"], ["project", "list"], ["project", "remove", "x"]):
            with self.subTest(argv=argv), patch("cos_command.project.main", return_value=5) as run, \
                    patch("cos_memory.cli.main") as memory:
                self.assertEqual(dispatcher.main(argv), 5)
                run.assert_called_once_with(argv[1:])
                memory.assert_not_called()
        for action in ("add", "merge", "access"):
            with self.subTest(action=action), patch("cos_memory.cli.main", return_value=17) as run:
                self.assertEqual(dispatcher.main(["project", action, "v"]), 17)
                run.assert_called_once_with(["project", action, "v"], prog="cos")

    def test_knowledge_reject_maps_to_top_level_judge_reject(self):
        with patch("cos_memory.cli.main", return_value=4) as run:
            self.assertEqual(dispatcher.main(["knowledge", "reject", "TEST-ID"]), 4)
        run.assert_called_once_with(["judge-reject", "TEST-ID"], prog="cos")

    def test_knowledge_reject_help_uses_public_name_without_changing_action(self):
        with patch("cos_memory.cli.main", return_value=19) as run:
            self.assertEqual(dispatcher.main(["knowledge", "reject", "--help"]), 19)
        run.assert_called_once_with(["judge-reject", "--help"], prog="cos",
                                    command_names={"judge-reject": "knowledge reject"})

    def test_reject_parser_help_only_changes_usage_name(self):
        from cos_memory import cli
        parser = cli.build_parser(prog="cos", command_names={"judge-reject": "knowledge reject"})
        reject = next(action for action in parser._actions if getattr(action, "choices", None))
        help_parser = reject.choices["judge-reject"]
        self.assertEqual(help_parser.prog, "cos knowledge reject")
        self.assertEqual(help_parser._actions[1].dest, "target_id")
        self.assertIn("知識の不採用を明示的に判定する", reject.choices["judge-reject"].description or
                      next(action.help for action in reject._choices_actions if action.dest == "judge-reject"))
        direct = cli.build_parser()._actions
        direct_sub = next(action for action in direct if getattr(action, "choices", None))
        self.assertEqual(direct_sub.choices["judge-reject"].prog, "cos_memory judge-reject")

    def test_retired_orchestrator_verbs_explain_replacements_without_dispatch(self):
        for verb, replacement in (("delegate", "task-brief"), ("collect", "returns/"), ("verify", "task-brief")):
            out, err = io.StringIO(), io.StringIO()
            with self.subTest(verb=verb), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                    patch("cos_orchestrator.__main__.main", side_effect=AssertionError("dispatched")):
                self.assertEqual(dispatcher.main([verb, "--flag"]), 2)
            self.assertEqual(out.getvalue(), "")
            self.assertIn(replacement, err.getvalue())
            self.assertIn("廃止", err.getvalue())

    def test_start_and_restart_forward_to_start_main(self):
        for argv, restart in ((["start", "--print", "--host", "orca"], False),
                              (["restart", "--agent", "codex"], True)):
            with self.subTest(argv=argv), patch("cos_command.start.main", return_value=9) as run, \
                    patch("cos_command.dispatcher._setup_gaps", return_value=[]), \
                    patch("cos_orchestrator.__main__.main") as legacy:
                self.assertEqual(dispatcher.main(argv), 9)
            run.assert_called_once_with(argv[1:], restart=restart)
            legacy.assert_not_called()

    def test_bare_cos_starts_without_restart(self):
        with patch("cos_command.start.main", return_value=0) as run, \
                patch("cos_command.dispatcher._setup_gaps", return_value=[]):
            self.assertEqual(dispatcher.main([]), 0)
        run.assert_called_once_with([], restart=False)

    def test_start_exit_values_pass_through(self):
        for code in (0, 1, 2, 3):
            with self.subTest(code=code), patch("cos_command.start.main", return_value=code), \
                    patch("cos_command.dispatcher._setup_gaps", return_value=[]):
                self.assertEqual(dispatcher.main(["restart"]), code)

    def test_legacy_orchestrator_start_entry_is_unchanged(self):
        with patch("cos_orchestrator.start.main", return_value=5) as run:
            from cos_orchestrator import __main__ as legacy
            self.assertEqual(legacy.main(["start", "--print"]), 5)
        run.assert_called_once_with(["--print"])

    def test_launch_arguments_are_not_forwarded_to_codex(self):
        for rest in ([], ["--print"], ["--", "-m", "x"]):
            with self.subTest(rest=rest):
                out, err = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                        patch("cos_memory.cli.main", side_effect=AssertionError("dispatched")):
                    self.assertEqual(dispatcher.main(["launch", *rest]), 2)
                self.assertEqual(out.getvalue(), "")
                self.assertIn("cos hook install codex", err.getvalue())

    def test_setup_routes_to_combined_setup(self):
        with patch("cos_command.setup.main", return_value=6) as run:
            self.assertEqual(dispatcher.main(["setup", "--yes"]), 6)
        run.assert_called_once_with(["--yes"])

    def test_command_help_dispatches_with_public_prog(self):
        # COS-008: bare `cos status` is the overview; Memory's ingest status is `cos status --ingest`
        with patch("cos_orchestrator.status.main", return_value=11) as overview:
            self.assertEqual(dispatcher.main(["status", "--help"]), 11)
        overview.assert_called_once_with(["--help"])
        with patch("cos_memory.cli.main", return_value=12) as memory:
            self.assertEqual(dispatcher.main(["status", "--ingest", "--help"]), 12)
        memory.assert_called_once_with(["status", "--help"], prog="cos")
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(dispatcher.main(["launch", "--help"]), 2)
            self.assertEqual(dispatcher.main(["delegate", "--help"]), 2)

    def test_active_memory_start_help_and_direct_parser_remain(self):
        from cos_memory import cli
        direct_out = io.StringIO()
        with contextlib.redirect_stdout(direct_out), self.assertRaises(SystemExit) as raised:
            cli.build_parser().parse_args(["start", "codex", "--help"])
        self.assertEqual(raised.exception.code, 0)
        self.assertIn("usage: cos_memory start codex ", direct_out.getvalue())

    def test_memory_command_help_names_the_command_once(self):
        for words, usage in ((["init"], "usage: cos init "), (["knowledge", "revoke"], "usage: cos knowledge revoke "),
                             (["hook"], "usage: cos hook "), (["schedule", "install"], "usage: cos schedule install "),
                             (["chat", "sync"], "usage: cos chat sync ")):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
                dispatcher.main([*words, "--help"])
            self.assertTrue(out.getvalue().startswith(usage), out.getvalue().splitlines()[0])

    def test_top_level_help_lists_status_once_and_omits_retired_commands(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(dispatcher.main(["--help"]), 0)
        commands = out.getvalue().split("commands:")[1].split("Run `cos")[0]
        self.assertEqual(commands.count("status"), 1)
        for retired in ("launch", "delegate", "collect", "verify", "hint"):
            self.assertNotIn(retired, commands)

    def test_help_only_special_cases_at_top_level(self):
        with patch("builtins.print") as output:
            self.assertEqual(dispatcher.main(["--help"]), 0)
            self.assertEqual(dispatcher.main(["help"]), 0)
        self.assertEqual(output.call_count, 2)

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
