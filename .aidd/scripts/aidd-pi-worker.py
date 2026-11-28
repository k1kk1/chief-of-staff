#!/usr/bin/env python3
"""Launch an AIDD role as a supervised Pi worker through Orca."""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = ROOT / '.aidd/config/agents/pi'
GENERATOR = ROOT / '.aidd/scripts/setup-agent-config.py'
ROLES = ('aidd_dev_mid', 'aidd_dev_junior', 'aidd_reviewer', 'aidd_designer')


def load_kit_resolver():
    spec = importlib.util.spec_from_file_location('setup_agent_config', GENERATOR)
    if spec is None or spec.loader is None:
        raise RuntimeError(f'cannot load kit resolver: {GENERATOR}')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.resolve_kit_root


def build_prompt(role: str, task: str, kit_root: Path) -> str:
    role_file = kit_root / '.claude/agents' / f'{role}.md'
    if not role_file.is_file():
        raise FileNotFoundError(f'role source missing: {role_file}')
    role_body = role_file.read_text().split('---', 2)
    if len(role_body) != 3 or not role_body[2].strip():
        raise ValueError(f'role source has no body after frontmatter: {role_file}')
    config = json.loads((CONFIG_DIR / f'{role}.json').read_text())
    readonly_note = ('READ-ONLY REVIEW: do not edit, format, fix files, or run state-changing tests. '
                     'This is an instruction-only restriction, not technically enforced.') if config.get('read_only') else ''
    return (f'AIDD role: {role}\nFollow this role body:\n{role_body[2].strip()}\n\n'
            f'{readonly_note}\nTask:\n{task.strip()}\n\n'
            f'Return to {config["return_to"]}; include conclusion, completed stages, file:line, '
            'changes, commands/results, unverified items, and risks.')


def build_launch(role: str, from_handle: str, spec_file: Path, worktree: str,
                 ticket: str, orca: str = 'orca') -> list[str]:
    if role not in ROLES:
        raise ValueError(f'unknown AIDD role: {role}')
    if not from_handle.strip():
        raise ValueError('--from must be non-empty')
    if not worktree.strip() or worktree in {'current', 'active', 'new-child', 'new-top-level'}:
        raise ValueError('--worktree must explicitly identify an existing ticket worktree')
    if not ticket.strip():
        raise ValueError('--ticket must be non-empty')
    config_path = CONFIG_DIR / f'{role}.json'
    config = json.loads(config_path.read_text())
    required = ('orca_agent_id', 'model', 'reasoning_effort', 'read_only', 'return_to')
    missing = [field for field in required if field not in config]
    if missing:
        raise ValueError(f'{config_path} missing fields: {", ".join(missing)}')
    if (not isinstance(config['orca_agent_id'], str) or not config['orca_agent_id'].strip()
            or not isinstance(config['model'], str) or '/' not in config['model']
            or config['reasoning_effort'] not in {'off', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'}
            or not isinstance(config['read_only'], bool)
            or not isinstance(config['return_to'], str) or not config['return_to'].strip()):
        raise ValueError(f'{config_path} contains invalid Orca launch settings')
    return [orca, 'orchestration', 'worker-start', '--from', from_handle,
            '--spec-file', str(spec_file), '--worktree', worktree, '--agent', config['orca_agent_id'],
            '--model', config['model'], '--effort', config['reasoning_effort'],
            '--task-title', f'Worker | {ticket} {role}']


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--role', required=True, choices=ROLES)
    parser.add_argument('--from', dest='from_handle', required=True, help='Manager Orca session/handle')
    parser.add_argument('--task-file', type=Path, required=True, help='file containing worker task brief')
    parser.add_argument('--ticket', required=True, help='ticket ID used in the Orca worker title')
    parser.add_argument('--worktree', required=True, help='exact selector for the existing ticket child worktree')
    parser.add_argument('--kit-root', type=Path, help='aidd-setup kit; also AIDD_SETUP_KIT_ROOT')
    parser.add_argument('--orca', default='orca', help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    temporary_spec: Path | None = None
    try:
        kit_root = load_kit_resolver()(args.kit_root)
        task = args.task_file.read_text()
        prompt = build_prompt(args.role, task, kit_root)
        fd, name = tempfile.mkstemp(prefix='aidd-pi-worker-', suffix='.md')
        temporary_spec = Path(name)
        os.chmod(temporary_spec, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(prompt)
        command = build_launch(args.role, args.from_handle, temporary_spec,
                               args.worktree, args.ticket, args.orca)
        result = subprocess.run(command, check=False)
        return result.returncode
    except (OSError, ValueError, json.JSONDecodeError, RuntimeError) as exc:
        parser.error(str(exc))
    finally:
        if temporary_spec is not None:
            temporary_spec.unlink(missing_ok=True)
    return 2


if __name__ == '__main__':
    raise SystemExit(main())
