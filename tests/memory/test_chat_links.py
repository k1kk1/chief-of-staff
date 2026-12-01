"""Tests for cross-session task/return linking under COS_WORKSPACE/tasks (~/COS/tasks)."""
from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cos_memory.chat.ingest import sync
from cos_memory.chat.links import attach, default_workspace_root, from_leaf, reconcile_task_workspaces, resolve_candidates, to_worker
from cos_memory.chat.store import ensure_schema, put_body
from cos_memory.normalize.redact import Redactor


class ChatLinksTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        ensure_schema(self.db)
        self.redactor = Redactor(b"x" * 32)
        self.workspace = self.base / "COS"
        self.tasks_root = self.workspace / "tasks"

    def make_task(self, name: str, *, workdir: Path | None = None, report: str | None = None) -> tuple[Path, Path]:
        task_dir = self.tasks_root / name
        task_dir.mkdir(parents=True, exist_ok=True)
        work = workdir or (self.base / f"{name}-worktree")
        work.mkdir(parents=True, exist_ok=True)
        (task_dir / "task.md").write_text(f"作業フォルダ: {work}\n委任: ~/COS/tasks/{name}\n", encoding="utf-8")
        if report is not None:
            (task_dir / "returns").mkdir(exist_ok=True)
            (task_dir / "returns" / "20261201-return.md").write_text(report, encoding="utf-8")
        return task_dir, work

    def add_delegate(self, workdir: Path, task_name: str, *, manager: str = "session:claude_code:manager",
                     project: str = "project-a", seq: int = 0) -> None:
        self.db.execute("INSERT OR IGNORE INTO logs(log_id,agent,project,title,created_at,updated_at) VALUES (?,?,?,?,?,?)",
                        (manager, "claude_code", project, "manager", "now", "now"))
        body = put_body(self.db, f"作業フォルダ: {workdir}\n委任: ~/COS/tasks/{task_name}")
        self.db.execute("INSERT INTO messages VALUES (?,?,?,?,?,?,?,?,?)",
                        (manager, seq, "delegate", "2026-01-01T00:00:02+00:00", "synthetic", str(seq), f"d{seq}", body, 20))

    def sync_tasks(self) -> None:
        with patch.dict(os.environ, {"HOME": str(self.base), "COS_WORKSPACE": str(self.workspace)}):
            sync(self.db, [], self.redactor)

    def test_default_workspace_root_uses_cos_workspace_tasks(self):
        self.assertEqual(default_workspace_root({"HOME": "/home/u"}), Path("/home/u/COS/tasks"))
        self.assertEqual(default_workspace_root({"HOME": "/home/u", "COS_WORKSPACE": "/custom/ws"}),
                         Path("/custom/ws/tasks"))

    def test_pending_refs_and_return_sender_and_target_resolution(self):
        source = "session:claude_code:manager"
        a, b = "session:codex:a", "session:codex:b"
        for candidate in (a, a, b, None, None):
            attach(self.db, source, 0, target_log=None, ref_type="delegate", candidate=candidate)
        self.assertEqual(len(from_leaf(self.db, source, 0)), 3)
        self.db.execute("INSERT INTO logs(log_id,agent,title,created_at,updated_at) VALUES (?,'codex','a','now','now')", (a,))
        resolve_candidates(self.db)
        self.assertCountEqual([(r["target_log_id"], r["candidate"]) for r in from_leaf(self.db, source, 0)],
                              [(a, a), (None, b), (None, None)])

        # Sender-based resolution stays unlinked while ambiguous, links once unique.
        for log_id in ("session:codex:x", "session:codex:sub:x"):
            self.db.execute("INSERT INTO logs(log_id,agent,title,created_at,updated_at) VALUES (?,'codex','x','now','now')", (log_id,))
        attach(self.db, "ret-src", 0, target_log=None, ref_type="return", candidate="session:codex:x", origin="sender")
        resolve_candidates(self.db)
        self.assertEqual(from_leaf(self.db, "ret-src", 0)[0]["state"], "unlinked")
        self.db.execute("DELETE FROM logs WHERE log_id='session:codex:sub:x'")
        resolve_candidates(self.db)
        self.assertEqual(from_leaf(self.db, "ret-src", 0)[0]["target_log_id"], "session:codex:x")

        # Explicit target takes precedence over ambiguous sender.
        self.db.execute("INSERT INTO logs(log_id,agent,title,created_at,updated_at) VALUES ('session:codex:sub:x','codex','x','now','now')")
        attach(self.db, "exp-src", 0, target_log=None, ref_type="return", candidate="session:codex:x", origin="sender")
        attach(self.db, "exp-src", 0, target_log=None, ref_type="return", candidate="session:codex:x", origin="target")
        resolve_candidates(self.db)
        self.assertEqual(from_leaf(self.db, "exp-src", 0)[0]["target_log_id"], "session:codex:x")

    def test_cos_workspace_tasks_links_task_and_return_and_isolates_projects(self):
        _, workdir = self.make_task("t1", report="Synthetic return body.")
        self.add_delegate(workdir, "t1", project="project-a", seq=0)
        self.db.execute("INSERT INTO logs(log_id,agent,project,title,cwd,created_at,updated_at) VALUES "
                        "('session:codex:worker-1','codex','project-a','worker',?,'now','now')", (str(workdir),))
        self.db.execute("INSERT INTO logs(log_id,agent,project,title,cwd,created_at,updated_at) VALUES "
                        "('session:codex:worker-other-proj','codex','project-b','worker',?,'now','now')", (str(workdir),))
        ret_body = put_body(self.db, "~/COS/tasks/t1/returns/20261201-return.md")
        self.db.execute("INSERT INTO messages VALUES ('session:claude_code:manager',1,'return','2026-01-01T00:00:04+00:00','synthetic','2','r1',?,20)", (ret_body,))

        self.sync_tasks()
        self.sync_tasks()
        self.assertEqual([r["target_log_id"] for r in from_leaf(self.db, "session:claude_code:manager", 0)],
                         ["session:codex:worker-1"])
        self.assertEqual([r["target_log_id"] for r in from_leaf(self.db, "session:claude_code:manager", 1)],
                         ["session:codex:worker-1"])
        self.assertEqual({r["ref_type"] for r in to_worker(self.db, "session:codex:worker-1")}, {"delegate", "return"})
        self.assertEqual(to_worker(self.db, "session:codex:worker-other-proj"), [])

    def test_shared_worktree_across_two_tasks_or_projects_remains_unlinked(self):
        _, workdir = self.make_task("shared-one")
        self.make_task("shared-two", workdir=workdir)
        self.add_delegate(workdir, "shared-one")
        self.db.execute("INSERT INTO logs(log_id,agent,project,title,cwd,created_at,updated_at) VALUES "
                        "('session:codex:worker-one','codex','project-a','worker',?,'now','now')", (str(workdir),))
        self.sync_tasks()
        self.assertEqual(from_leaf(self.db, "session:claude_code:manager", 0), [])

    def test_confirmed_link_is_not_replaced_by_reconciliation(self):
        _, workdir = self.make_task("keep")
        self.add_delegate(workdir, "keep")
        self.db.execute("INSERT INTO logs(log_id,agent,project,title,created_at,updated_at) VALUES "
                        "('session:codex:known','codex','project-a','known','now','now')")
        self.db.execute("INSERT INTO refs VALUES ('session:claude_code:manager',0,'session:codex:known','linked','delegate',NULL)")
        reconcile_task_workspaces(self.db, self.tasks_root, self.redactor)
        self.assertEqual(from_leaf(self.db, "session:claude_code:manager", 0)[0]["target_log_id"], "session:codex:known")


if __name__ == "__main__":
    unittest.main()
