"""Synthetic-only test of SQLite WAL backup consistency before isolated triage.

This does not exercise a trusted wrapper or prove OS sandbox enforcement.
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path
from unittest.mock import patch

import helpers
from ai_companion.config import load_config
from ai_companion.store.digests import triage_events


def _backup(source: sqlite3.Connection, destination: sqlite3.Connection) -> None:
    source.backup(destination, pages=16, sleep=0.01)


def backup_then_triage(source: sqlite3.Connection, destination: sqlite3.Connection, projects):
    """Fail closed: triage is unreachable unless SQLite backup returns successfully."""
    _backup(source, destination)
    destination.row_factory = sqlite3.Row
    return triage_events(destination, projects)


class TriageWalSnapshotTest(helpers.CompanionCase):
    def test_uncheckpointed_wal_commit_is_backed_up_then_triaged(self):
        self.init({"fixture-project": [helpers.PROJECT_A]})
        self.stage_codex("codex_fix_after_error.jsonl")
        self.ok("run")

        source_path = self.home / "companion.sqlite3"
        source = self.db()
        self.assertEqual(source.execute("PRAGMA journal_mode=WAL").fetchone()[0].lower(), "wal")
        # Make a committed source change after entering WAL mode, without an explicit checkpoint.
        source.execute("CREATE TABLE IF NOT EXISTS wal_snapshot_marker (value TEXT NOT NULL)")
        source.execute("INSERT INTO wal_snapshot_marker VALUES ('committed-in-wal')")
        source.commit()
        wal_path = Path(str(source_path) + "-wal")
        self.assertTrue(wal_path.exists())
        self.assertGreater(wal_path.stat().st_size, 32, "expected committed WAL frames before backup")
        self.assertEqual(source.execute("SELECT value FROM wal_snapshot_marker").fetchone()[0],
                         "committed-in-wal")
        before = {
            "events": source.execute("SELECT COUNT(*) FROM events").fetchone()[0],
            "marker": source.execute("SELECT value FROM wal_snapshot_marker").fetchone()[0],
            "sessions": source.execute("SELECT COUNT(*) FROM sessions").fetchone()[0],
        }

        snapshot = sqlite3.connect(self.root / "snapshot.sqlite3")
        report = backup_then_triage(source, snapshot, load_config(self.home / "config.toml").projects)
        self.assertGreater(report["segments"], 0)
        self.assertGreater(report["candidates"], 0)
        self.assertGreater(report["jobs"], 0)
        self.assertEqual(snapshot.execute("SELECT value FROM wal_snapshot_marker").fetchone()[0],
                         "committed-in-wal")
        self.assertEqual(snapshot.execute("SELECT COUNT(*) FROM events").fetchone()[0], before["events"])
        self.assertGreater(snapshot.execute("SELECT COUNT(*) FROM digests").fetchone()[0], 0)
        self.assertGreater(snapshot.execute("SELECT COUNT(*) FROM review_jobs").fetchone()[0], 0)
        scopes = {row[0] for row in snapshot.execute("SELECT DISTINCT project_id FROM digests")}
        self.assertIn("fixture-project", scopes)
        self.assertNotIn("global", scopes)
        # Compare logical source state only: WAL/checkpointing may change physical bytes.
        after = {
            "events": source.execute("SELECT COUNT(*) FROM events").fetchone()[0],
            "marker": source.execute("SELECT value FROM wal_snapshot_marker").fetchone()[0],
            "sessions": source.execute("SELECT COUNT(*) FROM sessions").fetchone()[0],
        }
        self.assertEqual(after, before)
        snapshot.close()

    def test_backup_error_fails_closed_before_triage(self):
        source = sqlite3.connect(":memory:")
        source.execute("CREATE TABLE marker (value TEXT)")
        source.execute("INSERT INTO marker VALUES ('source')")
        source.commit()
        destination = sqlite3.connect(":memory:")
        with patch.object(sys.modules[__name__], "triage_events") as triage:
            with patch.object(sys.modules[__name__], "_backup",
                              side_effect=sqlite3.OperationalError("synthetic backup failure")):
                with self.assertRaises(sqlite3.OperationalError):
                    backup_then_triage(source, destination, ())
            triage.assert_not_called()
        self.assertEqual(destination.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='marker'"
        ).fetchone(), None)
        source.close()
        destination.close()
