"""ct origin and verify use only temporary home/SQLite fixtures."""

import json
import unittest
from unittest import mock
from test_ct_ingest import CtCase, add_msg


class OriginCli(CtCase):
    def test_origin_reaches_fixed_leaf_and_existing_origin_record(self):
        add_msg(self.h, 'u1', 'user', '手順を決めた')
        self.ready_ct()
        self.ok('ct', 'ingest')
        with self.db() as db:
            db.execute("INSERT INTO memory_entries(memory_id,version,scope,statement,status,created_at) VALUES('K1',1,'p','手順','published','now')")
            db.execute("INSERT INTO knowledge_origins(knowledge_id,version,origin,author,note,created_at) VALUES('K1',1,'manual','owner',NULL,'now')")
            db.execute("INSERT INTO ct_refs(conv_id,seq,ordinal,ref_type,ref_id,version) VALUES('main',0,0,'knowledge','K1','1')")
        out = self.ok('ct', 'origin', 'K1')
        self.assertIn('会話木:', out)
        self.assertIn('0:1 session=s1 message=u1', out)
        self.assertIn('知識の由来: v1 origin=manual', out)

    def test_verify_reads_live_workspace_state(self):
        self.init()
        workspace = self.root / 'workspaces' / 'task-1'
        launches = workspace / 'task' / 'launches'
        launches.mkdir(parents=True)
        (launches / 'session-1.json').write_text('{}')
        (workspace / 'repo' / 'main').mkdir(parents=True)
        payload = json.dumps({'result': {'orcaSessionId': 'session-1', 'state': 'running'}})
        with (mock.patch.dict('os.environ', {'CHIEF_OF_STAFF_WORKSPACE_ROOT': str(workspace.parent)}),
              mock.patch('ai_companion.conversation.origin.subprocess.run', side_effect=(
                  mock.Mock(returncode=0, stdout=payload), mock.Mock(returncode=0, stdout=''))) as run):
            out = self.ok('ct', 'ask', '今も正しい？', '--knowledge', 'missing')
        self.assertIn('Task Workspace の実測', out)
        self.assertIn('task=task-1 session=session-1 state=running', out)
        self.assertIn('repo=main state=clean', out)
        self.assertNotIn('作業状態を確認できなかった', out)
        self.assertEqual(run.call_args_list[0], mock.call(['orca', 'agent', 'read', 'session-1', '--limit', '10', '--json'], text=True, capture_output=True))
        self.assertEqual(run.call_args_list[1], mock.call(['git', '-C', str((workspace / 'repo' / 'main').resolve()), 'status', '--porcelain=v1', '--untracked-files=all'], text=True, capture_output=True))

    def test_verify_reports_version_and_unknown_work_state(self):
        self.init()
        with self.db() as db:
            db.execute("INSERT INTO memory_entries(memory_id,version,scope,statement,status,created_at) VALUES('K2',1,'p','設定の手順','published','now')")
            db.execute("INSERT INTO memory_entries(memory_id,version,scope,statement,status,created_at) VALUES('K2',2,'p','最新の設定手順','published','later')")
        workspace_root = self.root / 'workspace-root'
        workspace = workspace_root / 'task-1' / 'task' / 'launches'
        workspace.mkdir(parents=True)
        (workspace / 'session-bad.json').write_text('{}')
        with (mock.patch.dict('os.environ', {'CHIEF_OF_STAFF_WORKSPACE_ROOT': str(workspace_root)}),
              mock.patch('ai_companion.conversation.origin.subprocess.run', return_value=mock.Mock(returncode=1, stdout=''))):
            out = self.ok('ct', 'ask', '今も正しい設定手順？', '--knowledge', 'K2')
        self.assertIn('作業状態を確認できなかった', out)
        self.assertIn('verify knowledge: K2 v1 status=新しい版あり', out)
        self.assertIn('verify knowledge: K2 v2 status=published', out)


if __name__ == '__main__':
    unittest.main()
