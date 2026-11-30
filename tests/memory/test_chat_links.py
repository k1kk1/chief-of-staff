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

    def current_task(self, name, session, project, *, cwd=None, report=None):
        cos_home = self.base / 'cos-home'
        task_dir = cos_home / 'tasks' / name
        task_dir.mkdir(parents=True)
        if report is not None:
            (task_dir / 'returns').mkdir()
            (task_dir / 'returns' / 'return.md').write_text(report)
        workdir = cwd or self.base / f'{name}-worktree'
        workdir.mkdir(parents=True, exist_ok=True)
        (task_dir / 'task.md').write_text(f'作業フォルダ: {workdir}\n委任: ~/.cos/tasks/{name}\n')
        return cos_home, task_dir, workdir

    def sync_current_root(self, cos_home):
        with patch.dict(os.environ, {'HOME': str(self.base), 'COS_HOME': str(cos_home),
                                     'XDG_DATA_HOME': str(self.base / 'data'),
                                     'CHIEF_OF_STAFF_WORKSPACE_ROOT': ''}, clear=False):
            sync(self.db, [], self.redactor)

    def add_current_delegate(self, workdir, *, project='project-a', seq=0):
        manager = 'session:claude_code:manager'
        self.db.execute("INSERT OR IGNORE INTO logs(log_id,agent,project,title,created_at,updated_at) VALUES (?,?,?,?,?,?)",
                        (manager, 'claude_code', project, 'manager', 'now', 'now'))
        task_name = workdir.name.removesuffix('-worktree')
        body = put_body(self.db, f'作業フォルダ: {workdir}\n委任: ~/.cos/tasks/{task_name}')
        self.db.execute("INSERT INTO messages VALUES (?,?,?,?,?,?,?,?,?)",
                        (manager, seq, 'delegate', '2026-01-01T00:00:02+00:00', 'synthetic', str(seq), f'd{seq}', body, 20))

    def test_pending_refs_resolve_independently_and_legacy_duplicates_converge(self):
        from cos_memory.chat.links import attach, resolve_candidates
        source = 'session:claude_code:manager'
        a, b = 'session:codex:a', 'session:codex:b'
        for candidate in (a, a, b, None, None):
            attach(self.db, source, 0, target_log=None, ref_type='delegate', candidate=candidate)
        self.assertEqual(len(from_leaf(self.db, source, 0)), 3)
        # Old databases may already contain multiple NULL-key duplicates.
        self.db.execute("INSERT INTO refs VALUES (?,0,NULL,'unlinked','delegate',?)", (source, a))
        self.db.execute("INSERT INTO refs VALUES (?,0,'session:codex:other','linked','delegate',NULL)", (source,))
        self.db.execute("INSERT INTO logs(log_id,agent,title,created_at,updated_at) VALUES (?,'codex','a','now','now')", (a,))
        resolve_candidates(self.db)
        resolve_candidates(self.db)
        refs = from_leaf(self.db, source, 0)
        self.assertCountEqual([(r['target_log_id'], r['candidate']) for r in refs],
                              [(a, a), ('session:codex:other', None), (None, b), (None, None)])
        self.db.execute("INSERT INTO logs(log_id,agent,title,created_at,updated_at) VALUES (?,'codex','b','now','now')", (b,))
        resolve_candidates(self.db)
        self.assertCountEqual([(r['target_log_id'], r['candidate']) for r in from_leaf(self.db, source, 0)],
                              [(a, a), (b, b), ('session:codex:other', None), (None, None)])

    def test_legacy_null_duplicates_converge_without_merging_candidates(self):
        from cos_memory.chat.links import attach, resolve_candidates
        for candidate in (None, None, 'missing', 'missing', 'other', 'other'):
            self.db.execute("INSERT INTO refs VALUES ('source',0,NULL,'unlinked','delegate',?)", (candidate,))
        self.db.execute("INSERT INTO refs VALUES ('different',0,NULL,'unlinked','delegate','missing')")
        attach(self.db, 'source', 0, target_log=None, ref_type='delegate', candidate='missing')
        with patch.dict(os.environ, {'CHIEF_OF_STAFF_WORKSPACE_ROOT': str(self.root)}):
            sync(self.db, [], self.redactor)
            sync(self.db, [], self.redactor)
        resolve_candidates(self.db)
        resolve_candidates(self.db)
        self.assertCountEqual([r['candidate'] for r in from_leaf(self.db, 'source', 0)], [None, 'missing', 'other'])
        self.assertEqual(len(from_leaf(self.db, 'different', 0)), 1)
        self.db.execute("INSERT INTO refs VALUES ('source',0,'missing','linked','delegate','original')")
        self.db.execute("INSERT INTO logs(log_id,agent,title,created_at,updated_at) VALUES ('missing','codex','x','now','now')")
        resolve_candidates(self.db)
        self.assertCountEqual([(r['target_log_id'], r['candidate']) for r in from_leaf(self.db, 'source', 0)],
                              [('missing', 'original'), (None, None), (None, 'other')])

    def test_return_sender_ambiguity_does_not_resolve_exact_match(self):
        from cos_memory.chat.links import attach, resolve_candidates
        for log_id in ('session:codex:x', 'session:codex:sub:x'):
            self.db.execute("INSERT INTO logs(log_id,agent,title,created_at,updated_at) VALUES (?,'codex','x','now','now')", (log_id,))
        for seq, candidate in enumerate(('session:codex:x', 'x', 'session:x')):
            attach(self.db, 'source', seq, target_log=None, ref_type='return', candidate=candidate,
                   origin='sender' if seq < 2 else None)
        for _ in range(2):
            resolve_candidates(self.db)
        for seq in range(3):
            self.assertEqual(from_leaf(self.db, 'source', seq)[0]['state'], 'unlinked')
        self.db.execute("DELETE FROM logs WHERE log_id='session:codex:sub:x'")
        resolve_candidates(self.db)
        self.assertEqual(from_leaf(self.db, 'source', 0)[0]['target_log_id'], 'session:codex:x')
        self.assertEqual(from_leaf(self.db, 'source', 1)[0]['target_log_id'], 'session:codex:x')
        self.assertEqual(from_leaf(self.db, 'source', 2)[0]['state'], 'unlinked')

    def test_explicit_return_target_and_old_unknown_evidence(self):
        from cos_memory.chat.links import attach, resolve_candidates
        target = 'session:codex:sub:x'
        attach(self.db, 'explicit', 0, target_log=None, ref_type='return', candidate=target, origin='target')
        attach(self.db, 'explicit', 0, target_log=None, ref_type='return', candidate=target, origin='target')
        for _ in range(2):
            self.db.execute("INSERT INTO refs VALUES ('legacy',0,NULL,'unlinked','return',?)", (target,))
        resolve_candidates(self.db)
        self.db.execute("INSERT INTO logs(log_id,agent,title,created_at,updated_at) VALUES (?,'codex','x','now','now')", (target,))
        resolve_candidates(self.db)
        resolve_candidates(self.db)
        self.assertEqual(from_leaf(self.db, 'explicit', 0)[0]['target_log_id'], target)
        self.assertEqual(len(from_leaf(self.db, 'legacy', 0)), 1)
        self.assertEqual(from_leaf(self.db, 'legacy', 0)[0]['state'], 'unlinked')
        attach(self.db, 'legacy', 0, target_log=None, ref_type='return', candidate=target, origin='target')
        resolve_candidates(self.db)
        self.assertEqual(from_leaf(self.db, 'legacy', 0)[0]['state'], 'unlinked')

    def test_explicit_target_takes_precedence_over_same_sender_hint(self):
        from cos_memory.chat.links import attach, resolve_candidates
        candidate = 'session:codex:x'
        for seq, origins in enumerate((('sender', 'target'), ('target', 'sender'))):
            for origin in origins:
                attach(self.db, 'source', seq, target_log=None, ref_type='return', candidate=candidate, origin=origin)
        for log_id in (candidate, 'session:codex:sub:x'):
            self.db.execute("INSERT INTO logs(log_id,agent,title,created_at,updated_at) VALUES (?,'codex','x','now','now')", (log_id,))
        resolve_candidates(self.db)
        for seq in range(2):
            self.assertEqual(from_leaf(self.db, 'source', seq)[0]['target_log_id'], candidate)

    def test_additive_evidence_schema_and_resolution_rollback(self):
        from cos_memory.chat.links import attach, resolve_candidates
        self.db.execute('DROP TABLE chat_ref_evidence')
        self.db.execute("INSERT INTO refs VALUES ('legacy',0,NULL,'unlinked','return','session:codex:x')")
        self.db.commit()
        ensure_schema(self.db)
        attach(self.db, 'new', 0, target_log=None, ref_type='return', candidate='session:codex:x', origin='target')
        self.db.execute("INSERT INTO logs(log_id,agent,title,created_at,updated_at) VALUES ('session:codex:x','codex','x','now','now')")
        self.db.commit()
        resolve_candidates(self.db)
        self.db.rollback()
        self.assertEqual(from_leaf(self.db, 'new', 0)[0]['state'], 'unlinked')
        self.assertEqual(self.db.execute("SELECT origin FROM chat_ref_evidence WHERE source_log_id='new'").fetchone()[0], 'target')
        resolve_candidates(self.db)
        self.assertEqual(from_leaf(self.db, 'new', 0)[0]['state'], 'linked')
        self.assertEqual(from_leaf(self.db, 'legacy', 0)[0]['state'], 'unlinked')

    def test_workspace_unresolved_reconciliation_is_idempotent(self):
        from cos_memory.chat.links import reconcile_task_workspaces
        worker = self.sync_worker(self.cwd, project='project-a')
        for _ in range(3):
            reconcile_task_workspaces(self.db, self.root, self.redactor)
        refs = from_leaf(self.db, worker, 0)
        self.assertEqual(len(refs), 1)
        self.assertEqual(refs[0]['state'], 'unlinked')
        self.add_delegate()
        for _ in range(2):
            reconcile_task_workspaces(self.db, self.root, self.redactor)
        self.assertEqual(from_leaf(self.db, 'session:claude_code:manager', 0)[0]['target_log_id'], worker)
        self.assertEqual(len(from_leaf(self.db, 'session:claude_code:manager', 0)), 1)

    def test_manager_only_cwd_match_is_not_mistaken_for_worker(self):
        cos_home, _, workdir = self.current_task('manager-only', 'worker-x', 'project-a')
        manager = 'session:claude_code:manager'
        self.db.execute("INSERT INTO logs(log_id,agent,project,title,cwd,created_at,updated_at) VALUES (?,?,?,?,?,?,?)",
                        (manager, 'claude_code', 'project-a', 'manager', str(workdir), 'now', 'now'))
        self.add_current_delegate(workdir)
        self.sync_current_root(cos_home)
        self.assertEqual(from_leaf(self.db, manager, 0), [])

    def test_single_worker_in_a_different_project_is_not_linked(self):
        cos_home, _, workdir = self.current_task('other-project', 'worker-x', 'project-a')
        self.add_current_delegate(workdir)
        self.db.execute("INSERT INTO logs(log_id,agent,project,title,cwd,created_at,updated_at) VALUES (?,?,?,?,?,?,?)",
                        ('session:codex:worker-x', 'codex', 'project-b', 'worker', str(workdir), 'now', 'now'))
        self.sync_current_root(cos_home)
        self.assertEqual(from_leaf(self.db, 'session:claude_code:manager', 0), [])

    def test_restarted_sessions_in_same_worktree_all_link(self):
        cos_home, _, workdir = self.current_task('multiple', 'worker-x', 'project-a')
        self.add_current_delegate(workdir)
        for log_id in ('session:codex:worker-x', 'alternate:codex:worker-x'):
            self.db.execute("INSERT INTO logs(log_id,agent,project,title,cwd,created_at,updated_at) VALUES (?,?,?,?,?,?,?)",
                            (log_id, 'codex', 'project-a', 'worker', str(workdir), 'now', 'now'))
        self.sync_current_root(cos_home)
        self.assertEqual({ref['target_log_id'] for ref in from_leaf(self.db, 'session:claude_code:manager', 0)},
                         {'session:codex:worker-x', 'alternate:codex:worker-x'})

    def test_shared_worktree_across_two_task_files_is_unlinked(self):
        cos_home, _, workdir = self.current_task('shared-one', 'worker-one', 'project-a')
        self.current_task('shared-two', 'worker-two', 'project-a', cwd=workdir)
        self.add_current_delegate(workdir)
        self.db.execute("INSERT INTO logs(log_id,agent,project,title,cwd,created_at,updated_at) VALUES (?,?,?,?,?,?,?)",
                        ('session:codex:worker-one', 'codex', 'project-a', 'worker', str(workdir), 'now', 'now'))
        self.sync_current_root(cos_home)
        self.assertEqual(from_leaf(self.db, 'session:claude_code:manager', 0), [])

    def test_ambiguous_projects_for_one_task_remain_unlinked(self):
        cos_home, _, workdir = self.current_task('ambiguous-project', 'worker-x', 'project-a')
        self.add_current_delegate(workdir, project='project-a')
        self.db.execute("INSERT INTO logs(log_id,agent,project,title,created_at,updated_at) VALUES (?,?,?,?,?,?)",
                        ('session:claude_code:manager-b', 'claude_code', 'project-b', 'manager', 'now', 'now'))
        body = put_body(self.db, f'作業フォルダ: {workdir}\n委任: ~/.cos/tasks/ambiguous-project')
        self.db.execute("INSERT INTO messages VALUES ('session:claude_code:manager-b',0,'delegate','2026-01-01T00:00:03+00:00','synthetic','1','d2',?,20)", (body,))
        self.db.execute("INSERT INTO logs(log_id,agent,project,title,cwd,created_at,updated_at) VALUES (?,?,?,?,?,?,?)",
                        ('session:codex:worker-x', 'codex', 'project-a', 'worker', str(workdir), 'now', 'now'))
        self.sync_current_root(cos_home)
        self.assertEqual(from_leaf(self.db, 'session:claude_code:manager', 0), [])
        self.assertEqual(from_leaf(self.db, 'session:claude_code:manager-b', 0), [])

    def test_return_with_mismatched_project_is_not_linked(self):
        report = 'Mismatched project return.'
        cos_home, _, workdir = self.current_task('return-mismatch', 'worker-x', 'project-a', report=report)
        self.add_current_delegate(workdir)
        self.db.execute("INSERT INTO logs(log_id,agent,project,title,cwd,created_at,updated_at) VALUES (?,?,?,?,?,?,?)",
                        ('session:codex:worker-x', 'codex', 'project-a', 'worker', str(workdir), 'now', 'now'))
        self.db.execute("INSERT INTO logs(log_id,agent,project,title,created_at,updated_at) VALUES (?,?,?,?,?,?)",
                        ('session:claude_code:returner', 'claude_code', 'project-b', 'other', 'now', 'now'))
        body = put_body(self.db, report)
        self.db.execute("INSERT INTO messages VALUES ('session:claude_code:returner',0,'return','2026-01-01T00:00:04+00:00','synthetic','1','r1',?,20)", (body,))
        self.sync_current_root(cos_home)
        self.assertEqual(from_leaf(self.db, 'session:claude_code:manager', 0)[0]['target_log_id'], 'session:codex:worker-x')
        self.assertEqual(from_leaf(self.db, 'session:claude_code:returner', 0), [])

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

    def test_current_cos_tasks_root_links_task_markdown_workdir_and_return(self):
        cos_home = self.base / 'cos-home'
        task_dir = cos_home / 'tasks' / 't1'
        returns = task_dir / 'returns'
        returns.mkdir(parents=True)
        workdir = self.base / 't1-worktree'
        workdir.mkdir()
        report = 'Synthetic return body.'
        (task_dir / 'task.md').write_text(
            f'作業フォルダ: {workdir}\n委任: ~/.cos/tasks/t1\n')
        (returns / '20261129-return.md').write_text(report)
        self.db.execute("INSERT INTO logs(log_id,agent,project,title,cwd,created_at,updated_at) VALUES ('session:claude_code:manager','claude_code','project-a','manager',NULL,'now','now')")
        self.db.execute("INSERT INTO logs(log_id,agent,project,title,cwd,created_at,updated_at) VALUES ('session:codex:worker-new','codex','project-a','worker',?,'now','now')", (str(workdir),))
        self.db.execute("INSERT INTO logs(log_id,agent,project,title,cwd,created_at,updated_at) VALUES ('session:codex:worker-restart','codex','project-a','worker restart',?,'now','now')", (str(workdir),))
        delegate_body = put_body(self.db, f'作業フォルダ: {workdir}\n委任: ~/.cos/tasks/t1')
        return_body = put_body(self.db, '~/.cos/tasks/t1/returns/20261129-return.md')
        self.db.execute("INSERT INTO messages VALUES ('session:claude_code:manager',0,'delegate','2026-01-01T00:00:02+00:00','synthetic','1','d1',?,20)", (delegate_body,))
        self.db.execute("INSERT INTO messages VALUES ('session:claude_code:manager',1,'return','2026-01-01T00:00:04+00:00','synthetic','2','r1',?,20)", (return_body,))
        with patch.dict(os.environ, {'HOME': str(self.base), 'COS_HOME': str(cos_home), 'XDG_DATA_HOME': str(self.base / 'data'), 'CHIEF_OF_STAFF_WORKSPACE_ROOT': ''}, clear=False):
            from cos_memory.chat.links import default_workspace_roots
            roots = default_workspace_roots()
            self.assertEqual(roots[0], cos_home / 'tasks')
            self.assertEqual(roots[1], self.base / 'data' / 'chief-of-staff' / 'workspaces')
            sync(self.db, [], self.redactor)
            sync(self.db, [], self.redactor)
        self.assertEqual({ref['target_log_id'] for ref in from_leaf(self.db, 'session:claude_code:manager', 0)},
                         {'session:codex:worker-new', 'session:codex:worker-restart'})
        self.assertEqual({ref['target_log_id'] for ref in from_leaf(self.db, 'session:claude_code:manager', 1)},
                         {'session:codex:worker-new', 'session:codex:worker-restart'})

    def test_legacy_non_object_launch_receipt_is_skipped(self):
        (self.task / 'launches' / 'worker-1.json').write_text('[]')
        self.add_delegate()
        self.sync_worker(self.cwd, project='project-a')
        self.assertEqual(from_leaf(self.db, 'session:claude_code:manager', 0), [])

    def test_confirmed_return_link_is_not_replaced_by_an_identical_report_match(self):
        from cos_memory.chat.store import put_body
        from cos_memory.chat.links import reconcile_task_workspaces
        # Existing legacy task receipt format, with a report that matches the return leaf.
        task_id = self.workspace / 'task'
        (task_id / 'returns').mkdir(parents=True, exist_ok=True)
        (task_id / 'index.yaml').write_text(json.dumps({'task_id': self.workspace.name}))
        report = 'Confirmed report.'
        (task_id / 'returns' / 'worker-1.json').write_text(json.dumps({'session_id':'worker-1','verified':False,'report':report}))
        repo = self.workspace / 'repo' / 'project-a' / 'worktree'
        repo.mkdir(parents=True, exist_ok=True)
        self.db.execute("INSERT INTO logs(log_id,agent,title,cwd,created_at,updated_at) VALUES ('session:codex:worker-1','codex','worker',?,'now','now')", (str(repo),))
        self.db.execute("INSERT INTO logs(log_id,agent,title,created_at,updated_at) VALUES ('session:claude_code:manager','claude_code','manager','now','now')")
        body = put_body(self.db, report)
        self.db.execute("INSERT INTO messages VALUES ('session:claude_code:manager',0,'return','2026-01-01T00:00:04+00:00','synthetic','1','r1',?,20)", (body,))
        self.db.execute("INSERT INTO refs VALUES ('session:claude_code:manager',0,'session:codex:known','linked','return',NULL)")
        reconcile_task_workspaces(self.db, self.root, self.redactor)
        self.assertEqual(from_leaf(self.db, 'session:claude_code:manager', 0)[0]['target_log_id'], 'session:codex:known')

    def test_confirmed_link_is_not_replaced_by_workspace_reconciliation(self):
        self.add_delegate()
        self.db.execute("INSERT INTO logs(log_id,agent,title,created_at,updated_at) VALUES ('session:codex:known','codex','known','now','now')")
        self.db.execute("INSERT INTO refs VALUES ('session:claude_code:manager',0,'session:codex:known','linked','delegate',NULL)")
        self.sync_worker(self.cwd, project='project-a')
        self.assertEqual(from_leaf(self.db, 'session:claude_code:manager', 0)[0]['target_log_id'], 'session:codex:known')


if __name__ == '__main__':
    unittest.main()
