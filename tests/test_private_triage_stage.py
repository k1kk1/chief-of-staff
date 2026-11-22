"""合成 fixture から隔離コピーへ直接 triage する最小ステージ試験。"""
from __future__ import annotations

import sqlite3

import helpers
from ai_companion.config import load_config
from ai_companion.distribute import generate
from ai_companion.store.digests import triage_events


class PrivateTriageStageTest(helpers.CompanionCase):
    def test_triage_copy_creates_project_digest_and_job_without_global_distribution(self):
        self.init({"fixture-project": [helpers.PROJECT_A]})
        self.stage_codex("codex_fix_after_error.jsonl")
        self.ok("run")

        source = self.db()
        source_before = source.serialize()
        isolated_path = self.root / "isolated.sqlite3"
        isolated = sqlite3.connect(isolated_path)
        isolated.row_factory = sqlite3.Row
        source.backup(isolated)

        config = load_config(self.home / "config.toml")
        report = triage_events(isolated, config.projects)
        self.assertGreater(report["segments"], 0)
        self.assertGreater(report["candidates"], 0)
        self.assertGreater(report["jobs"], 0)
        self.assertGreater(isolated.execute("SELECT COUNT(*) FROM digests").fetchone()[0], 0)
        self.assertGreater(isolated.execute("SELECT COUNT(*) FROM review_jobs").fetchone()[0], 0)
        scopes = {row[0] for row in isolated.execute("SELECT DISTINCT project_id FROM digests")}
        self.assertEqual(scopes, {"fixture-project"})
        self.assertNotIn("global", scopes)
        self.assertEqual(set(generate(isolated, "fixture-project")), {"CONTEXT.md", "manifest.json"})
        self.assertEqual(source.serialize(), source_before)
        isolated.close()
