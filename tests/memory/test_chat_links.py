import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cos_memory.chat.ingest import sync
from cos_memory.chat.links import from_leaf, to_worker
from cos_memory.chat.store import ensure_schema, put_body
from cos_memory.normalize.redact import Redactor


class ChatLinksTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        ensure_schema(self.db)
        self.redactor = Redactor(b'x' * 32)
        self.root = self.base / 'workspaces'
        self.workspace = self.root / 'task-a'
        self.task = self.workspace / 'task'
        self.cwd = self.workspace / 'repo' / 'project-a' / 'worktree'
        self.cwd.mkdir(parents=True)
        (self.task / 'launches').mkdir(parents=True)
        (self.task / 'index.yaml').write_text(json.dumps({'task_id': 'task-a', 'project_ids': ['project-a']}))
        (self.task / 'launches' / 'worker-1.json').write_text(json.dumps({
            'session_id': 'worker-1', 'agent': 'codex', 'launched_at': '2026-01-01T00:00:03+00:00'}))

    def add_delegate(self, log_id='session:claude_code:manager', seq=0, *, project='project-a'):
        self.db.execute("INSERT OR IGNORE INTO logs(log_id,agent,project,title,created_at,updated_at) VALUES (?,?,?,?,?,?)",
                        (log_id, 'claude_code', project, 'manager', 'now', 'now'))
        body = put_body(self.db, str(self.workspace.resolve()))
        self.db.execute("INSERT INTO messages VALUES (?,?,?,?,?,?,?,?,?)",
                        (log_id, seq, 'delegate', f'2026-01-01T00:00:02+00:00', 'synthetic', str(seq), f'd{seq}', body, 20))

    def sync_worker(self, cwd, *, project=None):
        worker_id = 'session:codex:worker-1'
        self.db.execute("INSERT OR IGNORE INTO logs(log_id,agent,project,title,cwd,created_at,updated_at) VALUES (?,?,?,?,?,?,?)",
                        (worker_id, 'codex', project, 'worker', str(cwd), 'now', 'now'))
        fixture = self.base / 'worker.jsonl'
        fixture.write_text('\n'.join([
            json.dumps({'type': 'session_meta', 'payload': {'session_id': 'worker-1', 'cwd': str(cwd)}}),
            json.dumps({'type': 'response_item', 'payload': {'type': 'message', 'role': 'user', 'content': 'work'}, 'id': 'w1', 'timestamp': '2026-01-01T00:00:04Z'})
        ]) + '\n')
        with patch.dict(os.environ, {'CHIEF_OF_STAFF_WORKSPACE_ROOT': str(self.root)}):
            sync(self.db, [('codex', fixture)], self.redactor, time_budget_seconds=None)
        return worker_id

    def test_sync_links_unique_workspace_and_exposes_both_directions(self):
        self.add_delegate()
        worker = self.sync_worker(self.cwd, project='project-a')
        self.assertEqual(from_leaf(self.db, 'session:claude_code:manager', 0)[0]['target_log_id'], worker)
        self.assertEqual(to_worker(self.db, worker)[0]['source_log_id'], 'session:claude_code:manager')

    def test_sync_keeps_multiple_delegate_candidates_unlinked(self):
        self.add_delegate(seq=0)
        self.add_delegate(seq=1)
        worker = self.sync_worker(self.cwd, project='project-a')
        self.assertTrue(all(ref['state'] == 'unlinked' for ref in from_leaf(self.db, 'session:claude_code:manager', 0)))
        self.assertTrue(all(ref['state'] == 'unlinked' for ref in from_leaf(self.db, 'session:claude_code:manager', 1)))
        self.assertEqual(to_worker(self.db, worker), [])

    def test_sync_does_not_link_a_worker_outside_task_worktree(self):
        self.add_delegate()
        outside = self.base / 'other-project' / 'worktree'
        outside.mkdir(parents=True)
        worker = self.sync_worker(outside, project='project-a')
        self.assertEqual(from_leaf(self.db, 'session:claude_code:manager', 0), [])
        self.assertEqual(to_worker(self.db, worker), [])

    def test_sync_does_not_link_across_known_projects(self):
        self.add_delegate(project='project-a')
        worker = self.sync_worker(self.cwd, project='project-b')
        self.assertEqual(from_leaf(self.db, 'session:claude_code:manager', 0), [])
        self.assertEqual(to_worker(self.db, worker), [])

    def test_sync_leaves_worker_unlinked_when_delegate_candidate_is_missing(self):
        worker = self.sync_worker(self.cwd, project='project-a')
        refs = from_leaf(self.db, worker, 0)
        self.assertEqual([(ref['state'], ref['target_log_id']) for ref in refs], [('unlinked', None)])

    def test_confirmed_link_is_not_replaced_by_workspace_reconciliation(self):
        self.add_delegate()
        self.db.execute("INSERT INTO logs(log_id,agent,title,created_at,updated_at) VALUES ('session:codex:known','codex','known','now','now')")
        self.db.execute("INSERT INTO refs VALUES ('session:claude_code:manager',0,'session:codex:known','linked','delegate',NULL)")
        self.sync_worker(self.cwd, project='project-a')
        self.assertEqual(from_leaf(self.db, 'session:claude_code:manager', 0)[0]['target_log_id'], 'session:codex:known')


if __name__ == '__main__':
    unittest.main()
