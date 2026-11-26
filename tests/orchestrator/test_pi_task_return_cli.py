"""Manager CLI connects a Pi return to a task's verified outcome."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from cos_orchestrator.task_workspace import create_task, record_launch, reserve_launch

ROOT = Path(__file__).resolve().parents[2]
CLI = ["-m", "cos_orchestrator.pi_task_return"]
BRIEF = {"Goal": "one result", "Context": "synthetic", "Constraints": "read only", "Done when": "report received"}


class PiTaskReturnCliTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        source = self.root / "source"
        source.mkdir()
        self.workspace = create_task(self.root / "workspaces", BRIEF, ["synthetic"],
                                     {"main": source}, task_id="task-1")
        reserve_launch(self.workspace)
        record_launch(self.workspace, "synthetic-pi")
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        orca = bin_dir / "orca"
        orca.write_text(
            f"#!{sys.executable}\n"
            "import json\n"
            "print(json.dumps({'result': {'orcaSessionId': 'synthetic-pi', 'state': 'done', "
            "'entries': [{'kind': 'message', 'role': 'assistant', 'text': 'synthetic result'}]}}))\n",
            encoding="utf-8",
        )
        orca.chmod(0o755)
        self.env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "PATH": f"{bin_dir}:{os.environ['PATH']}"}

    def run_cli(self, *args):
        return subprocess.run([sys.executable, *CLI, *args, "--workspace", str(self.workspace),
                               "--session", "synthetic-pi"], cwd=ROOT, env=self.env,
                              capture_output=True, text=True)

    def test_collect_then_verify_completes_only_after_manager_evidence(self):
        collected = self.run_cli("collect")
        self.assertEqual(collected.returncode, 0, collected.stderr)
        receipt = self.workspace / "task" / "returns" / "synthetic-pi.json"
        self.assertEqual(json.loads(receipt.read_text())["report"], "synthetic result")
        overview = self.workspace / "task" / "overview.md"
        self.assertIn("state: awaiting_verification", overview.read_text())
        verified = self.run_cli("verify", "--done-when-met", "yes", "--evidence", "report matched")
        self.assertEqual(verified.returncode, 0, verified.stderr)
        self.assertIn("state: completed", overview.read_text())
        self.assertEqual(json.loads((self.workspace / "task" / "returns" /
                                     "synthetic-pi-verification.json").read_text())["evidence"],
                         ["report matched"])

    def test_verify_does_not_complete_without_a_collected_return(self):
        result = self.run_cli("verify", "--done-when-met", "yes", "--evidence", "asserted only")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("state: delegated", (self.workspace / "task" / "overview.md").read_text())


if __name__ == "__main__":
    unittest.main()
