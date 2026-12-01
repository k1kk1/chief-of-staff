import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

from cos_orchestrator.rule_placement import place_rules


class PlacementTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.target = self.root / 'AGENTS.md'

    def place(self, scope='project', choice=None):
        return place_rules(self.root, scope, 'scope\n', 'personal\n', choice=choice)

    def test_new_and_repeat(self):
        self.assertEqual(self.place().status, 'created')
        self.assertEqual(self.target.read_bytes(), b'scope\n')
        self.assertEqual(self.place().status, 'unchanged')
        self.assertFalse((self.root / 'AGENTS.bak.md').exists())

    def test_existing_identical_is_not_adopted(self):
        self.target.write_text('scope\n')
        self.assertEqual(self.place().status, 'choice_required')

    def test_choices_and_repeat_preserve_bytes_and_mode(self):
        for choice in ('replace', 'append'):
            with self.subTest(choice=choice), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                target = root / 'AGENTS.md'
                target.write_bytes(b'original\xff')
                target.chmod(0o640)
                result = place_rules(root, 'global', 'scope\n', '', choice=choice)
                self.assertEqual(result.status, choice + ('d' if choice == 'replace' else 'ed'))
                self.assertEqual((root / 'AGENTS.bak.md').read_bytes(), b'original\xff')
                self.assertEqual((Path(result.recovery) / 'AGENTS.md').read_bytes(), b'original\xff')
                self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o640)
                if choice == 'append':
                    self.assertTrue(target.read_bytes().startswith(b'original\xff\n'))
                    self.assertEqual((root / 'AGENTS.global.md').read_text(), 'scope\n')
                else:
                    self.assertEqual(target.read_text(), 'scope\n')
                self.assertEqual(place_rules(root, 'global', 'scope\n', '', choice=choice).status, 'unchanged')

    def test_empty_and_warnings(self):
        self.target.write_bytes(b'')
        self.assertEqual(self.place(choice='append').status, 'appended')
        self.assertEqual((self.root / 'AGENTS.bak.md').read_bytes(), b'')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'AGENTS.md').write_text('Read RECOMMENDED.md and AGENTS.local.md')
            self.assertTrue(place_rules(root, 'project', 'x', '').warnings)

    def test_conflicts_and_broken_symlinks(self):
        for name in ('AGENTS.bak.md', 'AGENTS.project.md', '.cos-rule-placement-project'):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / 'AGENTS.md').write_text('owner')
                (root / name).symlink_to('missing')
                self.assertEqual(place_rules(root, 'project', 'x', '', choice='append').status, 'conflict')
                self.assertEqual((root / 'AGENTS.md').read_text(), 'owner')
                self.assertTrue((root / name).is_symlink())
        self.target.symlink_to('missing')
        self.assertEqual(self.place().status, 'conflict')

    def test_failure_retains_original(self):
        self.target.write_bytes(b'owner')
        with patch('cos_orchestrator.rule_placement.os.link', side_effect=OSError('simulated')):
            result = self.place(choice='replace')
        self.assertEqual(result.status, 'error')
        self.assertEqual((Path(result.recovery) / 'AGENTS.md').read_bytes(), b'owner')

    def test_scopes_are_distinct(self):
        self.target.write_text('owner')
        self.assertEqual(self.place('global', 'append').status, 'appended')
        # A shared backup must never be overwritten by a second scope.
        self.assertEqual(self.place('project', 'append').status, 'conflict')
        self.assertEqual((self.root / 'AGENTS.bak.md').read_text(), 'owner')
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(place_rules(tmp, 'project', 'scope\n', '').status, 'created')

    def test_unrelated_structure_is_untouched(self):
        (self.root / 'subdir').mkdir()
        (self.root / 'subdir' / 'owner').write_text('keep')
        self.assertEqual(self.place().status, 'created')
        self.assertEqual((self.root / 'subdir' / 'owner').read_text(), 'keep')


if __name__ == '__main__':
    unittest.main()
