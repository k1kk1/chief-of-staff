import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from cos_memory.chat.ingest import ingest_file
from cos_memory.chat.store import ensure_schema
from cos_memory.normalize.redact import Redactor


class CodexToolIngestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        ensure_schema(self.db)
        self.redactor = Redactor(b'x' * 32)
        self.path = Path(self.tmp.name) / 'codex.jsonl'
        self.rows = []

    def add(self, kind, payload, timestamp=None, **record_fields):
        number = len(self.rows)
        row = {'timestamp': timestamp or f'2026-01-01T00:00:{number:02d}Z', 'ordinal': number,
               'type': kind, 'payload': payload, **record_fields}
        self.rows.append(row)
        self.path.write_text(''.join(json.dumps(item, ensure_ascii=False) + '\n' for item in self.rows), encoding='utf-8')

    def call(self, call_id, function=False, input_value=None, **extra):
        input_value = input_value if input_value is not None else {'command': call_id}
        if function:
            self.add('response_item', {'type': 'function_call', 'name': 'functions.exec', 'call_id': call_id,
                                       'arguments': json.dumps(input_value, ensure_ascii=False), **extra})
        else:
            self.add('response_item', {'type': 'custom_tool_call', 'name': 'exec', 'call_id': call_id,
                                       'input': input_value, **extra})

    def output(self, call_id, text, function=False):
        if function:
            payload = {'type': 'function_call_output', 'call_id': call_id, 'output': text}
        else:
            payload = {'type': 'custom_tool_call_output', 'call_id': call_id,
                       'output': [{'type': 'input_text', 'text': text}]}
        self.add('response_item', payload)

    def test_multiple_tool_calls_pair_by_call_id_and_turn_and_resync(self):
        self.add('turn_context', {'turn_id': 'turn-1', 'root_turn_id': 'turn-1'})
        self.add('response_item', {'type': 'message', 'role': 'user', 'id': 'u1',
                                   'content': [{'type': 'input_text', 'text': 'run tools'}]})
        # Deliberately put one result before its call; pairing must use call_id.
        self.output('function-2', 'function-result', function=True)
        self.call('custom-1', input_value='run custom')
        self.output('custom-1', 'custom-result')
        self.call('function-2', function=True, input_value={'path': 'sample'})
        self.call('missing-result', input_value='no output')
        self.add('response_item', {'type': 'message', 'role': 'assistant', 'id': 'a1',
                                   'content': [{'type': 'output_text', 'text': 'done'}]})
        report = ingest_file(self.db, 'codex', self.path, self.redactor)
        rows = self.db.execute('SELECT m.kind,b.body FROM messages m JOIN message_bodies b USING(body_id) WHERE m.log_id=? ORDER BY m.seq', (report['log_id'],)).fetchall()
        self.assertEqual([row['kind'] for row in rows], ['user', 'tool', 'talk'])
        calls = json.loads(rows[1]['body'])['calls']
        self.assertEqual([call['id'] for call in calls], ['custom-1', 'function-2', 'missing-result'])
        self.assertEqual([call['result'] for call in calls], ['custom-result', 'function-result', ''])
        self.assertEqual(ingest_file(self.db, 'codex', self.path, self.redactor)['added'], 0)
        self.add('response_item', {'type': 'message', 'role': 'user', 'id': 'u2',
                                   'content': [{'type': 'input_text', 'text': 'append'}]})
        self.assertEqual(ingest_file(self.db, 'codex', self.path, self.redactor)['added'], 1)
        self.assertEqual(ingest_file(self.db, 'codex', self.path, self.redactor)['added'], 0)

    def test_repository_codex_fixture_tool_use_and_output_are_imported(self):
        fixture = Path(__file__).parent / 'fixtures' / 'codex_basic.jsonl'
        report = ingest_file(self.db, 'codex', fixture, self.redactor)
        row = self.db.execute("SELECT b.body FROM messages m JOIN message_bodies b USING(body_id) WHERE m.log_id=? AND m.kind='tool'", (report['log_id'],)).fetchone()
        call = json.loads(row['body'])['calls'][0]
        self.assertEqual(call['input'], 'python3 -m unittest')
        self.assertIn('Ran 3 tests', call['result'])

    def test_call_input_and_result_are_each_limited_to_utf8_boundary(self):
        self.add('turn_context', {'turn_id': 'turn-large'})
        self.call('large', input_value='あ' * 2000)
        self.output('large', '界' * 2000)
        report = ingest_file(self.db, 'codex', self.path, self.redactor)
        row = self.db.execute("SELECT b.body FROM messages m JOIN message_bodies b USING(body_id) WHERE m.log_id=? AND m.kind='tool'", (report['log_id'],)).fetchone()
        call = json.loads(row['body'])['calls'][0]
        self.assertLessEqual(len(call['input'].encode()), 4096)
        self.assertLessEqual(len(call['result'].encode()), 4096)
        call['input'].encode().decode('utf-8')
        call['result'].encode().decode('utf-8')

    def test_seq_rebase_preserves_existing_origin_and_job(self):
        from cos_memory.chat.segment import ensure_schema as ensure_segment_schema
        ensure_segment_schema(self.db)
        self.add('turn_context', {'turn_id': 'old-turn'})
        self.add('response_item', {'type': 'message', 'role': 'user', 'id': 'old-user',
                                   'content': [{'type': 'input_text', 'text': 'published'}]}, '2026-01-01T00:00:10Z')
        report = ingest_file(self.db, 'codex', self.path, self.redactor)
        log = report['log_id']
        self.db.execute('INSERT INTO chat_knowledge_origins VALUES (?,?,?,?,?)', ('knowledge', 1, log, 0, 0))
        self.db.execute("INSERT INTO chat_learn_jobs(log_id,start_seq,end_seq,state,result,created_at) VALUES (?,?,?,?,?,?)", (log, 0, 0, 'published', 'preserve', 'now'))
        self.add('turn_context', {'turn_id': 'new-turn'})
        self.add('response_item', {'type': 'message', 'role': 'user', 'id': 'new-user',
                                   'content': [{'type': 'input_text', 'text': 'new'}]}, '2026-01-01T00:00:01Z')
        self.call('new-tool', input_value='run', timestamp='2026-01-01T00:00:02Z')
        self.output('new-tool', 'ok')
        ingest_file(self.db, 'codex', self.path, self.redactor)
        self.assertEqual(tuple(self.db.execute('SELECT start_seq,end_seq FROM chat_knowledge_origins').fetchone()), (2, 2))
        self.assertEqual(tuple(self.db.execute('SELECT start_seq,end_seq,state,result FROM chat_learn_jobs').fetchone()), (2, 2, 'published', 'preserve'))
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM chat_origin_history').fetchone()[0], 0)

    def test_delegate_and_explicit_return_keep_their_kinds(self):
        self.add('turn_context', {'turn_id': 'turn-links'})
        self.add('response_item', {'type': 'custom_tool_call', 'name': 'terminal', 'call_id': 'delegate-1',
                                   'input': {'command': 'orca orchestration worker-start --workspace /tmp/task'}})
        self.add('event_msg', {'type': 'user_message', 'message': 'worker report',
                               'sender_session_id': 'worker-1', 'sender_agent': 'codex'})
        report = ingest_file(self.db, 'codex', self.path, self.redactor)
        kinds = [row[0] for row in self.db.execute('SELECT kind FROM messages WHERE log_id=? ORDER BY seq', (report['log_id'],))]
        self.assertEqual(kinds, ['delegate', 'return'])


if __name__ == '__main__':
    unittest.main()
