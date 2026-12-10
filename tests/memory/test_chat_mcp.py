import io
import json
import sqlite3
import unittest

from cos_memory.chat import store
from cos_memory.chat.mcp import MemoryMCP, serve
from cos_memory.store.schema import create_schema


class ChatMCPTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        create_schema(self.db)
        for log, project in [('own', 'p1'), ('worker', 'p1'), ('outside', 'p2')]:
            self.db.execute('INSERT INTO logs(log_id,agent,project,title,cwd,created_at,updated_at,total) VALUES(?,?,?, ?,NULL,?,?,1)', (log,'pi',project,log,'2025-01-01T00:00:00','2025-01-01T00:00:00'))
            body = store.put_body(self.db, f'hello {log}')
            self.db.execute('INSERT INTO messages VALUES(?,?,?,?,?,?,?,?,?)',(log,0,'talk','2025-01-01T00:00:00','src','0','uid-'+log,body,len(log)+6))
            self.db.execute('INSERT INTO chat_nodes VALUES(?,?,?,?,?,?)',(log,0,0,f'saved leaf {log}','original','now'))
        self.db.execute("INSERT INTO refs VALUES('own',0,'worker','linked','delegate',NULL)")
        self.db.execute("INSERT INTO refs VALUES('own',0,'outside','linked','delegate',NULL)")
        self.db.execute("INSERT INTO refs VALUES('own',0,NULL,'unlinked','return','unknown-session')")
        self.db.execute("INSERT INTO refs VALUES('own',0,NULL,'unlinked','delegate','/synthetic/private/workspace')")
        self.db.execute("INSERT INTO knowledge_origins VALUES('by-hand',1,'manual','owner',NULL,'now',NULL,NULL,NULL)")
        self.db.execute("INSERT INTO chat_knowledge_origins VALUES('safe',1,'worker',0,1)")
        self.db.execute("INSERT INTO chat_knowledge_origins VALUES('leak',1,'outside',0,0)")
        long_body = store.put_body(self.db, 'x' * 25010)
        self.db.execute('INSERT INTO messages VALUES(?,?,?,?,?,?,?,?,?)',('own',1,'talk','2025-01-01T00:00:01','src','1','uid-own-long',long_body,25010))
        self.db.execute("UPDATE logs SET total=2 WHERE log_id='own'")
        self.db.execute("INSERT INTO chat_nodes VALUES('own',0,1,'final saved leaf','original','now')")
        self.db.commit()
        self.server = MemoryMCP(self.db, own_log='own', scope='project', project='p1')

    def test_stdio_initialize_tools_and_six_tools(self):
        early_branch = self.server.call('memory_zoom', {'log':'own','id':0,'n':2})
        self.assertEqual(early_branch['content']['children'][0]['text'], 'saved leaf own')
        reqs = [
            {'jsonrpc':'2.0','id':1,'method':'initialize','params':{}},
            {'jsonrpc':'2.0','id':2,'method':'tools/list'},
            {'jsonrpc':'2.0','id':999,'method':'notifications/initialized'},
            *[{'jsonrpc':'2.0','id':i+3,'method':'tools/call','params':{'name':name,'arguments':args}} for i,(name,args) in enumerate([
                ('memory_view',{}),('memory_zoom',{'log':'own','id':0,'n':1}),('memory_date',{'log':'own','id':0}),
                ('memory_logs',{}),('memory_search',{'query':'hello'}),('memory_origin',{'knowledge_id':'safe'})])]
        ]
        reqs.extend([
            {'jsonrpc':'2.0','id':9,'method':'tools/call','params':{'name':'memory_zoom','arguments':{'log':'own','id':1,'n':1,'page':1}}},
            {'jsonrpc':'2.0','id':10,'method':'tools/call','params':{'name':'memory_zoom','arguments':{'log':'own','id':0,'n':2}}},
        ])
        output=io.StringIO(); serve(self.server, io.StringIO(''.join(json.dumps(x)+'\n' for x in reqs)), output)
        replies=[json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual(len(replies), 10)
        self.assertEqual(replies[0]['result']['protocolVersion'], '2025-03-26')
        self.assertEqual(len(replies[1]['result']['tools']), 6)
        call_results=[json.loads(r['result']['content'][0]['text']) for r in replies[2:]]
        self.assertIn('<memory log="own"', call_results[0]['text'])
        self.assertEqual(call_results[1]['content']['text'], 'hello own')
        self.assertEqual(next(ref for ref in call_results[1]['refs'] if ref['state']=='linked')['target_log_id'],'worker')
        self.assertEqual(call_results[4][0]['id'],0)
        paged = self.server.call('memory_zoom', {'log':'own','id':1,'n':1,'page':1})
        self.assertEqual(paged['content']['text'], 'x' * 10)
        self.assertEqual(paged['content']['pages'], 2)
        branch = self.server.call('memory_zoom', {'log':'own','id':0,'n':2})
        self.assertEqual([child['id'] for child in branch['content']['children']], [0,1])
        self.assertEqual(call_results[5], [{'log_id':'worker','start_seq':0,'end_seq':1,'version':1}])
        self.assertEqual(json.loads(replies[8]['result']['content'][0]['text'])['content']['text'], 'x' * 10)
        self.assertEqual([child['id'] for child in json.loads(replies[9]['result']['content'][0]['text'])['content']['children']], [0,1])
        self.assertNotIn('outside', str(call_results[3]))
        outside_ref = next(ref for ref in call_results[1]['refs'] if ref['state']=='out_of_scope')
        self.assertEqual(outside_ref['target_log_id'], None)

    def test_unknown_method_and_failed_calls_keep_the_session_usable(self):
        def call(ident, name, args):
            return {'jsonrpc':'2.0','id':ident,'method':'tools/call','params':{'name':name,'arguments':args}}
        reqs = [
            {'jsonrpc':'2.0','id':0,'method':'server/discover','params':{}},
            {'jsonrpc':'2.0','id':1,'method':'initialize','params':{}},
            {'jsonrpc':'2.0','method':'notifications/initialized'},
            {'jsonrpc':'2.0','id':2,'method':'ping'},
            {'jsonrpc':'2.0','id':3,'method':'tools/list'},
            call(4, 'memory_search', {}),
            call(5, 'no_such_tool', {}),
            call(6, 'memory_zoom', {'log':'own','id':'0','n':1}),
            call(7, 'memory_logs', {'limit':1}),
        ]
        output=io.StringIO(); serve(self.server, io.StringIO(''.join(json.dumps(x)+'\n' for x in reqs)), output)
        replies=[json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual([reply['id'] for reply in replies], list(range(8)))
        self.assertEqual(replies[0], {'jsonrpc':'2.0','id':0,'error':{'code':-32601,'message':'Method not found'}})
        self.assertEqual(replies[1]['result']['serverInfo']['name'], 'cos-memory')
        self.assertEqual(replies[2]['result'], {})
        self.assertEqual(len(replies[3]['result']['tools']), 6)
        for reply in replies[4:7]: self.assertTrue(reply['result']['isError'])
        self.assertEqual(len(json.loads(replies[7]['result']['content'][0]['text'])), 1)

    def test_logs_and_view_do_not_read_message_bodies(self):
        denied = [True]
        def authorize(action, arg1, arg2, database, source):
            if denied[0] and action == sqlite3.SQLITE_READ and arg1 == 'message_bodies':
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK
        self.db.set_authorizer(authorize)
        logs = self.server.call('memory_logs', {})
        own = next(log for log in logs if log['log_id'] == 'own')
        self.assertEqual(own['latest'], 'final saved leaf')
        view = self.server.call('memory_view', {'log':'own'})
        self.assertIn('saved leaf own', view['text'])
        self.assertIn('final saved leaf', view['text'])
        denied[0] = False
        zoom = self.server.call('memory_zoom', {'log':'own','id':1,'n':1})
        self.assertEqual(zoom['content']['text'], 'x' * 25000)
        search = self.server.call('memory_search', {'query':'x'})
        self.assertTrue(any('x' in result['excerpt'] for result in search))

    def test_out_of_scope_and_unknown_reference_are_preserved(self):
        self.assertEqual(self.server.call('memory_view',{'log':'outside'}), {'error':'範囲外'})
        self.assertEqual(self.server.call('memory_date',{'log':'outside','id':0}), {'error':'範囲外'})
        self.assertEqual(self.server.call('memory_search',{'query':'hello','log':'outside'}), {'error':'範囲外'})
        self.assertEqual(self.server.call('memory_origin',{'knowledge_id':'by-hand'}), [])
        self.assertEqual(self.server.call('memory_origin',{'knowledge_id':'safe'}), [{'log_id':'worker','start_seq':0,'end_seq':1,'version':1}])
        self.assertEqual(self.server.call('memory_origin',{'knowledge_id':'leak'}), {'error':'範囲外'})
        zoom=self.server.call('memory_zoom',{'log':'own','id':0,'n':1})
        unlinked = next(ref for ref in zoom['refs'] if ref.get('candidate') == 'unknown-session')
        self.assertEqual(unlinked['state'],'unlinked')
        self.assertNotIn('/synthetic/private/workspace', str(zoom['refs']))
        # Notifications are one-way, and unsupported versions negotiate to our current version.
        self.assertIsNone(self.server.handle({'jsonrpc':'2.0','id':99,'method':'notifications/custom'}))
        response = self.server.handle({'jsonrpc':'2.0','id':100,'method':'initialize','params':{'protocolVersion':'unknown'}})
        self.assertEqual(response['result']['protocolVersion'], '2025-03-26')

    def test_full_scope_allows_cross_project_while_project_scope_isolates(self):
        full_server = MemoryMCP(self.db, own_log='own', scope='full', project=None)
        self.assertIn('saved leaf outside', full_server.call('memory_view', {'log': 'outside'})['text'])
        self.assertEqual(len(full_server.call('memory_logs', {})), 3)
        self.assertEqual(self.server.call('memory_search', {'query': 'hello outside'}), [])


if __name__ == '__main__':
    unittest.main()
