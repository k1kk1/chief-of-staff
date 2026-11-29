import io
import json
import sqlite3
import unittest

from cos_memory.chat import store
from cos_memory.chat.mcp import MemoryMCP, serve


class ChatMCPTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        store.ensure_schema(self.db)
        self.db.executescript('''CREATE TABLE knowledge_origins(knowledge_id TEXT,version INTEGER,origin TEXT,created_at TEXT);''')
        for log, project in [('own', 'p1'), ('worker', 'p1'), ('outside', 'p2')]:
            self.db.execute('INSERT INTO logs(log_id,agent,project,title,cwd,created_at,updated_at,total) VALUES(?,?,?, ?,NULL,?,?,1)', (log,'pi',project,log,'2025-01-01T00:00:00','2025-01-01T00:00:00'))
            body = store.put_body(self.db, f'hello {log}')
            self.db.execute('INSERT INTO messages VALUES(?,?,?,?,?,?,?,?,?)',(log,0,'talk','2025-01-01T00:00:00','src','0','uid-'+log,body,len(log)+6))
        self.db.execute("INSERT INTO refs VALUES('own',0,'worker','linked','delegate',NULL)")
        self.db.execute("INSERT INTO refs VALUES('own',0,'outside','linked','delegate',NULL)")
        self.db.execute("INSERT INTO refs VALUES('own',0,NULL,'unlinked','return','unknown-session')")
        self.db.execute("INSERT INTO knowledge_origins VALUES('k',1,'old-origin','now')")
        self.db.commit()
        self.server = MemoryMCP(self.db, own_log='own', scope='project', project='p1',
                                view_provider=lambda c, log, budget: {'log': log, 'budget': budget},
                                zoom_provider=lambda c, log, ident, n, page: f'{log}:{ident}:{n}:{page}')

    def test_stdio_initialize_tools_and_six_tools(self):
        reqs = [
            {'jsonrpc':'2.0','id':1,'method':'initialize','params':{}},
            {'jsonrpc':'2.0','id':2,'method':'tools/list'},
            {'jsonrpc':'2.0','id':999,'method':'notifications/initialized'},
            *[{'jsonrpc':'2.0','id':i+3,'method':'tools/call','params':{'name':name,'arguments':args}} for i,(name,args) in enumerate([
                ('memory_view',{}),('memory_zoom',{'log':'own','id':0,'n':1}),('memory_date',{'log':'own','id':0}),
                ('memory_logs',{}),('memory_search',{'query':'hello'}),('memory_origin',{'knowledge_id':'k'})])]
        ]
        output=io.StringIO(); serve(self.server, io.StringIO(''.join(json.dumps(x)+'\n' for x in reqs)), output)
        replies=[json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual(len(replies), 8)
        self.assertEqual(replies[0]['result']['protocolVersion'], '2025-03-26')
        self.assertEqual(len(replies[1]['result']['tools']), 6)
        call_results=[json.loads(r['result']['content'][0]['text']) for r in replies[2:]]
        self.assertEqual(call_results[0]['log'],'own')
        self.assertEqual(next(ref for ref in call_results[1]['refs'] if ref['state']=='linked')['target_log_id'],'worker')
        self.assertEqual(call_results[4][0]['id'],0)
        self.assertEqual(call_results[5], {'error': '出所の形式は未対応'})
        self.assertNotIn('outside', str(call_results[3]))
        outside_ref = next(ref for ref in call_results[1]['refs'] if ref['ref_type']=='delegate' and ref['target_log_id'] is None)
        self.assertEqual(outside_ref['state'], 'out_of_scope')

    def test_out_of_scope_and_unknown_reference_are_preserved(self):
        self.assertEqual(self.server.call('memory_view',{'log':'outside'}), {'error':'範囲外'})
        self.assertEqual(self.server.call('memory_date',{'log':'outside','id':0}), {'error':'範囲外'})
        self.assertEqual(self.server.call('memory_search',{'query':'hello','log':'outside'}), {'error':'範囲外'})
        self.assertEqual(self.server.call('memory_origin',{'knowledge_id':'k'}), {'error':'出所の形式は未対応'})
        self.db.execute('ALTER TABLE knowledge_origins ADD COLUMN log_id TEXT')
        self.db.execute('ALTER TABLE knowledge_origins ADD COLUMN id INTEGER')
        self.db.execute("INSERT INTO knowledge_origins(knowledge_id,version,origin,created_at,log_id,id) VALUES('safe',1,'x','now','worker',0)")
        self.db.execute("INSERT INTO knowledge_origins(knowledge_id,version,origin,created_at,log_id,id) VALUES('leak',1,'x','now','outside',0)")
        self.assertEqual(self.server.call('memory_origin',{'knowledge_id':'safe'}), [{'log_id':'worker','id':0,'version':1}])
        self.assertEqual(self.server.call('memory_origin',{'knowledge_id':'leak'}), {'error':'範囲外'})
        zoom=self.server.call('memory_zoom',{'log':'own','id':0,'n':1})
        unlinked = next(ref for ref in zoom['refs'] if ref['state'] == 'unlinked')
        self.assertEqual(unlinked['candidate'],'unknown-session')
        # Notifications are one-way, and unsupported versions negotiate to our current version.
        self.assertIsNone(self.server.handle({'jsonrpc':'2.0','id':99,'method':'notifications/custom'}))
        response = self.server.handle({'jsonrpc':'2.0','id':100,'method':'initialize','params':{'protocolVersion':'unknown'}})
        self.assertEqual(response['result']['protocolVersion'], '2025-03-26')


if __name__ == '__main__':
    unittest.main()
