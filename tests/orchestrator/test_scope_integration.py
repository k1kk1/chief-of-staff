import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cos_orchestrator import projects, rule_placement, start


class ScopeIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_new_scope_and_repeat(self):
        home = self.root / 'home'
        projects.place_rules(home, new_home=True)
        self.assertEqual((home / 'AGENTS.md').read_bytes(), (projects.HOME_TEMPLATE / 'AGENTS.global.md').read_bytes())
        self.assertTrue((home / 'AGENTS.cos.md').is_file())
        self.assertFalse((home / 'CLAUDE.md').exists())
        self.assertFalse((home / '.hermes.md').is_symlink())
        self.assertEqual(projects.place_rules(home), [])

    def test_existing_needs_choice_and_append(self):
        (self.root / 'AGENTS.md').write_text('old RECOMMENDED.md')
        with contextlib.redirect_stderr(io.StringIO()) as err:
            with self.assertRaisesRegex(ValueError, 'choice_required'):
                projects.install_scope(self.root, 'project')
        self.assertIn('recovery', err.getvalue())
        self.assertEqual((self.root / 'AGENTS.md').read_text(), 'old RECOMMENDED.md')
        projects.install_scope(self.root, 'project', choice='append')
        self.assertEqual((self.root / 'AGENTS.bak.md').read_text(), 'old RECOMMENDED.md')
        self.assertIn('AGENTS.project.md', (self.root / 'AGENTS.md').read_text())
        self.assertEqual(projects.install_scope(self.root, 'project'), 'unchanged')

    def test_both_choices_preserve_original_and_scope(self):
        for choice in ('replace', 'append'):
            with self.subTest(choice=choice), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / 'AGENTS.md').write_bytes(b'owner without newline')
                with contextlib.redirect_stderr(io.StringIO()):
                    projects.install_scope(root, 'global', choice=choice)
                self.assertEqual((root / 'AGENTS.bak.md').read_bytes(), b'owner without newline')
                scope = (projects.HOME_TEMPLATE / 'AGENTS.global.md').read_bytes()
                if choice == 'replace':
                    self.assertEqual((root / 'AGENTS.md').read_bytes(), scope)
                else:
                    self.assertEqual((root / 'AGENTS.global.md').read_bytes(), scope)
                    self.assertIn(b'owner without newline\n', (root / 'AGENTS.md').read_bytes())
                self.assertEqual(projects.install_scope(root, 'global'), 'unchanged')

    def test_marker_failure_and_restart_do_not_infer_choice(self):
        original = rule_placement._create
        def fail_marker(path, *args, **kwargs):
            if path.name.startswith('.cos-rule-placement-'):
                raise OSError('synthetic failure')
            return original(path, *args, **kwargs)
        with patch.object(rule_placement, '_create', side_effect=fail_marker):
            with self.assertRaisesRegex(ValueError, 'committed_needs_recovery'):
                projects.install_scope(self.root, 'global')
        content = (self.root / 'AGENTS.md').read_bytes()
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaisesRegex(ValueError, 'choice_required'):
                projects.install_scope(self.root, 'global')
        self.assertEqual((self.root / 'AGENTS.md').read_bytes(), content)
        self.assertFalse((self.root / '.cos-rule-placement-global').exists())

    def test_orphan_backup_and_symlink_conflict(self):
        (self.root / 'AGENTS.bak.md').symlink_to('missing')
        with self.assertRaisesRegex(ValueError, 'conflict'):
            projects.install_scope(self.root, 'project')
        self.assertFalse((self.root / 'AGENTS.md').exists())

    def test_project_workspace_does_not_touch_root(self):
        home = self.root / 'cos'
        root = self.root / 'project'
        root.mkdir()
        (root / 'AGENTS.md').write_text('owner')
        p = projects.Project('p', 'P', root, home / 'projects/p.md')
        directory = projects.prepare_workspace(home, p)
        self.assertEqual((root / 'AGENTS.md').read_text(), 'owner')
        self.assertEqual((directory / 'AGENTS.md').read_bytes(), (projects.HOME_TEMPLATE / 'AGENTS.project.md').read_bytes())
        prompt = start.target(home, p, {}, {})[2]
        for path in (directory / 'AGENTS.md', home / 'AGENTS.cos.md', root / 'AGENTS.cos.md', root / '.cos/project.toml'):
            self.assertIn(str(path), prompt)
        self.assertNotIn('RECOMMENDED.md', prompt)
