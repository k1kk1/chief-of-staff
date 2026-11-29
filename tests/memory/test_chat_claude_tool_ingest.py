import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from cos_memory.chat.ingest import ingest_file
from cos_memory.chat.store import ensure_schema
from cos_memory.normalize.redact import Redactor


class ClaudeToolIngestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        ensure_schema(self.db)
        self.redactor = Redactor(b'x' * 32)
        self.path = Path(self.tmp.name) / 'claude.jsonl'
        self.rows = []

    def message(self, role, uid, content, timestamp=None, **fields):
        number = len(self.rows)
        row = {'type': role, 'uuid': uid, 'sessionId': 'claude-s',
               'timestamp': timestamp or f'2026-01-01T00:00:{number:02d}Z',
               'message': {'role': role, 'content': content}, **fields}
        self.rows.append(row)
        self.path.write_text(''.join(json.dumps(item, ensure_ascii=False) + '\n' for item in self.rows), encoding='utf-8')

    def test_calls_across_assistant_entries_pair_by_id_even_when_result_precedes_call(self):
        self.message('user', 'u1', 'do tools')
        self.message('user', 'r2', [{'type': 'tool_result', 'tool_use_id': 'call-2', 'content': 'second-result'}])
        self.message('assistant', 'a1', [{'type': 'tool_use', 'id': 'call-1', 'name': 'Bash', 'input': {'command': 'one'}}])
        self.message('user', 'r1', [{'type': 'tool_result', 'tool_use_id': 'call-1', 'content': 'first-result'}])
        self.message('assistant', 'a2', [{'type': 'tool_use', 'id': 'call-2', 'name': 'Read', 'input': {'path': 'two'}}])
        self.message('assistant', 'a3', [{'type': 'tool_use', 'id': 'call-3', 'name': 'Bash', 'input': {'command': 'no-result'}}])
        self.message('assistant', 'a4', [{'type': 'text', 'text': 'done'}])
        report = ingest_file(self.db, 'claude_code', self.path, self.redactor)
        rows = self.db.execute('SELECT m.kind,m.source_uid,b.body FROM messages m JOIN message_bodies b USING(body_id) WHERE m.log_id=? ORDER BY m.seq', (report['log_id'],)).fetchall()
        self.assertEqual([row['kind'] for row in rows], ['user', 'tool', 'talk'])
        calls = json.loads(rows[1]['body'])['calls']
        self.assertEqual([call['id'] for call in calls], ['call-1', 'call-2', 'call-3'])
        self.assertEqual([call['result'] for call in calls], ['first-result', 'second-result', ''])
        self.assertEqual(ingest_file(self.db, 'claude_code', self.path, self.redactor)['added'], 0)
        self.message('user', 'u2', 'append')
        self.assertEqual(ingest_file(self.db, 'claude_code', self.path, self.redactor)['added'], 1)
        self.assertEqual(ingest_file(self.db, 'claude_code', self.path, self.redactor)['added'], 0)

    def test_delegate_tool_use_remains_delegate(self):
        command = 'cos delegate --workspace /tmp/work/task'
        self.message('assistant', 'delegate', [{'type': 'tool_use', 'id': 'delegation', 'name': 'Bash', 'input': {'command': command}}])
        report = ingest_file(self.db, 'claude_code', self.path, self.redactor)
        row = self.db.execute("SELECT kind FROM messages WHERE log_id=?", (report['log_id'],)).fetchone()
        self.assertEqual(row['kind'], 'delegate')

    def test_input_and_result_are_limited_to_utf8_boundary(self):
        self.message('user', 'u1', 'run')
        self.message('assistant', 'a1', [{'type': 'tool_use', 'id': 'large', 'name': 'Bash', 'input': 'あ' * 2000}])
        self.message('user', 'r1', [{'type': 'tool_result', 'tool_use_id': 'large', 'content': '界' * 2000}])
        report = ingest_file(self.db, 'claude_code', self.path, self.redactor)
        row = self.db.execute("SELECT b.body FROM messages m JOIN message_bodies b USING(body_id) WHERE m.log_id=? AND m.kind='tool'", (report['log_id'],)).fetchone()
        call = json.loads(row['body'])['calls'][0]
        self.assertLessEqual(len(call['input'].encode()), 4096)
        self.assertLessEqual(len(call['result'].encode()), 4096)
        call['input'].encode().decode('utf-8')
        call['result'].encode().decode('utf-8')

    def test_seq_rebase_keeps_existing_origin_and_job(self):
        from cos_memory.chat.segment import ensure_schema as ensure_segment_schema
        ensure_segment_schema(self.db)
        self.message('user', 'old', 'published', '2026-01-01T00:00:10Z')
        report = ingest_file(self.db, 'claude_code', self.path, self.redactor)
        log = report['log_id']
        self.db.execute('INSERT INTO chat_knowledge_origins VALUES (?,?,?,?,?)', ('knowledge', 1, log, 0, 0))
        self.db.execute("INSERT INTO chat_learn_jobs(log_id,start_seq,end_seq,state,result,created_at) VALUES (?,?,?,?,?,?)", (log, 0, 0, 'published', 'preserve', 'now'))
        self.message('user', 'new', 'new request', '2026-01-01T00:00:01Z')
        self.message('assistant', 'call', [{'type': 'tool_use', 'id': 'call', 'name': 'Bash', 'input': {'command': 'run'}}], '2026-01-01T00:00:02Z')
        self.message('user', 'result', [{'type': 'tool_result', 'tool_use_id': 'call', 'content': 'ok'}], '2026-01-01T00:00:03Z')
        ingest_file(self.db, 'claude_code', self.path, self.redactor)
        self.assertEqual(tuple(self.db.execute('SELECT start_seq,end_seq FROM chat_knowledge_origins').fetchone()), (2, 2))
        self.assertEqual(tuple(self.db.execute('SELECT start_seq,end_seq,state,result FROM chat_learn_jobs').fetchone()), (2, 2, 'published', 'preserve'))
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM chat_origin_history').fetchone()[0], 0)


if __name__ == '__main__':
    unittest.main()
