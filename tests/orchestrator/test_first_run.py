"""COS-013: `cos` and `cos start` run `cos setup` then start on first use; once set up they never ask.

A fake orca on PATH and a pseudo-terminal for stdin: no real Orca, agent, ~/.cos or ~/.cos-memory is touched.
"""
from __future__ import annotations

import contextlib
import io
import os
from pathlib import Path
import pty
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from cos_command import dispatcher
from cos_orchestrator import config, projects
from . import fake_orca

ROOT = Path(__file__).resolve().parents[2]
COS = ROOT / "bin" / "cos"
TIMEOUT = 60  # a question nobody answers blocks until this


class FirstRunTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name).resolve()
        self.cos = self.tmp / "cos"
        self.memory = self.tmp / "memory"
        self.orca = fake_orca.install(self.tmp / "bin")
        self.env = {**os.environ, "PATH": f"{self.tmp / 'bin'}:{os.environ['PATH']}", "HOME": str(self.tmp),
                    "COS_HOME": str(self.cos), "COS_MEMORY_HOME": str(self.memory),
                    "CHIEF_OF_STAFF_WORKSPACE_ROOT": str(self.tmp / "ws"),
                    "ORCA_LAUNCH_COUNT": str(self.tmp / "count.txt")}
        self.env.pop("PYTHONPATH", None)
        self.folder = self.tmp / "work" / "alpha"
        self.folder.mkdir(parents=True)

    def run_cos(self, *args, answers: str | None = None, cwd: Path | None = None):
        """stdin is a pseudo-terminal holding `answers`; None means no terminal (stdin at EOF)."""
        if answers is None:
            return subprocess.run([sys.executable, str(COS), *args], cwd=cwd or self.folder, env=self.env,
                                  text=True, capture_output=True, stdin=subprocess.DEVNULL, timeout=TIMEOUT)
        master, slave = pty.openpty()
        try:
            proc = subprocess.Popen([sys.executable, str(COS), *args], cwd=cwd or self.folder, env=self.env,
                                    text=True, stdin=slave, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            os.write(master, answers.encode())
            out, err = proc.communicate(timeout=TIMEOUT)
        finally:
            os.close(slave)
            os.close(master)
        return subprocess.CompletedProcess(proc.args, proc.returncode, out, err)

    def calls(self, *prefix):
        return [c["argv"] for c in fake_orca.calls(self.orca) if c["argv"][:len(prefix)] == list(prefix)]

    def titles(self):
        return [argv[-2] for argv in self.calls("chat", "rename")]

    def test_first_cos_and_cos_start_ask_setup_then_start(self):
        for args in ((), ("start",)):
            with self.subTest(args=args):
                self.first_run(*args)
                for path in (self.cos, self.memory, self.tmp / "ws", self.orca.parent / "calls.jsonl"):
                    if path.is_dir():
                        shutil.rmtree(path)
                    elif path.exists():
                        path.unlink()

    def first_run(self, *args):
        # default agent, four function LLMs (Enter keeps), register this folder with the suggested slug
        done = self.run_cos(*args, answers="pi\n\n\n\n\n\n")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("初回の設定（cos setup）から始める", done.stdout)
        self.assertIn("既定のエージェント", done.stdout)
        self.assertIn("setup: done", done.stdout)
        self.assertEqual(config.load(self.cos / "config.toml")["default"]["agent"], "pi")
        self.assertTrue((self.cos / "AGENTS.md").is_file() and (self.memory / "config.toml").is_file())
        with patch.dict(os.environ, {"HOME": str(self.tmp)}):
            self.assertEqual(projects.load(self.cos, "alpha").root, self.folder)
        self.assertEqual(len(self.calls("agent", "launch")), 1)
        self.assertIn("pi", self.calls("agent", "launch")[0])
        self.assertEqual(self.titles(), ["COS Orchestrator | alpha"])

    def set_up(self):
        self.cos.mkdir()
        (self.cos / "config.toml").write_text('[default]\nagent = "pi"\n', encoding="utf-8")
        fake_orca.finish_setup(self.cos, self.memory)
        projects.register(self.cos, self.folder, "alpha")
        (self.memory / 'config.toml').write_text(
            f'[[projects]]\nid = "alpha"\npaths = ["{self.folder}"]\nscope = "project"\n')

    def test_first_global_start_forwards_explicit_choice_to_setup(self):
        self.cos.mkdir()
        (self.cos / 'AGENTS.md').write_text('owner rules\n')
        done = self.run_cos('start', '--global', '--rules-choice', 'replace',
                            answers='pi\n\n\n\n\n', cwd=self.cos)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual((self.cos / 'AGENTS.bak.md').read_text(), 'owner rules\n')
        self.assertEqual((self.cos / 'AGENTS.md').read_bytes(),
                         (projects.HOME_TEMPLATE / 'AGENTS.global.md').read_bytes())
        self.assertEqual(len(self.calls('agent', 'launch')), 1)

    def test_first_global_print_and_noninteractive_never_apply_choice(self):
        self.cos.mkdir()
        (self.cos / 'AGENTS.md').write_text('owner rules\n')
        for args in (('start', '--global', '--rules-choice', 'replace'),
                     ('start', '--global', '--print', '--rules-choice', 'replace'),
                     ('restart', '--global', '--rules-choice', 'replace')):
            with self.subTest(args=args):
                done = self.run_cos(*args, cwd=self.cos)
                self.assertEqual(done.returncode, 2, done.stderr)
                self.assertEqual((self.cos / 'AGENTS.md').read_text(), 'owner rules\n')
                self.assertFalse((self.cos / 'AGENTS.bak.md').exists())
        self.assertEqual(self.calls('agent', 'launch'), [])

    def test_project_choice_does_not_replace_global_during_first_setup(self):
        self.cos.mkdir()
        projects.register(self.cos, self.folder, 'alpha')
        workdir = self.cos / 'projects/alpha'
        workdir.mkdir()
        (self.cos / 'AGENTS.md').write_text('global owner\n')
        (workdir / 'AGENTS.md').write_text('project owner\n')
        done = self.run_cos('start', '--project', 'alpha', '--rules-choice', 'replace',
                            answers='pi\nappend\n\n\n\n\n', cwd=self.cos)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn('global owner\n', (self.cos / 'AGENTS.md').read_text())
        self.assertEqual((self.cos / 'AGENTS.bak.md').read_text(), 'global owner\n')
        self.assertEqual((workdir / 'AGENTS.bak.md').read_text(), 'project owner\n')
        self.assertEqual((workdir / 'AGENTS.md').read_bytes(),
                         (projects.HOME_TEMPLATE / 'AGENTS.project.md').read_bytes())

    def test_abbreviations_rejected_before_setup_with_both_scopes_untouched(self):
        self.cos.mkdir()
        projects.register(self.cos, self.folder, 'alpha')
        workdir = self.cos / 'projects/alpha'
        workdir.mkdir()
        global_rules = self.cos / 'AGENTS.md'
        project_rules = workdir / 'AGENTS.md'
        global_rules.write_text('global owner\n')
        project_rules.write_text('project owner\n')
        cases = [('--proj', 'alpha', '--rules-choice', 'replace'),
                 ('--project', 'alpha', '--rules-c', 'replace'),
                 ('--global', '--rules-c', 'replace'),
                 ('--glob', '--rules-choice', 'replace')]
        for verb in ('start', 'restart'):
            for args in cases:
                for answers in (None, '\n'):
                    with self.subTest(verb=verb, args=args, terminal=answers is not None):
                        done = self.run_cos(verb, *args, answers=answers, cwd=self.cos)
                        self.assertEqual(done.returncode, 2, done.stderr)
                        self.assertIn('unrecognized arguments', done.stderr)
                        self.assertEqual(global_rules.read_text(), 'global owner\n')
                        self.assertEqual(project_rules.read_text(), 'project owner\n')
                        self.assertFalse((self.cos / 'AGENTS.bak.md').exists())
                        self.assertFalse((workdir / 'AGENTS.bak.md').exists())
                        self.assertFalse((self.cos / 'config.toml').exists())
        self.assertEqual(self.calls('agent', 'launch'), [])

    def test_full_options_noninteractive_do_not_write_before_setup(self):
        self.cos.mkdir()
        projects.register(self.cos, self.folder, 'alpha')
        workdir = self.cos / 'projects/alpha'
        workdir.mkdir()
        global_rules, project_rules = self.cos / 'AGENTS.md', workdir / 'AGENTS.md'
        global_rules.write_text('global owner')
        project_rules.write_text('project owner')
        for args in (('--project', 'alpha', '--rules-choice', 'replace'),
                     ('--global', '--rules-choice', 'replace'),
                     ('--project', 'alpha', '--print', '--rules-choice', 'append')):
            with self.subTest(args=args):
                done = self.run_cos('start', *args, cwd=self.cos)
                self.assertEqual(done.returncode, 2, done.stderr)
                self.assertEqual(global_rules.read_text(), 'global owner')
                self.assertEqual(project_rules.read_text(), 'project owner')
                self.assertFalse((self.cos / 'AGENTS.bak.md').exists())
                self.assertFalse((workdir / 'AGENTS.bak.md').exists())

    def test_set_up_cos_and_cos_start_start_without_asking(self):
        self.set_up()
        for args, title in (((), "COS Orchestrator | alpha"), (("start", "--new"), "COS Orchestrator | alpha"),
                            (("start", "--global"), "COS Orchestrator | 全体")):
            with self.subTest(args=args):
                done = self.run_cos(*args, answers="")  # a terminal, but nothing to read: a question would hang
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertNotIn("setup:", done.stdout)
                self.assertEqual(self.titles()[-1], title)
        self.assertEqual(len(self.calls("agent", "launch")), 3)

    def test_without_a_terminal_unset_cos_and_start_write_nothing(self):
        for args in ((), ("start",), ("restart",), ("start", "--print")):
            with self.subTest(args=args):
                done = self.run_cos(*args)
                self.assertEqual(done.returncode, 2)
                self.assertIn("初回の設定が済んでいない", done.stderr)
                self.assertIn("cos setup --yes", done.stderr)
        self.assertFalse(self.cos.exists() or self.memory.exists())
        self.assertEqual(self.calls("agent", "launch"), [])

    def test_partial_setup_without_a_terminal_stops_and_keeps_files(self):
        self.cos.mkdir()
        (self.cos / "config.toml").write_text('[default]\nagent = "pi"\n', encoding="utf-8")  # no rules, no Memory
        done = self.run_cos()
        self.assertEqual(done.returncode, 2)
        self.assertIn("共通ルール", done.stderr)
        self.assertIn("COS Memory の設定を読めない", done.stderr)
        self.assertEqual(sorted(p.name for p in self.cos.iterdir()), ["config.toml"])
        self.assertFalse(self.memory.exists())

    def test_end_of_input_at_the_first_question_writes_nothing(self):
        class EmptyTerminal(io.StringIO):
            def isatty(self):
                return True
        for argv in ([], ["start"]):
            err = io.StringIO()
            with self.subTest(argv=argv), patch.dict(os.environ, {"HOME": str(self.tmp), "COS_HOME": str(self.cos),
                                                                  "COS_MEMORY_HOME": str(self.memory)}), \
                    patch("cos_orchestrator.setup.installed_agents", return_value=["pi", "codex"]), \
                    patch("sys.stdin", EmptyTerminal("")), patch("cos_command.start.main") as start, \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                code = dispatcher.main(argv)
            self.assertNotEqual(code, 0)
            self.assertIn("入力が終わったため中断した", err.getvalue())
            start.assert_not_called()
            self.assertFalse(self.cos.exists() or self.memory.exists())


class FirstSetupChoiceRoutingTest(unittest.TestCase):
    def test_first_start_and_restart_forward_only_global_choice(self):
        terminal = io.StringIO()
        terminal.isatty = lambda: True
        for restart in (False, True):
            for choice in ('replace', 'append'):
                args = ['--global', '--rules-choice', choice]
                with self.subTest(restart=restart, choice=choice), \
                        patch('sys.stdin', terminal), \
                        patch('cos_command.dispatcher._setup_gaps', side_effect=[[('setup', 'cos setup')], []]), \
                        patch('cos_command.setup.main', return_value=0) as setup, \
                        patch('cos_command.start.main', return_value=0) as launch, \
                        contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(dispatcher.first_run(args, restart=restart), 0)
                    setup.assert_called_once_with(['--rules-choice', choice])
                    launch.assert_called_once_with(args, restart=restart)

    def test_print_never_runs_setup_even_interactive(self):
        terminal = io.StringIO()
        terminal.isatty = lambda: True
        with patch('sys.stdin', terminal), \
                patch('cos_command.dispatcher._setup_gaps', return_value=[('setup', 'cos setup')]), \
                patch('cos_command.setup.main') as setup, patch('cos_command.start.main') as launch, \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(dispatcher.first_run(['--global', '--print', '--rules-choice', 'append']), 2)
            setup.assert_not_called()
            launch.assert_not_called()

    def test_only_global_scope_choice_is_forwarded(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / 'cos'
            home.mkdir()
            root = Path(tmp) / 'project'
            root.mkdir()
            with patch.dict(os.environ, {'HOME': tmp, 'COS_HOME': str(home)}):
                projects.register(home, root, 'alpha')
                for cwd, args, expected in (
                    (home, ['--rules-choice=append'], ['--rules-choice', 'append']),
                    (root, ['--rules-choice', 'replace'], []),
                    (home, ['--project', 'alpha', '--rules-choice', 'replace'], []),
                    (root, ['--global', '--rules-choice', 'replace'], ['--rules-choice', 'replace']),
                    (root, ['--register', '--rules-choice', 'append'], []),
                ):
                    with self.subTest(cwd=cwd, args=args), patch('pathlib.Path.cwd', return_value=cwd):
                        from cos_command import start
                        self.assertEqual(dispatcher._first_setup_rules_choice(start.parse_arguments(args)[1]), expected)


class RerunKeepsSettingsTest(unittest.TestCase):
    """`cos setup` again on a set-up home writes only the tables it changes."""

    CONFIG = ('# my notes\n[default]\nagent = "pi"\n\n[agents.codex]\nmodel = "gpt-x"\neffort = "high"\n\n'
              '[orca]\nstale_tab = "{title} (old {until})"\n\n[functions.learn]\nagent = "codex"\n')

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name).resolve()
        self.cos = self.tmp / "cos"
        self.memory = self.tmp / "memory"
        env = patch.dict(os.environ, {"HOME": str(self.tmp), "COS_HOME": str(self.cos),
                                      "COS_MEMORY_HOME": str(self.memory)})
        env.start()
        self.addCleanup(env.stop)
        probe = patch("cos_orchestrator.setup.installed_agents", return_value=["pi", "codex"])
        probe.start()
        self.addCleanup(probe.stop)
        self.cos.mkdir()
        (self.cos / "config.toml").write_text(self.CONFIG, encoding="utf-8")
        (self.cos / "AGENTS.local.md").write_text("my rules\n", encoding="utf-8")
        projects.place_rules(self.cos)
        (self.cos / "local").mkdir()
        (self.cos / "local" / "style.md").write_text("my style\n", encoding="utf-8")
        self.kept = {path: path.read_bytes() for path in
                     (self.cos / "AGENTS.local.md", self.cos / "AGENTS.md", self.cos / "local" / "style.md")}

    def setup(self, *args, answers=None):
        out = io.StringIO()
        stdin = io.StringIO(answers or "")
        stdin.isatty = lambda: answers is not None
        with patch("sys.stdin", stdin), patch("pathlib.Path.cwd", return_value=self.cos), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = dispatcher.main(["setup", *args])
        return code, out.getvalue()

    def assert_kept(self):
        self.assertEqual(self.kept, {path: path.read_bytes() for path in self.kept})

    def test_unmanaged_rules_stop_noninteractive_without_changes(self):
        (self.cos / '.cos-rule-placement-global').unlink()
        (self.cos / 'AGENTS.md').write_text('my AGENTS\n')
        before = (self.cos / 'AGENTS.md').read_bytes()
        code, _ = self.setup('--yes')
        self.assertNotEqual(code, 0)
        self.assertEqual((self.cos / 'AGENTS.md').read_bytes(), before)
        self.assertFalse((self.cos / 'AGENTS.bak.md').exists())

    def test_rerun_changes_only_the_answered_function(self):
        code, out = self.setup("--yes")
        self.assertEqual(code, 0, out)
        self.assertEqual((self.cos / "config.toml").read_text(encoding="utf-8"), self.CONFIG)
        self.assert_kept()
        code, out = self.setup(answers="codex\n\n\n\n\n")  # orchestrator -> codex, the rest kept
        self.assertEqual(code, 0, out)
        cfg = config.load(self.cos / "config.toml")
        self.assertEqual(cfg["functions"]["orchestrator"], {"agent": "codex"})
        self.assertEqual(cfg["functions"]["learn"], {"agent": "codex"})
        self.assertEqual(cfg["default"], {"agent": "pi"})
        self.assertEqual(cfg["agents"], {"codex": {"model": "gpt-x", "effort": "high"}})
        self.assertEqual(cfg["orca"], {"stale_tab": "{title} (old {until})"})
        self.assertTrue((self.cos / "config.toml").read_text(encoding="utf-8").startswith(self.CONFIG))
        self.assert_kept()


if __name__ == "__main__":
    unittest.main()
