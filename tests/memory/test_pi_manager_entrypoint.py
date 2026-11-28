import json
import os
import subprocess
import tempfile
import shutil
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / ".aidd/scripts/pi-manager.sh"


class PiManagerEntrypointTests(unittest.TestCase):
    def setup_home(self, home: Path, *, originals: bool) -> None:
        if originals:
            skill = home / ".claude/skills/aidd-dev/SKILL.md"
            adapter = home / ".claude/skills/aidd-setup/references/adapters.md"
            skill.parent.mkdir(parents=True)
            adapter.parent.mkdir(parents=True)
            skill.write_text("generic aidd root")
            adapter.write_text("pi orca adapter")

    def test_launch_prompt_loads_originals_and_preserves_user_instruction(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            home = tmp_path / "home"
            home.mkdir()
            self.setup_home(home, originals=True)
            bin_dir = tmp_path / "bin"
            bin_dir.mkdir()
            record = tmp_path / "calls.jsonl"
            fake_orca = bin_dir / "orca"
            fake_orca.write_text(
                "#!/usr/bin/env python3\n"
                "import json, os, sys\n"
                "with open(os.environ['ORCA_CALLS'], 'a') as f: f.write(json.dumps(sys.argv[1:])+'\\n')\n"
                "if sys.argv[1:3] == ['agent', 'list']: print('{\"result\":{\"agents\":[]}}')\n"
                "elif sys.argv[1:3] == ['agent', 'launch']:\n"
                " print('{\"result\":{\"outcome\":{\"kind\":\"structured\",\"sessionId\":\"s1\",\"handle\":\"h1\"}}}')\n"
            )
            fake_orca.chmod(0o755)
            env = dict(os.environ, HOME=str(home), PATH=f"{bin_dir}:{os.environ['PATH']}", ORCA_CALLS=str(record))
            result = subprocess.run(["bash", str(SCRIPT), "AIDD-108: resume now"], cwd=ROOT, env=env, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            calls = [json.loads(line) for line in record.read_text().splitlines()]
            launch = calls[1]
            self.assertEqual(launch[:2], ["agent", "launch"])
            prompt = launch[launch.index("--prompt") + 1]
            self.assertIn(str(home / ".claude/skills/aidd-dev/SKILL.md"), prompt)
            self.assertIn(str(home / ".claude/skills/aidd-setup/references/adapters.md"), prompt)
            self.assertIn(str(ROOT / "AGENTS.md"), prompt)
            self.assertIn(str(ROOT / ".aidd/config/agents/README.md"), prompt)
            self.assertIn(str(ROOT / ".aidd/config/agents/pi/settings.json"), prompt)
            for role in ("aidd_dev_mid", "aidd_dev_junior", "aidd_designer", "aidd_reviewer"):
                self.assertIn(str(ROOT / f".aidd/config/agents/pi/{role}.json"), prompt)
            self.assertNotIn(".claude/agents/", prompt)
            self.assertNotIn(".codex/agents/", prompt)
            self.assertIn("AIDD-108: resume now", prompt)
            self.assertNotIn("/skill:aidd-dev-pi", prompt)
            self.assertIn("--agent", launch)
            self.assertIn("--worktree", launch)
            self.assertIn("--focus", launch)
            self.assertEqual(result.stdout, '{"result":{"outcome":{"kind":"structured","sessionId":"s1","handle":"h1"}}}\n')

    def test_missing_pi_role_config_fails_before_orca_launch(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            home = tmp_path / "home"
            home.mkdir()
            self.setup_home(home, originals=True)
            repo = tmp_path / "repo"
            scripts = repo / ".aidd/scripts"
            scripts.mkdir(parents=True)
            shutil.copy2(SCRIPT, scripts / "pi-manager.sh")
            shutil.copy2(ROOT / ".aidd/scripts/pi_manager_naming.py", scripts / "pi_manager_naming.py")
            (repo / "AGENTS.md").write_text("rules")
            config = repo / ".aidd/config/agents"
            (config / "pi").mkdir(parents=True)
            (config / "README.md").write_text("settings guide")
            (config / "pi/settings.json").write_text("{}")
            bin_dir = tmp_path / "bin"
            bin_dir.mkdir()
            marker = tmp_path / "called"
            fake_orca = bin_dir / "orca"
            fake_orca.write_text(f"#!/bin/sh\\ntouch '{marker}'\\n")
            fake_orca.chmod(0o755)
            env = dict(os.environ, HOME=str(home), PATH=f"{bin_dir}:{os.environ['PATH']}")
            result = subprocess.run(["bash", str(scripts / "pi-manager.sh"), "resume"], cwd=repo, env=env, text=True, capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("aidd_dev_mid.json", result.stderr)
            self.assertFalse(marker.exists())

    def test_missing_original_fails_before_orca_launch(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            home = tmp_path / "home"
            home.mkdir()
            self.setup_home(home, originals=False)
            bin_dir = tmp_path / "bin"
            bin_dir.mkdir()
            marker = tmp_path / "called"
            fake_orca = bin_dir / "orca"
            fake_orca.write_text(f"#!/bin/sh\ntouch '{marker}'\n")
            fake_orca.chmod(0o755)
            env = dict(os.environ, HOME=str(home), PATH=f"{bin_dir}:{os.environ['PATH']}")
            result = subprocess.run(["bash", str(SCRIPT), "resume"], cwd=ROOT, env=env, text=True, capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("required AIDD source", result.stderr)
            self.assertIn("launch was not started", result.stderr)
            self.assertFalse(marker.exists())


if __name__ == "__main__":
    unittest.main()
