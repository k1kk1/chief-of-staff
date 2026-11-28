#!/usr/bin/env python3
"""Render AIDD role files into a caller-provided empty directory; never installs them."""
from __future__ import annotations

import argparse
import json
import os
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ROLES = ('aidd_dev_mid', 'aidd_dev_junior', 'aidd_reviewer', 'aidd_designer')


def resolve_kit_root(explicit: Path | None) -> Path:
    if explicit is not None:
        candidates = [explicit]
    elif os.environ.get('AIDD_SETUP_KIT_ROOT'):
        candidates = [Path(os.environ['AIDD_SETUP_KIT_ROOT'])]
    else:
        candidates = [Path.home() / base / 'aidd-setup/assets/kit'
                      for base in ('.claude/skills', '.codex/skills', '.agents/skills')]
    for candidate in candidates:
        root = candidate.expanduser().resolve()
        if all((root / f'.{runtime}/agents/{role}.{suffix}').is_file()
               for runtime, suffix in (('codex', 'toml'), ('claude', 'md'))
               for role in ROLES):
            return root
    locations = ', '.join(str(path.expanduser()) for path in candidates)
    raise FileNotFoundError(
        f'AIDD setup kit not found or incomplete ({locations}); install aidd-setup or pass '
        '--kit-root / set AIDD_SETUP_KIT_ROOT')


def render(output: Path, kit_root: Path) -> None:
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise FileExistsError(f'output must be a new or empty directory: {output}')
    output.mkdir(parents=True, exist_ok=True)
    configs = ROOT / '.aidd/config/agents'
    for role in ROLES:
        codex_source = kit_root / f'.codex/agents/{role}.toml'
        codex_base = tomllib.loads(codex_source.read_text())
        codex_project = tomllib.loads((configs / f'codex/{role}.toml').read_text())
        codex_base['model'] = codex_project['model']
        codex_base['model_reasoning_effort'] = codex_project['model_reasoning_effort']
        codex_path = output / '.codex/agents' / f'{role}.toml'
        codex_path.parent.mkdir(parents=True, exist_ok=True)
        codex_path.write_text(codex_source.read_text().replace(
            f'model = "{tomllib.loads(codex_source.read_text())["model"]}"',
            f'model = "{codex_base["model"]}"').replace(
            f'model_reasoning_effort = "{tomllib.loads(codex_source.read_text())["model_reasoning_effort"]}"',
            f'model_reasoning_effort = "{codex_base["model_reasoning_effort"]}"'))

        claude_source = kit_root / f'.claude/agents/{role}.md'
        claude_src = claude_source.read_text()
        project_md = (configs / f'claude/{role}.md').read_text()
        front = project_md.split('---', 2)[1]
        body = claude_src.split('---', 2)[2]
        claude_path = output / '.claude/agents' / f'{role}.md'
        claude_path.parent.mkdir(parents=True, exist_ok=True)
        claude_path.write_text(f'---{front}---{body}')

        pi_project = json.loads((configs / f'pi/{role}.json').read_text())
        pi = {'name': role, 'model': pi_project['model'],
              'reasoning_effort': pi_project['reasoning_effort'],
              'role_source': f'../../.claude/agents/{role}.md',
              'instructions': codex_source.read_text().split('developer_instructions = """', 1)[1].split('"""', 1)[0].strip(),
              'read_only': role == 'aidd_reviewer'}
        pi_path = output / '.pi/agents' / f'{role}.json'
        pi_path.parent.mkdir(parents=True, exist_ok=True)
        pi_path.write_text(json.dumps(pi, ensure_ascii=False, indent=2) + '\n')


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True, help='empty temporary/output directory (never installed)')
    parser.add_argument('--kit-root', type=Path, help='aidd-setup assets/kit directory; overrides AIDD_SETUP_KIT_ROOT')
    args = parser.parse_args()
    try:
        kit_root = resolve_kit_root(args.kit_root)
        render(args.output.resolve(), kit_root)
    except (FileExistsError, OSError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
