import sqlite3
import tempfile
import unittest
from pathlib import Path

from cos_memory.chat.ingest import ingest_file
from cos_memory.normalize.redact import Redactor


class ChatIngestTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.db=sqlite3.connect(':memory:'); self.db.row_factory=sqlite3.Row
        self.redactor=Redactor(b'x'*32)

    def source(self, agent, text):
        p=Path(self.tmp.name)/f'{agent}.jsonl'; p.write_text(text,encoding='utf8'); return p

    def test_four_session_formats_are_idempotent_and_append_contiguous_sequences(self):
        fixtures={
          'pi':'{"type":"session","id":"pi-s"}\n{"type":"message","id":"m1","timestamp":"2026-01-01","message":{"role":"user","content":"hello"}}\n',
          'claude_code':'{"type":"user","uuid":"c1","timestamp":"2026-01-01","message":{"content":"hello"}}\n',
          'codex':'{"type":"response_item","payload":{"type":"message","id":"x1","role":"user","content":"hello"}}\n',
          'hermes':'{"role":"user","message_uid":"h1","content":"hello"}\n'}
        paths={a:self.source(a,s) for a,s in fixtures.items()}
        for agent,path in paths.items():
            result=ingest_file(self.db,agent,path,self.redactor)
            self.assertEqual((result['added'],result['total']),(1,1))
            self.assertEqual(ingest_file(self.db,agent,path,self.redactor)['added'],0)
        for agent,path in paths.items():
            with path.open('a') as f:
                f.write(fixtures[agent].splitlines()[-1].replace('m1','m2').replace('c1','c2').replace('x1','x2').replace('h1','h2')+'\n')
        # each log has two rows numbered 0,1; global order is per-session.
        for agent,path in paths.items():
            ingest_file(self.db,agent,path,self.redactor)
            rows=self.db.execute('SELECT seq FROM messages WHERE log_id=? ORDER BY seq',(f'session:{agent}:{path.stem}',)).fetchall()
            self.assertEqual([r[0] for r in rows],[0,1])

    def test_redacted_body_shared_and_survives_source_removal(self):
        first=self.source('claude_code','{"type":"user","uuid":"a","message":{"content":"token=sekret"}}\n')
        second=Path(self.tmp.name)/'other.jsonl'; second.write_text('{"type":"user","uuid":"b","message":{"content":"token=sekret"}}\n')
        ingest_file(self.db,'claude_code',first,self.redactor)
        ingest_file(self.db,'claude_code',second,self.redactor)
        first.unlink()
        body=self.db.execute('SELECT body FROM message_bodies').fetchone()[0]
        self.assertNotIn('sekret',body)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM message_bodies').fetchone()[0],1)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM messages').fetchone()[0],2)


if __name__=='__main__': unittest.main()
