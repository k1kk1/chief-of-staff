import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

from cos_orchestrator.rule_placement import place_rules, recover_marker
import cos_orchestrator.rule_placement as placement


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

    def test_scope_file_conflicts_never_modify_anything(self):
        for scope in ('global', 'project'):
            for existing_scope in ('global', 'project'):
                for choice in ('replace', 'append'):
                    for kind in ('empty', 'regular', 'link', 'broken-link'):
                        for target_exists in (False, True):
                            with self.subTest(scope=scope, existing_scope=existing_scope,
                                              choice=choice, kind=kind, target_exists=target_exists), tempfile.TemporaryDirectory() as tmp:
                                root = Path(tmp)
                                target = root / 'AGENTS.md'
                                if target_exists:
                                    target.write_bytes(b'owner\xff')
                                scope_file = root / f'AGENTS.{existing_scope}.md'
                                if kind == 'empty':
                                    scope_file.write_bytes(b'')
                                elif kind == 'regular':
                                    scope_file.write_bytes(b'owner scope')
                                elif kind == 'link':
                                    (root / 'linked-owner').write_bytes(b'linked owner')
                                    scope_file.symlink_to('linked-owner')
                                else:
                                    scope_file.symlink_to('missing')
                                def snapshot():
                                    return {p.name: ('link', os.readlink(p)) if p.is_symlink()
                                            else ('file', p.read_bytes(), stat.S_IMODE(p.stat().st_mode))
                                            for p in root.iterdir()}
                                before = snapshot()
                                result = place_rules(root, scope, 'scope', '', choice=choice)
                                self.assertEqual(result.status, 'conflict')
                                self.assertEqual(snapshot(), before)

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

    def test_each_create_failure_keeps_original_or_snapshot(self):
        for fail_at in range(1, 5):
            with self.subTest(fail_at=fail_at), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                target = root / 'AGENTS.md'
                target.write_bytes(b'owner')
                real_create = placement._create
                calls = 0
                def failing_create(*args, **kwargs):
                    nonlocal calls
                    calls += 1
                    if calls == fail_at:
                        raise OSError('simulated create failure')
                    return real_create(*args, **kwargs)
                with patch.object(placement, '_create', side_effect=failing_create):
                    result = place_rules(root, 'project', 'scope', '', choice='replace')
                self.assertEqual(result.status, 'error' if fail_at < 4 else 'committed_needs_recovery')
                if fail_at < 4:
                    self.assertEqual(target.read_bytes(), b'owner')
                else:
                    self.assertEqual(target.read_bytes(), b'scope')
                if fail_at > 1:
                    self.assertEqual((Path(result.recovery) / 'AGENTS.md').read_bytes(), b'owner')

    def test_sync_and_replace_failures_leave_original(self):
        for operation in ('fsync', 'replace'):
            with self.subTest(operation=operation), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / 'AGENTS.md').write_bytes(b'owner')
                with patch.object(placement.os, operation, side_effect=OSError('simulated')):
                    result = place_rules(root, 'project', 'scope', '', choice='replace')
                self.assertEqual(result.status, 'error')
                self.assertEqual((root / 'AGENTS.md').read_bytes(), b'owner')

    def test_partial_write_and_append_output_failure(self):
        for name in ('AGENTS.md', 'AGENTS.project.md'):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                target = root / 'AGENTS.md'
                target.write_bytes(b'owner')
                real_create = placement._create
                def partial(path, data, mode=None):
                    if Path(path).name == name and Path(path) != target:
                        with open(path, 'xb') as stream:
                            stream.write(data[:1])
                        raise OSError('partial write')
                    return real_create(path, data, mode)
                with patch.object(placement, '_create', side_effect=partial):
                    result = place_rules(root, 'project', 'scope', '', choice='append')
                self.assertEqual(result.status, 'error')
                self.assertEqual(target.read_bytes(), b'owner')

    def test_concurrent_replacement_is_not_moved_or_overwritten(self):
        self.target.write_bytes(b'owner')
        real_create = placement._create
        def replacing_create(path, *args, **kwargs):
            real_create(path, *args, **kwargs)
            if Path(path).name == 'new-AGENTS.md':
                other = self.root / 'other'
                other.write_bytes(b'third party')
                os.replace(other, self.target)
        with patch.object(placement, '_create', side_effect=replacing_create):
            result = self.place(choice='replace')
        self.assertEqual(result.status, 'conflict')
        self.assertEqual(self.target.read_bytes(), b'third party')
        self.assertEqual((self.root / 'AGENTS.bak.md').read_bytes(), b'owner')

    def test_old_descriptor_cannot_change_backup(self):
        self.target.write_bytes(b'owner')
        fd = os.open(self.target, os.O_WRONLY)
        try:
            result = self.place(choice='replace')
            os.write(fd, b'later')
        finally:
            os.close(fd)
        self.assertEqual(result.status, 'replaced')
        self.assertEqual((self.root / 'AGENTS.bak.md').read_bytes(), b'owner')
        self.assertEqual((Path(result.recovery) / 'AGENTS.md').read_bytes(), b'owner')

    def test_marker_failure_and_recovery_for_each_operation(self):
        for operation in ('created', 'replace', 'append'):
            with self.subTest(operation=operation), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                if operation != 'created':
                    (root / 'AGENTS.md').write_bytes(b'owner')
                real_create = placement._create
                def fail_marker(path, *args, **kwargs):
                    if Path(path).name == '.cos-rule-placement-project':
                        raise OSError('marker failure')
                    return real_create(path, *args, **kwargs)
                with patch.object(placement, '_create', side_effect=fail_marker):
                    result = place_rules(root, 'project', 'scope', '', choice=None if operation == 'created' else operation)
                self.assertEqual(result.status, 'committed_needs_recovery')
                self.assertEqual(recover_marker(root, 'project', 'wrong', result).status, 'conflict')
                self.assertEqual(recover_marker(root, 'project', 'scope', result).status, 'unchanged')
                self.assertEqual(place_rules(root, 'project', 'scope', '').status, 'unchanged')

    def test_recovery_refuses_changed_backup_target_and_partial_marker(self):
        for changed in ('backup', 'target', 'marker', 'extra'):
            with self.subTest(changed=changed), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / 'AGENTS.md').write_bytes(b'owner')
                real_create = placement._create
                def fail_marker(path, *args, **kwargs):
                    if Path(path).name == '.cos-rule-placement-project':
                        raise OSError('marker failure')
                    return real_create(path, *args, **kwargs)
                with patch.object(placement, '_create', side_effect=fail_marker):
                    result = place_rules(root, 'project', 'scope', '', choice='append')
                names = {'backup': 'AGENTS.bak.md', 'target': 'AGENTS.md',
                         'marker': '.cos-rule-placement-project', 'extra': 'AGENTS.project.md'}
                changed_file = root / names[changed]
                changed_file.write_bytes(b'other')
                self.assertEqual(recover_marker(root, 'project', 'scope', result).status, 'conflict')
                self.assertEqual(changed_file.read_bytes(), b'other')

    def test_recovery_marker_failure_remains_retryable(self):
        real_create = placement._create
        def fail_marker(path, *args, **kwargs):
            if Path(path).name == '.cos-rule-placement-project':
                raise OSError('marker failure')
            return real_create(path, *args, **kwargs)
        with patch.object(placement, '_create', side_effect=fail_marker):
            result = self.place()
            retry = recover_marker(self.root, 'project', 'scope\n', result)
        self.assertEqual(retry.status, 'committed_needs_recovery')
        self.assertEqual(recover_marker(self.root, 'project', 'scope\n', retry).status, 'unchanged')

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
