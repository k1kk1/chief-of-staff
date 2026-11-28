from __future__ import annotations

import importlib.util
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / '.aidd/scripts/aidd-pi-worker.py'
ROLES = ('aidd_dev_mid', 'aidd_dev_junior', 'aidd_reviewer', 'aidd_designer')
spec = importlib.util.spec_from_file_location('aidd_pi_worker', SCRIPT)
worker = importlib.util.module_from_spec(spec)
assert spec and spec.loader
spec.loader.exec_module(worker)


class AiddPiWorkerTests(unittest.TestCase):
    def make_kit(self, root: Path, role: str = 'aidd_dev_mid') -> Path:
        source = root / '.claude/agents' / f'{role}.md'
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text(f'---\nname: {role}\nmodel: ignored\n---\nROLE BODY {role}\n')
        return root

    def test_launch_command_uses_configured_pi_options_and_role_body(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            kit = self.make_kit(Path(tmp))
            for role in ROLES:
                config = json.loads((ROOT / '.aidd/config/agents/pi' / f'{role}.json').read_text())
                source = kit / '.claude/agents' / f'{role}.md'
                source.write_text(f'---\nname: {role}\n---\nBODY {role}\n')
                prompt = worker.build_prompt(role, 'Do the scoped task', kit)
                spec_file = Path(tmp) / f'{role}.spec'
                command = worker.build_launch(role, 'manager-session', spec_file,
                                              'identity:wt2:local:ticket', 'AIDD-123')
                self.assertEqual(command[:5], ['orca', 'orchestration', 'worker-start', '--from', 'manager-session'])
                self.assertEqual(command[command.index('--worktree') + 1], 'identity:wt2:local:ticket')
                self.assertEqual(command[command.index('--task-title') + 1], f'Worker | AIDD-123 {role}')
                self.assertEqual(command[command.index('--agent') + 1], config['orca_agent_id'])
                self.assertEqual(command[command.index('--model') + 1], config['model'])
                self.assertEqual(command[command.index('--effort') + 1], config['reasoning_effort'])
                self.assertEqual(command[command.index('--spec-file') + 1], str(spec_file))
                self.assertIn(f'BODY {role}', prompt)
                self.assertIn(config['return_to'], prompt)
                self.assertEqual('READ-ONLY REVIEW' in prompt, config['read_only'])

    def test_cli_uses_private_spec_file_and_cleans_it_after_mocked_orca(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            kit = self.make_kit(Path(tmp))
            task_file = Path(tmp) / 'task.md'
            task_file.write_text('Do task')
            completed = subprocess.CompletedProcess(args=[], returncode=0)
            captured = {}

            def mocked_orca(argv, check, **kwargs):
                if argv[1:3] == ['worktree', 'show']:
                    captured['show_argv'] = argv
                    return subprocess.CompletedProcess(args=argv, returncode=0, stdout=json.dumps({
                        'ok': True, 'result': {'worktree': {
                            'isMainWorktree': False, 'parentWorktreeId': 'parent',
                            'address': {'worktree': 'identity:wt2:local:ticket'}}}}))
                spec_file = Path(argv[argv.index('--spec-file') + 1])
                captured['path'] = spec_file
                captured['content'] = spec_file.read_text()
                captured['mode'] = spec_file.stat().st_mode & 0o777
                captured['argv'] = argv
                self.assertTrue(spec_file.exists())
                return completed

            with patch.object(worker, 'load_kit_resolver', return_value=lambda _root: kit), \
                 patch.object(worker.subprocess, 'run', side_effect=mocked_orca) as run:
                code = worker.main(['--role', 'aidd_dev_mid', '--from', 'mgr', '--ticket', 'AIDD-123', '--worktree', 'id:repo::/ticket', '--task-file', str(task_file), '--orca', 'mock-orca'])
            self.assertEqual(code, 0)
            argv = captured['argv']
            self.assertEqual(argv[0], 'mock-orca')
            self.assertEqual(captured['show_argv'], ['mock-orca', 'worktree', 'show', '--worktree', 'id:repo::/ticket', '--json'])
            self.assertEqual(argv[argv.index('--worktree') + 1], 'identity:wt2:local:ticket')
            self.assertEqual(argv[argv.index('--agent') + 1], 'pi')
            self.assertIn('--spec-file', argv)
            self.assertNotIn('--spec', argv)
            self.assertIn('ROLE BODY aidd_dev_mid', captured['content'])
            self.assertIn('Do task', captured['content'])
            self.assertEqual(captured['mode'], 0o600)
            self.assertFalse(captured['path'].exists())
            self.assertEqual(run.call_count, 2)

    def test_temp_spec_is_cleaned_when_mocked_orca_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            kit = self.make_kit(Path(tmp))
            task_file = Path(tmp) / 'task.md'
            task_file.write_text('Do task')
            paths = []

            def failing_orca(argv, check, **kwargs):
                if argv[1:3] == ['worktree', 'show']:
                    return subprocess.CompletedProcess(args=argv, returncode=0, stdout=json.dumps({
                        'ok': True, 'result': {'worktree': {
                            'isMainWorktree': False, 'parentWorktreeId': 'parent',
                            'address': {'worktree': 'identity:wt2:local:ticket'}}}}), stderr='')
                paths.append(Path(argv[argv.index('--spec-file') + 1]))
                raise OSError('mock failure')

            with patch.object(worker, 'load_kit_resolver', return_value=lambda _root: kit), \
                 patch.object(worker.subprocess, 'run', side_effect=failing_orca), \
                 self.assertRaises(SystemExit):
                worker.main(['--role', 'aidd_dev_mid', '--from', 'mgr', '--ticket', 'AIDD-123', '--worktree', 'id:repo::/ticket', '--task-file', str(task_file)])
            self.assertEqual(len(paths), 1)
            self.assertFalse(paths[0].exists())

    def test_ambiguous_or_new_worktree_is_rejected(self) -> None:
        for selector in ('', 'current', 'active', 'new-child', 'new-top-level', ' identity:x', 'identity:x ', 'identity:wt2:local:with space'):
            with self.subTest(selector=selector), self.assertRaises(ValueError):
                worker.resolve_worktree(selector)

    def test_worktree_resolution_fails_closed(self) -> None:
        valid = {'ok': True, 'result': {'worktree': {
            'isMainWorktree': False, 'parentWorktreeId': 'parent',
            'address': {'worktree': 'identity:wt2:local:child'}}}}
        invalid_responses = [
            {'ok': True, 'result': {'worktree': {'isMainWorktree': True}}},
            {'ok': True, 'result': {'worktree': {
                'isMainWorktree': False, 'parentWorktreeId': None,
                'address': {'worktree': 'identity:wt2:local:x'}}}},
            {'ok': True, 'result': {'worktree': {
                'isMainWorktree': False, 'parentWorktreeId': 'parent',
                'address': {'worktree': 'id:repo::/child'}}}},
            {'ok': True, 'result': {'worktree': {
                'isMainWorktree': 'false', 'parentWorktreeId': 'parent',
                'address': {'worktree': 'identity:wt2:local:x'}}}},
        ]
        for payload in invalid_responses:
            with self.subTest(payload=payload), patch.object(
                    worker.subprocess, 'run', return_value=subprocess.CompletedProcess(
                        args=[], returncode=0, stdout=json.dumps(payload), stderr='')):
                with self.assertRaises(ValueError):
                    worker.resolve_worktree('name:main')
        for stdout, returncode in (('{bad', 0), ('{}', 1)):
            with self.subTest(stdout=stdout, returncode=returncode), patch.object(
                    worker.subprocess, 'run', return_value=subprocess.CompletedProcess(
                        args=[], returncode=returncode, stdout=stdout, stderr='')):
                with self.assertRaises(ValueError):
                    worker.resolve_worktree('id:repo::/unknown')
        with patch.object(worker.subprocess, 'run', side_effect=OSError('orca unavailable')):
            with self.assertRaises(OSError):
                worker.resolve_worktree('id:repo::/child')
        with patch.object(worker.subprocess, 'run', return_value=subprocess.CompletedProcess(
                args=[], returncode=0, stdout=json.dumps(valid), stderr='')):
            self.assertEqual(worker.resolve_worktree('id:repo::/child'), 'identity:wt2:local:child')

    def test_unresolved_worktree_never_starts_worker(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            kit = self.make_kit(Path(tmp))
            task_file = Path(tmp) / 'task.md'
            task_file.write_text('Do task')
            for response in (
                    subprocess.CompletedProcess(args=[], returncode=0, stdout=json.dumps({
                        'ok': True, 'result': {'worktree': {'isMainWorktree': True}}}), stderr=''),
                    subprocess.CompletedProcess(args=[], returncode=1, stdout='', stderr='lookup failed')):
                with self.subTest(response=response), \
                     patch.object(worker, 'load_kit_resolver', return_value=lambda _root: kit), \
                     patch.object(worker.subprocess, 'run', return_value=response) as run, \
                     self.assertRaises(SystemExit):
                    worker.main(['--role', 'aidd_dev_mid', '--from', 'mgr', '--ticket', 'AIDD-123',
                                 '--worktree', 'name:main', '--task-file', str(task_file)])
                self.assertEqual(run.call_count, 1)
                self.assertEqual(run.call_args.args[0][1:3], ['worktree', 'show'])

    def test_missing_role_source_fails_before_launch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileNotFoundError):
                worker.build_prompt('aidd_reviewer', 'review', Path(tmp))

    def test_missing_role_config_fails_clearly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            kit = self.make_kit(Path(tmp))
            with patch.object(worker, 'CONFIG_DIR', Path(tmp) / 'missing-config'):
                with self.assertRaises(FileNotFoundError):
                    worker.build_prompt('aidd_dev_mid', 'task', kit)


if __name__ == '__main__':
    unittest.main()
