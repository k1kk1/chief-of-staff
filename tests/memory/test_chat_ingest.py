import json
import sqlite3
import tempfile
import unittest
from types import SimpleNamespace
from pathlib import Path

from cos_memory.chat.ingest import ingest_file
from cos_memory.normalize.redact import Redactor


class ChatIngestTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.db=sqlite3.connect(':memory:'); self.db.row_factory=sqlite3.Row
        self.addCleanup(self.db.close)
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
                line=fixtures[agent].splitlines()[-1].replace('m1','m2').replace('c1','c2').replace('x1','x2').replace('h1','h2')
                if agent=='pi': line=line.replace('"id":"m2"','"id":"m2","parentId":"m1"')
                f.write(line+'\n')
        # each log has two rows numbered 0,1; global order is per-session.
        for agent,path in paths.items():
            ingest_file(self.db,agent,path,self.redactor)
            session='pi-s' if agent=='pi' else path.stem
            rows=self.db.execute('SELECT seq FROM messages WHERE log_id=? ORDER BY seq',(f'session:{agent}:{session}',)).fetchall()
            self.assertEqual([r[0] for r in rows],[0,1])

    def test_auto_discovery_uses_only_configured_sources_and_documented_roots(self):
        from cos_memory.chat.ingest import discover_sources
        home=Path(self.tmp.name)
        codex=home/'codex'; claude=home/'claude'; pi=home/'.pi/agent/sessions'
        for directory in (codex,claude,pi): directory.mkdir(parents=True)
        (codex/'rollout-a.jsonl').write_text('{}\\n')
        (claude/'session.jsonl').write_text('{}\\n')
        (pi/'pi-session.jsonl').write_text('{}\\n')
        hermes=home/'hermes.sqlite3'; hermes.write_bytes(b'fixture')
        cfg=SimpleNamespace(sources=(SimpleNamespace(enabled=True,root=str(codex),globs=('*.jsonl',),agent_kind='codex'),
                                     SimpleNamespace(enabled=True,root=str(claude),globs=('*.jsonl',),agent_kind='claude_code')),
                            conversation=SimpleNamespace(hermes_db=str(hermes)))
        got={(agent,path.name) for agent,path in discover_sources(home,cfg)}
        self.assertEqual(got,{('codex','rollout-a.jsonl'),('claude_code','session.jsonl'),('pi','pi-session.jsonl'),('hermes','hermes.sqlite3')})

    def test_sync_budget_leaves_remaining_messages_for_next_call(self):
        from cos_memory.chat.ingest import sync
        payload=''.join(json.dumps({'type':'user','uuid':f'u{i}','message':{'content':f'line {i}'}})+'\n' for i in range(3))
        p=self.source('claude_code',payload)
        ticks=iter((0.0,0.0,0.0,2.0))
        first=sync(self.db,[('claude_code',p)],self.redactor,time_budget_seconds=1.0,clock=lambda:next(ticks))[0]
        self.assertEqual((first['added'],first['pending']),(1,2))
        later=sync(self.db,[('claude_code',p)],self.redactor,time_budget_seconds=1.0,clock=lambda:0.0)[0]
        self.assertEqual((later['added'],later['pending']),(2,0))
        self.assertEqual([r[0] for r in self.db.execute('SELECT seq FROM messages ORDER BY seq').fetchall()],[0,1,2])

    def test_native_hermes_sqlite_import_and_body_lookup(self):
        p=Path(self.tmp.name)/'hermes.sqlite3'
        src=sqlite3.connect(p)
        src.executescript('CREATE TABLE sessions(id TEXT, source TEXT); CREATE TABLE messages(id INTEGER,session_id TEXT,role TEXT,content TEXT,timestamp TEXT,message_uid TEXT);')
        src.execute("INSERT INTO sessions VALUES('hs','local')")
        src.execute("INSERT INTO messages VALUES(1,'hs','assistant','from hermes','2026-01-01T00:00:00Z','hm1')")
        src.commit(); src.close()
        result=ingest_file(self.db,'hermes',p,self.redactor)
        from cos_memory.chat.ingest import get_body
        self.assertEqual(result['total'],1)
        self.assertEqual(get_body(self.db,result['log_id'],0),'from hermes')
        src=sqlite3.connect(p)
        src.execute("INSERT INTO messages VALUES(2,'hs','user','appended','2026-01-02T00:00:00Z','hm2')")
        src.commit(); src.close()
        again=ingest_file(self.db,'hermes',p,self.redactor)
        self.assertEqual(again['added'],1)
        self.assertEqual(get_body(self.db,result['log_id'],1),'appended')

    def test_failed_source_read_leaves_database_unchanged(self):
        p=self.source('pi','not a valid Pi session\n')
        from cos_memory.chat.store import ensure_schema
        ensure_schema(self.db)
        self.db.execute("INSERT INTO logs(log_id,agent,created_at,updated_at) VALUES ('kept','test','now','now')")
        self.db.commit()
        with self.assertRaises(ValueError): ingest_file(self.db,'pi',p,self.redactor)
        self.assertIsNotNone(self.db.execute("SELECT 1 FROM logs WHERE log_id='kept'").fetchone())
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM messages').fetchone()[0],0)

    def test_references_are_bidirectional_and_uncertain_links_stay_unlinked(self):
        from cos_memory.chat.store import ensure_schema
        from cos_memory.chat.links import attach,from_leaf,to_worker
        ensure_schema(self.db)
        attach(self.db,'manager',4,target_log='worker',ref_type='delegate')
        attach(self.db,'manager',5,target_log=None,ref_type='delegate',candidate='workspace?')
        self.assertEqual(from_leaf(self.db,'manager',4)[0]['target_log_id'],'worker')
        self.assertEqual(to_worker(self.db,'worker')[0]['source_seq'],4)
        self.assertEqual(from_leaf(self.db,'manager',5)[0]['state'],'unlinked')

    def test_imported_delegate_reference_resolves_exact_worker_and_keeps_ambiguous_unlinked(self):
        from cos_memory.chat.ingest import ingest_file
        manager=self.source('claude_code',json.dumps({'type':'assistant','uuid':'d1','sessionId':'manager','message':{'content':'delegate'},'cos_memory_ref':{'type':'delegate','target_log':'session:claude_code:worker'}})+'\n')
        report=ingest_file(self.db,'claude_code',manager,self.redactor)
        from cos_memory.chat.links import from_leaf,to_worker
        self.assertEqual(from_leaf(self.db,report['log_id'],0)[0]['state'],'unlinked')
        worker=Path(self.tmp.name)/'worker.jsonl'
        worker.write_text(json.dumps({'type':'user','uuid':'w1','sessionId':'worker','message':{'content':'work'},
                                      'cos_memory_ref':{'type':'delegate','origin_log':report['log_id'],'origin_seq':0}})+'\n')
        ingest_file(self.db,'claude_code',worker,self.redactor)
        self.assertEqual(from_leaf(self.db,report['log_id'],0)[0]['state'],'linked')
        self.assertEqual(to_worker(self.db,'session:claude_code:worker')[0]['source_seq'],0)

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
