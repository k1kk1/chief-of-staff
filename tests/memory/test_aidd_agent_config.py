from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import tomllib
import os
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / '.aidd/scripts/setup-agent-config.py'
ROLES = ('aidd_dev_mid', 'aidd_dev_junior', 'aidd_reviewer', 'aidd_designer')


class AgentConfigGenerationTests(unittest.TestCase):
    def make_kit(self, root: Path) -> Path:
        for role in ROLES:
            codex = root / '.codex/agents' / f'{role}.toml'
            codex.parent.mkdir(parents=True, exist_ok=True)
            codex.write_text(f'''name = "{role}"
description = "Fixture"
model = "base-model"
model_reasoning_effort = "low"
developer_instructions = """Fixture role instructions"""
''')
            claude = root / '.claude/agents' / f'{role}.md'
            claude.parent.mkdir(parents=True, exist_ok=True)
            claude.write_text(f'''---
name: {role}
description: Fixture
model: base-model
effort: low
---
Fixture role instructions
''')
        return root

    def run_generator(self, output: Path, *, kit_root: Path | None = None,
                      env_root: Path | None = None) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env.pop('AIDD_SETUP_KIT_ROOT', None)
        if env_root is not None:
            env['AIDD_SETUP_KIT_ROOT'] = str(env_root)
        command = [sys.executable, str(SCRIPT), '--output', str(output)]
        if kit_root is not None:
            command.extend(['--kit-root', str(kit_root)])
        return subprocess.run(command, text=True, capture_output=True, env=env)

    def test_generates_native_role_configs_without_touching_repo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            kit = self.make_kit(tmp_path / 'fixture-kit')
            out = tmp_path / 'generated'
            result = self.run_generator(out, kit_root=kit)
            self.assertEqual(result.returncode, 0, result.stderr)
            for role in ROLES:
                codex = tomllib.loads((out / '.codex/agents' / f'{role}.toml').read_text())
                local_codex = tomllib.loads((ROOT / '.aidd/config/agents/codex' / f'{role}.toml').read_text())
                self.assertEqual(codex['model'], local_codex['model'])
                self.assertEqual(codex['model_reasoning_effort'], local_codex['model_reasoning_effort'])
                self.assertIn('Fixture role instructions', codex['developer_instructions'])
                claude = (out / '.claude/agents' / f'{role}.md').read_text()
                self.assertIn('model:', claude)
                self.assertIn('effort:', claude)
                pi = json.loads((out / '.pi/agents' / f'{role}.json').read_text())
                source_pi = json.loads((ROOT / '.aidd/config/agents/pi' / f'{role}.json').read_text())
                self.assertEqual(pi['read_only'], role == 'aidd_reviewer')
                self.assertTrue(pi['model'].startswith('openai/'))
                self.assertEqual(pi['model'], source_pi['model'])
                self.assertTrue(pi['instructions'])

    def test_refuses_nonempty_output_and_preserves_existing_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            kit = self.make_kit(root / 'fixture-kit')
            out = root / 'existing'
            out.mkdir()
            marker = out / 'keep'
            marker.write_text('preserve')
            result = self.run_generator(out, kit_root=kit)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('output must be a new or empty directory', result.stderr)
            self.assertEqual(marker.read_text(), 'preserve')
            self.assertEqual(list(out.iterdir()), [marker])

    def test_accepts_empty_output_directory_and_env_kit_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            kit = self.make_kit(root / 'fixture-kit')
            out = root / 'empty'
            out.mkdir()
            self.assertEqual(self.run_generator(out, env_root=kit).returncode, 0)

    def test_missing_kit_fails_clearly_without_creating_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / 'output'
            missing = root / 'missing-kit'
            result = self.run_generator(out, kit_root=missing)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('AIDD setup kit not found', result.stderr)
            self.assertFalse(out.exists())


if __name__ == '__main__':
    unittest.main()
