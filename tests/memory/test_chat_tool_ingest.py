import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from cos_memory.chat.ingest import ingest_file
from cos_memory.chat.store import ensure_schema
from cos_memory.normalize.redact import Redactor


class PiToolIngestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        ensure_schema(self.db)
        self.redactor = Redactor(b'x' * 32)
        self.path = Path(self.tmp.name) / 'pi.jsonl'
        self.rows = [{'type': 'session', 'id': 'pi-s', 'cwd': self.tmp.name}]

    def append(self, row):
        self.rows.append(row)
        self.path.write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in self.rows), encoding='utf-8')

    def message(self, uid, parent, role, content, **extra):
        self.append({'type': 'message', 'id': uid, 'parentId': parent,
                     'timestamp': f'2026-01-01T00:00:0{len(self.rows)}Z',
                     'message': {'role': role, 'content': content}, **extra})

    def test_tool_and_explicit_return_are_stable_on_append_and_resync(self):
        self.message('u1', None, 'user', 'run it')
        self.message('a1', 'u1', 'assistant', [{'type': 'toolCall', 'id': 'call-1', 'name': 'exec',
                                                'arguments': {'command': 'echo hi'}}])
        self.message('r1', 'a1', 'user', [{'type': 'toolResult', 'toolCallId': 'call-1', 'content': 'done'}])
        self.message('a2', 'r1', 'assistant', 'finished')
        self.message('ret1', 'a2', 'assistant', 'worker returned', cos_memory_ref={'type': 'return', 'sender_session_id': 'worker-1', 'sender_agent': 'codex'})
        first = ingest_file(self.db, 'pi', self.path, self.redactor)
        self.assertEqual(first['added'], 4)
        log = first['log_id']
        rows = self.db.execute('SELECT seq,kind,source_uid FROM messages WHERE log_id=? ORDER BY seq', (log,)).fetchall()
        self.assertEqual([(r['kind'], r['source_uid']) for r in rows],
                         [('user', 'u1'), ('tool', 'tool:call-1'), ('talk', 'a2'), ('return', 'ret1')])
        body = self.db.execute("SELECT b.body FROM messages m JOIN message_bodies b USING(body_id) WHERE m.log_id=? AND m.kind='tool'", (log,)).fetchone()[0]
        self.assertIn('echo hi', body); self.assertIn('done', body)
        self.assertEqual(ingest_file(self.db, 'pi', self.path, self.redactor)['added'], 0)
        self.message('u2', 'ret1', 'user', 'next')
        self.assertEqual(ingest_file(self.db, 'pi', self.path, self.redactor)['added'], 1)
        self.assertEqual(ingest_file(self.db, 'pi', self.path, self.redactor)['added'], 0)

    def test_multiple_assistant_entries_in_one_user_turn_share_one_tool_leaf(self):
        self.message('u1', None, 'user', 'run several commands')
        self.message('a1', 'u1', 'assistant', [{'type': 'toolCall', 'id': 'call-1', 'name': 'exec', 'arguments': 'one'}])
        self.message('r1', 'a1', 'user', [{'type': 'toolResult', 'toolCallId': 'call-1', 'content': 'first'}])
        self.message('a2', 'r1', 'assistant', [{'type': 'toolCall', 'id': 'call-2', 'name': 'exec', 'arguments': 'two'}])
        self.message('r2', 'a2', 'user', [{'type': 'toolResult', 'toolCallId': 'call-2', 'content': 'second'}])
        self.message('a3', 'r2', 'assistant', 'done')
        report = ingest_file(self.db, 'pi', self.path, self.redactor)
        rows = self.db.execute("SELECT m.kind,b.body FROM messages m JOIN message_bodies b USING(body_id) WHERE m.log_id=? ORDER BY m.seq", (report['log_id'],)).fetchall()
        tools = [json.loads(row['body']) for row in rows if row['kind'] == 'tool']
        self.assertEqual(len(tools), 1)
        self.assertEqual([call['id'] for call in tools[0]['calls']], ['call-1', 'call-2'])
        self.assertEqual([row['kind'] for row in rows], ['user', 'tool', 'talk'])

    def test_seq_rebase_preserves_published_origin_and_job_when_tool_is_added(self):
        from cos_memory.chat.segment import ensure_schema as ensure_segment_schema
        ensure_segment_schema(self.db)
        self.message('u1', None, 'user', 'published source')
        self.rows[-1]['timestamp'] = '2026-01-01T00:00:10Z'
        self.path.write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in self.rows), encoding='utf-8')
        report = ingest_file(self.db, 'pi', self.path, self.redactor)
        log = report['log_id']
        self.db.execute('INSERT INTO chat_knowledge_origins VALUES (?,?,?,?,?)', ('knowledge', 1, log, 0, 0))
        self.db.execute("INSERT INTO chat_learn_jobs(log_id,start_seq,end_seq,state,result,created_at) VALUES (?,?,?,?,?,?)", (log, 0, 0, 'published', 'keep', 'now'))
        self.message('u2', 'u1', 'user', 'new request')
        self.rows[-1]['timestamp'] = '2026-01-01T00:00:01Z'
        self.message('a2', 'u2', 'assistant', [{'type': 'toolCall', 'id': 'call-new', 'name': 'exec', 'arguments': 'run'}])
        self.rows[-1]['timestamp'] = '2026-01-01T00:00:02Z'
        self.message('r2', 'a2', 'user', [{'type': 'toolResult', 'toolCallId': 'call-new', 'content': 'ok'}])
        self.rows[-1]['timestamp'] = '2026-01-01T00:00:03Z'
        self.path.write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in self.rows), encoding='utf-8')
        ingest_file(self.db, 'pi', self.path, self.redactor)
        self.assertEqual(tuple(self.db.execute('SELECT start_seq,end_seq FROM chat_knowledge_origins WHERE knowledge_id=?', ('knowledge',)).fetchone()), (2, 2))
        self.assertEqual(tuple(self.db.execute('SELECT start_seq,end_seq,state,result FROM chat_learn_jobs').fetchone()), (2, 2, 'published', 'keep'))
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM chat_origin_history').fetchone()[0], 0)

    def test_tool_payloads_are_limited_to_utf8_boundary(self):
        self.message('u1', None, 'user', 'go')
        self.message('a1', 'u1', 'assistant', [{'type': 'toolCall', 'id': 'call-big', 'name': 'exec',
                                                'arguments': 'あ' * 2000}])
        self.message('r1', 'a1', 'user', [{'type': 'toolResult', 'toolCallId': 'call-big', 'content': '界' * 2000}])
        report = ingest_file(self.db, 'pi', self.path, self.redactor)
        row = self.db.execute("SELECT b.body FROM messages m JOIN message_bodies b USING(body_id) WHERE m.log_id=? AND m.kind='tool'", (report['log_id'],)).fetchone()
        payload = json.loads(row[0])['calls'][0]
        self.assertLessEqual(len(payload['input'].encode('utf-8')), 4096)
        self.assertLessEqual(len(payload['result'].encode('utf-8')), 4096)
        payload['input'].encode('utf-8').decode('utf-8')
        payload['result'].encode('utf-8').decode('utf-8')


if __name__ == '__main__':
    unittest.main()
