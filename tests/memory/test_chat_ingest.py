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
        self._saved_env={key:__import__('os').environ.get(key) for key in ('HOME','COS_HOME','COS_MEMORY_HOME','AI_COMPANION_HOME')}
        self.addCleanup(self._restore_env)
        isolated=Path(self.tmp.name)/'isolated-home'; isolated.mkdir()
        for key in self._saved_env: __import__('os').environ[key]=str(isolated)
        self.external_home=Path(self.tmp.name)/'external-home'; self.external_home.mkdir()
        self.home_sentinel=self.external_home/'sentinel'; self.home_sentinel.write_text('unchanged')
        self.db=sqlite3.connect(':memory:'); self.db.row_factory=sqlite3.Row
        self.addCleanup(self.db.close)
        self.redactor=Redactor(b'x'*32)

    def _restore_env(self):
        import os
        for key,value in self._saved_env.items():
            if value is None: os.environ.pop(key,None)
            else: os.environ[key]=value

    def source(self, agent, text):
        p=Path(self.tmp.name)/f'{agent}.jsonl'; p.write_text(text,encoding='utf8'); return p

    def test_session_metadata_columns_and_allowed_project_repair_are_idempotent(self):
        cwd=str(Path(self.tmp.name)/'repo'); Path(cwd).mkdir()
        allowed=SimpleNamespace(id='repo-project',paths=(cwd,))
        formats={
          'pi': ('{"type":"session","id":"pi-s","cwd":"'+cwd+'"}\n{"type":"message","id":"m1","timestamp":"2026-01-01","message":{"role":"user","content":"hello"}}\n','pi-s'),
          'claude_code': (json.dumps({'type':'user','uuid':'c1','sessionId':'claude-s','cwd':cwd,'message':{'content':'hello'}})+'\n','claude-s'),
          'codex': (json.dumps({'type':'session_meta','payload':{'session_id':'codex-s','cwd':cwd}})+'\n'+json.dumps({'type':'event_msg','payload':{'type':'user_message','message':'hello'}})+'\n','codex-s'),
          'hermes': (json.dumps({'role':'user','message_uid':'h1','session_id':'hermes-s','content':'hello'})+'\n','hermes-s')}
        for agent,(payload,session) in formats.items():
            if agent=='hermes':
                path=Path(self.tmp.name)/'hermes.sqlite3'; db=sqlite3.connect(path)
                db.executescript('CREATE TABLE sessions(id TEXT,source TEXT); CREATE TABLE messages(id INTEGER,session_id TEXT,role TEXT,content TEXT,timestamp TEXT,message_uid TEXT);')
                db.execute('INSERT INTO sessions VALUES (?,?)',(session,'local'))
                db.execute('INSERT INTO messages VALUES (1,?,?,?,?,?)',(session,'user','hello','2026-01-01','h1'))
                db.commit(); db.close()
            else: path=self.source(agent,payload)
            log=f'session:{agent}:{session}'
            from cos_memory.chat.store import ensure_schema
            ensure_schema(self.db)
            # Simulate the historical swapped columns without disturbing any message data.
            self.db.execute('INSERT INTO logs(log_id,agent,title,cwd,created_at,updated_at) VALUES (?,?,?,?,?,?)',(log,agent,cwd,session,'old','old'))
            ingest_file(self.db,agent,path,self.redactor,project='repo-project' if agent=='hermes' else None,projects=(allowed,))
            row=self.db.execute('SELECT title,cwd,project FROM logs WHERE log_id=?',(log,)).fetchone()
            self.assertEqual(tuple(row),(session,None if agent=='hermes' else cwd,'repo-project'),agent)
            self.assertEqual(self.home_sentinel.read_text(),'unchanged')
            body_count=self.db.execute('SELECT COUNT(*) FROM messages WHERE log_id=?',(log,)).fetchone()[0]
            ingest_file(self.db,agent,path,self.redactor,projects=(allowed,))
            self.assertEqual(self.db.execute('SELECT COUNT(*) FROM messages WHERE log_id=?',(log,)).fetchone()[0],body_count)

    def test_project_root_tie_is_ambiguous_but_longest_unique_root_wins(self):
        from cos_memory.chat.ingest import _project_for_cwd
        cwd=str(Path(self.tmp.name)/'repo'/'child'); Path(cwd).mkdir(parents=True)
        projects=(SimpleNamespace(id='alpha',paths=(str(Path(self.tmp.name)/'repo'),)),
                  SimpleNamespace(id='zeta',paths=(str(Path(self.tmp.name)/'repo'),)))
        self.assertIsNone(_project_for_cwd(cwd,projects))
        nested=SimpleNamespace(id='nested',paths=(cwd,))
        self.assertEqual(_project_for_cwd(cwd,(*projects,nested)),'nested')

    def test_external_worktree_maps_only_by_unique_git_common_dir(self):
        from cos_memory.chat.ingest import _project_for_cwd
        base=Path(self.tmp.name)/'synthetic'; repo=base/'repo'; worktree=base/'orca'/'repo'/'ticket'
        (repo/'.git').mkdir(parents=True); worktree.mkdir(parents=True)
        common=repo/'.git'
        gitdir=common/'worktrees'/'ticket'; gitdir.mkdir(parents=True)
        (gitdir/'commondir').write_text('../..')
        (worktree/'.git').write_text(f'gitdir: {gitdir}')
        project=SimpleNamespace(id='allowed-repo',paths=(str(repo),))
        self.assertEqual(_project_for_cwd(str(worktree), (project,)), 'allowed-repo')
        other=SimpleNamespace(id='other',paths=(str(repo),))
        self.assertIsNone(_project_for_cwd(str(worktree), (project,other)))
        unlinked=base/'elsewhere'; unlinked.mkdir()
        self.assertIsNone(_project_for_cwd(str(unlinked), (project,)))

    def test_metadata_sync_repairs_only_evidenced_fields_and_preserves_refs_and_origins(self):
        from cos_memory.chat.store import ensure_schema
        from cos_memory.chat.segment import ensure_schema as ensure_segment_schema
        ensure_schema(self.db); ensure_segment_schema(self.db)
        cwd=str(Path(self.tmp.name)/'repo'); Path(cwd).mkdir()
        project=SimpleNamespace(id='right-project',paths=(cwd,))
        path=self.source('claude_code',json.dumps({'type':'user','uuid':'u1','sessionId':'s1','cwd':cwd,'message':{'content':'kept body'}})+'\n')
        log='session:claude_code:s1'; now='now'
        self.db.execute('INSERT INTO logs(log_id,agent,project,title,cwd,created_at,updated_at) VALUES (?,?,?,?,?,?,?)',
                        (log,'claude_code','wrong-project',cwd,'s1',now,now))
        self.db.execute("INSERT INTO refs(source_log_id,source_seq,target_log_id,state,ref_type,candidate) VALUES (?,?,?,?,?,?)",
                        (log,0,'target','linked','delegate',None))
        self.db.execute('INSERT INTO chat_knowledge_origins VALUES (?,?,?,?,?)',('knowledge',1,log,0,0))
        ingest_file(self.db,'claude_code',path,self.redactor,projects=(project,))
        self.assertEqual(tuple(self.db.execute('SELECT title,cwd,project FROM logs WHERE log_id=?',(log,)).fetchone()),('s1',cwd,'right-project'))
        self.assertEqual(self.db.execute('SELECT body FROM message_bodies').fetchone()[0],'kept body')
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM refs WHERE source_log_id=?',(log,)).fetchone()[0],1)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM chat_knowledge_origins WHERE log_id=?',(log,)).fetchone()[0],1)

        # No current cwd evidence: don't erase valid user metadata or replace its project.
        unknown=self.source('claude_code',json.dumps({'type':'user','uuid':'u2','sessionId':'s2','message':{'content':'unknown'}})+'\n')
        other='session:claude_code:s2'
        self.db.execute('INSERT INTO logs(log_id,agent,project,title,cwd,created_at,updated_at) VALUES (?,?,?,?,?,?,?)',
                        (other,'claude_code','user-project','user title','/user/kept',now,now))
        ingest_file(self.db,'claude_code',unknown,self.redactor,projects=(project,))
        self.assertEqual(tuple(self.db.execute('SELECT title,cwd,project FROM logs WHERE log_id=?',(other,)).fetchone()),('s2','/user/kept','user-project'))
        ambiguous=self.source('claude_code',json.dumps({'type':'user','uuid':'u2b','sessionId':'s2','cwd':cwd,'message':{'content':'ambiguous'}})+'\n')
        duplicate_roots=(project,SimpleNamespace(id='other-project',paths=(cwd,)))
        ingest_file(self.db,'claude_code',ambiguous,self.redactor,projects=duplicate_roots)
        self.assertEqual(tuple(self.db.execute('SELECT title,cwd,project FROM logs WHERE log_id=?',(other,)).fetchone()),('s2',cwd,'user-project'))

        # Historical swapped columns without cwd metadata are recognizable by cwd=session ID.
        legacy=self.source('claude_code',json.dumps({'type':'user','uuid':'u3','sessionId':'s3','message':{'content':'legacy'}})+'\n')
        old='session:claude_code:s3'
        self.db.execute('INSERT INTO logs(log_id,agent,project,title,cwd,created_at,updated_at) VALUES (?,?,?,?,?,?,?)',
                        (old,'claude_code',None,'/former/cwd','s3',now,now))
        ingest_file(self.db,'claude_code',legacy,self.redactor,projects=(project,))
        self.assertEqual(tuple(self.db.execute('SELECT title,cwd,project FROM logs WHERE log_id=?',(old,)).fetchone()),('s3',None,None))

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
            offset_count=self.db.execute("SELECT COUNT(*) FROM chat_message_offsets WHERE log_id=?",(f'session:{agent}:{session}',)).fetchone()[0]
            self.assertEqual(offset_count,0 if agent=='hermes' else 2)

    def test_schema_11_to_12_adds_chat_constraints_without_touching_ct_data(self):
        from cos_memory.store.migrate import ensure_schema
        ensure_schema(self.db,target=11)
        self.db.execute("INSERT INTO ct_conversations VALUES ('main','created')")
        self.db.commit()
        ensure_schema(self.db,target=12)
        self.assertEqual(self.db.execute("SELECT created_at FROM ct_conversations WHERE conv_id='main'").fetchone()[0],'created')
        self.assertIn('cwd',{r[1] for r in self.db.execute('PRAGMA table_info(logs)')})
        from cos_memory.chat.store import put_body
        body=put_body(self.db,'text')
        now='now'
        for log in ('session:pi:a','session:pi:b'):
            self.db.execute('INSERT INTO logs(log_id,agent,title,created_at,updated_at) VALUES (?,?,?,?,?)',(log,'pi',log,now,now))
        self.db.execute("INSERT INTO messages VALUES ('session:pi:a',0,'user','t','same-source','1','same-uid',?,4)",(body,))
        self.db.execute("INSERT INTO messages VALUES ('session:pi:b',0,'user','t','same-source','1','same-uid',?,4)",(body,))
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute("INSERT INTO messages VALUES ('session:pi:a',1,'user','t','same-source','2','same-uid',?,4)",(body,))

    def test_pi_tool_call_with_task_workspace_becomes_delegate_leaf(self):
        p=Path(self.tmp.name)/'pi-tool.jsonl'
        rows=[{'type':'session','id':'pi-tool-session','cwd':str(self.tmp.name)},
              {'type':'message','id':'u1','parentId':None,'timestamp':'2026-01-01T00:00:00Z','message':{'role':'user','content':'do task'}},
              {'type':'message','id':'a1','parentId':'u1','timestamp':'2026-01-01T00:00:01Z','message':{'role':'assistant','content':[{'type':'toolCall','name':'terminal','arguments':{'command':'cos delegate --workspace /tmp/task-a'}}]}}]
        p.write_text(''.join(json.dumps(row)+'\n' for row in rows))
        result=ingest_file(self.db,'pi',p,self.redactor)
        kind,body=self.db.execute("SELECT m.kind,b.body FROM messages m JOIN message_bodies b USING(body_id) WHERE m.log_id=? AND m.source_uid='a1'",(result['log_id'],)).fetchone()
        self.assertEqual(kind,'delegate')
        self.assertIn('/tmp/task-a',body)

    def test_task_workspace_record_return_receipt_links_exact_return_leaf_to_worker_log(self):
        from cos_orchestrator.task_workspace import record_launch,record_return
        from cos_memory.chat.links import reconcile_task_workspaces,from_leaf
        from cos_memory.chat.store import ensure_schema,put_body
        ensure_schema(self.db)
        root=Path(self.tmp.name)/'workspaces'; workspace=root/'task-return'; task=workspace/'task'
        for part in ('launches','returns'): (task/part).mkdir(parents=True,exist_ok=True)
        repo=workspace/'repo'/'sample'; repo.mkdir(parents=True)
        (task/'index.yaml').write_text(json.dumps({'schema_version':1,'task_id':'task-return'}))
        (task/'overview.md').write_text('# task')
        (task/'launch-pending.json').write_text('{}')
        record_launch(workspace,'worker-return',agent='codex')
        report='Completed synthetic task.'
        receipt=record_return(workspace,'worker-return',report,verified=False)
        data=json.loads(receipt.read_text())
        self.assertEqual(data,{'session_id':'worker-return','report':report,'verified':False})
        self.db.execute("INSERT INTO logs(log_id,agent,title,cwd,created_at,updated_at) VALUES ('session:codex:worker-return','codex','worker',?,'now','now')",(str(repo),))
        self.db.execute("INSERT INTO logs(log_id,agent,title,created_at,updated_at) VALUES ('session:claude_code:manager','claude_code','manager','now','now')")
        body=put_body(self.db,report)
        self.db.execute("INSERT INTO messages VALUES ('session:claude_code:manager',0,'return','2026-01-01T00:00:04+00:00','return-source','1','r1',?,?)",(body,len(report.encode())))
        self.assertEqual(reconcile_task_workspaces(self.db,root,self.redactor),1)
        ref=from_leaf(self.db,'session:claude_code:manager',0)[0]
        self.assertEqual((ref['ref_type'],ref['target_log_id'],ref['state']),('return','session:codex:worker-return','linked'))

    def test_task_workspace_return_with_duplicate_leaf_candidates_stays_unlinked(self):
        from cos_orchestrator.task_workspace import record_launch,record_return
        from cos_memory.chat.links import reconcile_task_workspaces,to_worker,from_leaf
        from cos_memory.chat.store import ensure_schema,put_body
        ensure_schema(self.db)
        root=Path(self.tmp.name)/'workspaces'; workspace=root/'task-ambiguous'; task=workspace/'task'
        for part in ('launches','returns'): (task/part).mkdir(parents=True,exist_ok=True)
        repo=workspace/'repo'/'sample'; repo.mkdir(parents=True)
        (task/'index.yaml').write_text(json.dumps({'schema_version':1,'task_id':'task-ambiguous'}))
        (task/'overview.md').write_text('# task'); (task/'launch-pending.json').write_text('{}')
        record_launch(workspace,'worker-ambiguous',agent='codex')
        report='Repeated report text.'; record_return(workspace,'worker-ambiguous',report,verified=False)
        self.db.execute("INSERT INTO logs(log_id,agent,title,cwd,created_at,updated_at) VALUES ('session:codex:worker-ambiguous','codex','worker',?,'now','now')",(str(repo),))
        self.db.execute("INSERT INTO logs(log_id,agent,title,created_at,updated_at) VALUES ('session:claude_code:manager','claude_code','manager','now','now')")
        known_report='Previously confirmed return.'
        known_body=put_body(self.db,known_report); body=put_body(self.db,report)
        for seq,text,body_id in ((0,known_report,known_body),(1,report,body),(2,report,body)):
            self.db.execute("INSERT INTO messages VALUES ('session:claude_code:manager',?,'return','2026-01-01T00:00:04+00:00','return-source',?,?,?,?)",(seq,str(seq),f'r{seq}',body_id,len(text.encode())))
        from cos_memory.chat.links import attach
        attach(self.db,'session:claude_code:manager',0,target_log='session:codex:worker-ambiguous',ref_type='return')
        worker_body=put_body(self.db,'worker')
        self.db.execute("INSERT INTO messages VALUES ('session:codex:worker-ambiguous',0,'talk','2026-01-01T00:00:04+00:00','worker-source','1','w1',?,6)",(worker_body,))
        self.assertEqual(reconcile_task_workspaces(self.db,root,self.redactor),0)
        preserved=to_worker(self.db,'session:codex:worker-ambiguous')
        self.assertEqual([(ref['source_seq'],ref['state']) for ref in preserved],[(0,'linked')])
        self.assertEqual(from_leaf(self.db,'session:claude_code:manager',1)[0]['state'],'unlinked')
        self.assertEqual(from_leaf(self.db,'session:claude_code:manager',2)[0]['state'],'unlinked')

    def test_explicit_return_target_resolves_after_target_arrives(self):
        from cos_memory.chat.links import from_leaf, resolve_candidates
        target='session:codex:sub:x'
        payload=json.dumps({'type':'user','uuid':'r1','sessionId':'manager',
                            'cos_memory_ref':{'type':'return','target_log':target},
                            'message':{'content':'worker returned'}})+'\n'
        path=self.source('claude_code',payload)
        report=ingest_file(self.db,'claude_code',path,self.redactor)
        self.assertEqual(from_leaf(self.db,report['log_id'],0)[0]['state'],'unlinked')
        self.db.execute("INSERT INTO logs(log_id,agent,title,created_at,updated_at) VALUES (?,'codex','worker','now','now')",(target,))
        resolve_candidates(self.db)
        ingest_file(self.db,'claude_code',path,self.redactor)
        refs=from_leaf(self.db,report['log_id'],0)
        self.assertEqual([(r['state'],r['target_log_id']) for r in refs],[('linked',target)])

    def test_return_sender_session_id_links_to_exact_worker_log(self):
        from cos_memory.chat.links import from_leaf
        from cos_memory.chat.store import ensure_schema
        ensure_schema(self.db)
        self.db.execute("INSERT INTO logs(log_id,agent,title,created_at,updated_at) VALUES ('session:codex:worker-x','codex','worker','now','now')")
        payload=json.dumps({'type':'user','uuid':'r1','sessionId':'manager','sender_session_id':'worker-x','sender_agent':'codex','message':{'content':'worker returned'}})+'\n'
        path=self.source('claude_code',payload)
        report=ingest_file(self.db,'claude_code',path,self.redactor)
        ref=from_leaf(self.db,report['log_id'],0)[0]
        self.assertEqual((ref['state'],ref['target_log_id'] ),('linked','session:codex:worker-x'))

    def test_task_launch_receipt_links_unique_delegate_leaf_to_matching_worker_cwd(self):
        from cos_memory.chat.links import reconcile_task_workspaces,from_leaf,to_worker
        from cos_memory.chat.store import ensure_schema,put_body
        ensure_schema(self.db)
        root=Path(self.tmp.name)/'workspaces'; workspace=root/'task-a'; task=workspace/'task'; launches=task/'launches'
        launches.mkdir(parents=True)
        repo=workspace/'repo'/'sample'; repo.mkdir(parents=True)
        (task/'index.yaml').write_text(json.dumps({'task_id':'task-a','schema_version':1}))
        (launches/'worker-1.json').write_text(json.dumps({'session_id':'worker-1','launched_at':'2026-01-01T00:00:03+00:00'}))
        self.db.execute("INSERT INTO logs(log_id,agent,title,cwd,created_at,updated_at) VALUES ('session:claude_code:manager','claude_code','manager',NULL,'now','now')")
        self.db.execute("INSERT INTO logs(log_id,agent,title,cwd,created_at,updated_at) VALUES ('session:codex:worker-1','codex','worker',?, 'now','now')",(str(repo),))
        body=put_body(self.db,str(workspace.resolve()))
        self.db.execute("INSERT INTO messages VALUES ('session:claude_code:manager',0,'delegate','2026-01-01T00:00:02+00:00','synthetic','1','d1',?,?)",(body,len(str(workspace).encode())))
        worker_body=put_body(self.db,'worker')
        self.db.execute("INSERT INTO messages VALUES ('session:codex:worker-1',0,'talk','2026-01-01T00:00:04+00:00','synthetic-worker','1','w1',?,6)",(worker_body,))
        self.assertEqual(reconcile_task_workspaces(self.db,root),1)
        self.assertEqual(from_leaf(self.db,'session:claude_code:manager',0)[0]['target_log_id'],'session:codex:worker-1')
        self.assertEqual(to_worker(self.db,'session:codex:worker-1')[0]['source_log_id'],'session:claude_code:manager')

    def test_task_launch_without_unique_candidate_remains_unlinked(self):
        from cos_memory.chat.links import reconcile_task_workspaces,from_leaf
        from cos_memory.chat.store import ensure_schema,put_body
        ensure_schema(self.db)
        root=Path(self.tmp.name)/'workspaces'; workspace=root/'task-b'; task=workspace/'task'; launches=task/'launches'
        launches.mkdir(parents=True); repo=workspace/'repo'/'sample'; repo.mkdir(parents=True)
        (task/'index.yaml').write_text(json.dumps({'task_id':'task-b'}))
        (launches/'worker-2.json').write_text(json.dumps({'session_id':'worker-2','launched_at':'2026-01-01T00:00:03+00:00'}))
        self.db.execute("INSERT INTO logs(log_id,agent,title,cwd,created_at,updated_at) VALUES ('session:codex:worker-2','codex','worker',?,'now','now')",(str(repo),))
        self.db.execute("INSERT INTO logs(log_id,agent,title,created_at,updated_at) VALUES ('session:claude_code:manager','claude_code','manager','now','now')")
        body=put_body(self.db,str(workspace.resolve()))
        self.db.execute("INSERT INTO messages VALUES ('session:claude_code:manager',0,'delegate','2026-01-01T00:00:02+00:00','src','1','d1',?,30)",(body,))
        self.db.execute("INSERT INTO messages VALUES ('session:claude_code:manager',1,'delegate','2026-01-01T00:00:04+00:00','src','2','d2',?,30)",(body,))
        worker_body=put_body(self.db,'worker'); self.db.execute("INSERT INTO messages VALUES ('session:codex:worker-2',0,'talk','2026-01-01T00:00:04+00:00','src-worker','1','w2',?,6)",(worker_body,))
        self.assertEqual(reconcile_task_workspaces(self.db,root),0)
        self.assertEqual(from_leaf(self.db,'session:codex:worker-2',0)[0]['state'],'unlinked')

    def test_same_uid_in_distinct_sessions_is_not_dropped(self):
        data=''.join(json.dumps({'type':'user','uuid':'same','sessionId':sid,'message':{'content':sid}})+'\n' for sid in ('sess-a','sess-b'))
        path=self.source('claude_code',data)
        result=ingest_file(self.db,'claude_code',path,self.redactor)
        self.assertEqual(result['added'],2)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM messages').fetchone()[0],2)

    def test_appending_message_preserves_existing_folded_summary(self):
        from cos_memory.chat.view import build_view
        path=self.source('claude_code',''.join(json.dumps({'type':'user','uuid':uid,'sessionId':'append','timestamp':f'2026-01-0{n}T00:00:00Z','message':{'content':content}})+'\n' for uid,n,content in (('a',1,'a'*700),('b',2,'b'*700))))
        log='session:claude_code:append'
        ingest_file(self.db,'claude_code',path,self.redactor)
        calls=[]
        build_view(self.db,log,100,summarize=lambda lines: calls.append(lines) or ('existing folded summary',10))
        self.assertTrue(calls)
        self.assertEqual(tuple(self.db.execute('SELECT text,method FROM chat_nodes WHERE log_id=? AND level=1 AND node_index=0',(log,)).fetchone()),('existing folded summary','summary'))
        with path.open('a') as f:
            f.write(json.dumps({'type':'user','uuid':'c','sessionId':'append','timestamp':'2026-01-03T00:00:00Z','message':{'content':'tail'}})+'\n')
        ingest_file(self.db,'claude_code',path,self.redactor)
        self.assertEqual(tuple(self.db.execute('SELECT text,method FROM chat_nodes WHERE log_id=? AND level=1 AND node_index=0',(log,)).fetchone()),('existing folded summary','summary'))
        calls.clear()
        view=build_view(self.db,log,100,summarize=lambda lines: calls.append(lines) or ('unexpected',10))
        self.assertEqual(calls,[])
        self.assertIn((1,0),view['nodes'])

    def test_multiple_sources_resequence_late_older_message_chronologically(self):
        from cos_memory.chat.ingest import get_body
        late=self.source('claude_code',json.dumps({'type':'user','uuid':'later','sessionId':'shared','timestamp':'2026-01-02T00:00:00Z','message':{'content':'later'}})+'\n')
        early=Path(self.tmp.name)/'early.jsonl'
        early.write_text(json.dumps({'type':'user','uuid':'earlier','sessionId':'shared','timestamp':'2026-01-01T00:00:00Z','message':{'content':'earlier'}})+'\n')
        ingest_file(self.db,'claude_code',late,self.redactor)
        log='session:claude_code:shared'
        from cos_memory.chat.links import attach,from_leaf
        attach(self.db,log,0,target_log=None,ref_type='delegate',candidate='unresolved')
        ingest_file(self.db,'claude_code',early,self.redactor)
        self.assertEqual([get_body(self.db,log,i) for i in (0,1)],['earlier','later'])
        self.assertEqual(from_leaf(self.db,log,1)[0]['candidate'],'unresolved')
        leaves=self.db.execute('SELECT node_index,text FROM chat_nodes WHERE log_id=? AND level=0 ORDER BY node_index',(log,)).fetchall()
        self.assertEqual([(row[0],row[1]) for row in leaves],[(0,'earlier'),(1,'later')])
        self.assertEqual(self.db.execute('SELECT nodes FROM chat_views WHERE log_id=?',(log,)).fetchone(),None)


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

    def test_generation_proof_requires_complete_matching_chat_and_native_snapshot(self):
        import hashlib
        from cos_memory.store.migrate import ensure_schema
        ensure_schema(self.db)
        p=self.source('claude_code', ''.join(json.dumps({'type':'user','uuid':f'u{i}','sessionId':'s','message':{'content':f'line {i}'}})+'\n' for i in range(2)))
        raw=p.read_bytes(); st=p.stat()
        self.db.execute("INSERT INTO log_sources(source_id,agent_kind,path) VALUES ('native','claude_code',?)", (str(p),))
        self.db.execute("INSERT INTO watermarks VALUES ('native',1,?,?,?,?,?,'1','now')", (str(st.st_ino),str(st.st_dev),len(raw),hashlib.sha256(raw).hexdigest(),len(raw)))
        ticks=iter((0.0,2.0))
        ingest_file(self.db,'claude_code',p,self.redactor,deadline=1.0,clock=lambda:next(ticks,2.0))
        self.assertIsNone(self.db.execute('SELECT 1 FROM chat_source_generation_proofs').fetchone())
        ingest_file(self.db,'claude_code',p,self.redactor)
        self.assertEqual(tuple(self.db.execute('SELECT native_source_id,generation,committed_offset FROM chat_source_generation_proofs').fetchone()), ('native',1,len(raw)))
        p.write_text(json.dumps({'type':'user','uuid':'replacement','sessionId':'s','message':{'content':'new'}})+'\n')
        ingest_file(self.db,'claude_code',p,self.redactor)
        self.assertIsNone(self.db.execute('SELECT 1 FROM chat_source_generation_proofs').fetchone())

    def test_native_replacement_keeps_old_messages_and_proves_new_generation(self):
        import hashlib
        from cos_memory.store.migrate import ensure_schema
        ensure_schema(self.db)
        for agent in ('claude_code','codex'):
            def payload(uid):
                if agent=='claude_code':
                    return json.dumps({'type':'user','uuid':uid,'sessionId':'s','message':{'content':uid}})+'\n'
                return json.dumps({'type':'session_meta','payload':{'session_id':'s'}})+'\n'+json.dumps({'type':'event_msg','payload':{'type':'user_message','id':uid,'message':uid}})+'\n'
            p=self.source(agent,payload('old'))
            self.db.execute('INSERT INTO log_sources(source_id,agent_kind,path) VALUES (?,?,?)',(agent,agent,str(p)))
            def watermark(generation):
                raw=p.read_bytes(); st=p.stat()
                self.db.execute('INSERT INTO watermarks VALUES (?,?,?,?,?,?,?,?,?)',(agent,generation,str(st.st_ino),str(st.st_dev),len(raw),hashlib.sha256(raw).hexdigest(),len(raw),'1','now'))
            watermark(1)
            ingest_file(self.db,agent,p,self.redactor,project='p')
            old=[row[0] for row in self.db.execute('SELECT source_uid FROM messages WHERE log_id=?',(f'session:{agent}:s',))]
            self.assertTrue(old)
            # Reusing an old native UID must still produce a separate stored identity.
            p.write_text(payload('new') + payload('old'))
            # Until native ingestion records the replacement, the old snapshot is untouched.
            self.assertGreater(ingest_file(self.db,agent,p,self.redactor,project='p')['pending'],0)
            watermark(2)
            ingest_file(self.db,agent,p,self.redactor,project='p')
            uids={row[0] for row in self.db.execute('SELECT source_uid FROM messages WHERE log_id=?',(f'session:{agent}:s',))}
            self.assertTrue(set(old) <= uids)
            self.assertTrue(any(uid.startswith('gen:2:') for uid in uids))
            self.assertEqual(self.db.execute('SELECT generation FROM chat_source_generation_proofs WHERE native_source_id=?',(agent,)).fetchone()[0],2)

    def test_shared_hermes_membership_records_unvisited_session_before_deadline(self):
        from cos_memory.chat.segment import triage_intervals
        dbpath=Path(self.tmp.name)/'shared.sqlite3'
        source=sqlite3.connect(dbpath)
        source.executescript('CREATE TABLE sessions(id TEXT,source TEXT); CREATE TABLE messages(id INTEGER,session_id TEXT,role TEXT,content TEXT,timestamp TEXT,message_uid TEXT);')
        source.executemany('INSERT INTO sessions VALUES (?,?)',[('s1','local'),('s2','local')])
        source.executemany('INSERT INTO messages VALUES (?,?,?,?,?,?)',[(1,'s1','user','one',1,'u1'),(2,'s2','user','two',2,'u2')])
        source.commit(); source.close()
        prior=self.source('hermes',json.dumps({'role':'user','message_uid':'prior','session_id':'s2','content':'prior'})+'\n')
        ingest_file(self.db,'hermes',prior,self.redactor,project='p')
        ticks=iter((0.0,2.0))
        result=ingest_file(self.db,'hermes',dbpath,self.redactor,project='p',deadline=1.0,clock=lambda:next(ticks,2.0))
        self.assertEqual(result['pending'],1)
        key='hermes:'+str(dbpath.resolve())
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM chat_source_sessions WHERE source_key=?',(key,)).fetchone()[0],2)
        self.assertEqual(triage_intervals(self.db,'session:hermes:s2',[],pending_sources={key}),([],['triage_chat_sync_pending']))
        other=self.source('hermes',json.dumps({'role':'user','message_uid':'other','session_id':'s3','content':'other'})+'\n')
        ingest_file(self.db,'hermes',other,self.redactor,project='p')
        self.assertNotIn('triage_chat_sync_pending',triage_intervals(self.db,'session:hermes:s3',[],pending_sources={key})[1])
        source=sqlite3.connect(dbpath)
        source.execute("INSERT INTO sessions VALUES ('s3','local')")
        source.execute("INSERT INTO messages VALUES (3,'s3','user','new',3,'u3')")
        source.commit(); source.close()
        self.assertEqual(triage_intervals(self.db,'session:hermes:s3',[],pending_sources={key}),([],['triage_chat_sync_pending']))
        ingest_file(self.db,'hermes',dbpath,self.redactor,project='p')
        self.assertNotIn('triage_chat_sync_pending',triage_intervals(self.db,'session:hermes:s2',[],pending_sources=set())[1])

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

    def test_deferred_pi_header_records_only_its_session_membership(self):
        from cos_memory.chat.ingest import sync
        p=self.source('pi',json.dumps({'type':'session','id':'same-session'})+'\n')
        ticks=iter((0.0,2.0))
        result=sync(self.db,[('pi',p)],self.redactor,time_budget_seconds=2.0,clock=lambda:next(ticks,3.0))
        self.assertIsNone(result[0]['pending'])
        self.assertEqual(tuple(self.db.execute('SELECT source_key,log_id FROM chat_source_sessions').fetchone()),
                         ('pi:'+str(p.resolve()),'session:pi:same-session'))

    def test_sync_rotates_source_start_across_deadline_limited_calls(self):
        from cos_memory.chat.ingest import sync
        sources=[]
        for index in range(300):
            path=Path(self.tmp.name)/f'source-{index}.jsonl'
            path.write_text(json.dumps({'type':'user','uuid':f'u{index}','sessionId':f's{index}','message':{'content':'body'}})+'\n')
            sources.append(('claude_code',path))

        def one_source_clock():
            ticks=iter((0.0,0.0,0.0,2.0))
            return lambda: next(ticks,2.0)

        first=sync(self.db,sources,self.redactor,time_budget_seconds=1.0,clock=one_source_clock())
        second=sync(self.db,sources,self.redactor,time_budget_seconds=1.0,clock=one_source_clock())
        self.assertEqual(sum(report['added'] for report in first),1)
        self.assertIsNone(first[1]['pending'])
        self.assertEqual(first[1]['source_key'], 'claude_code:'+str(sources[1][1].resolve()))
        self.assertIsNone(self.db.execute('SELECT 1 FROM chat_source_resume WHERE source_key=?',
                                         (first[1]['source_key'],)).fetchone())
        self.assertEqual(sum(report['added'] for report in second),1)
        self.assertEqual([row[0] for row in self.db.execute('SELECT source_key FROM chat_sync_cursor')],['claude_code:'+str(sources[1][1].resolve())])
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM messages').fetchone()[0],2)

    def test_sync_resumes_each_source_across_21_deadline_limited_calls(self):
        from cos_memory.chat.ingest import sync
        sources=[]
        for source_index in range(7):
            path=Path(self.tmp.name)/f'resume-{source_index}.jsonl'
            path.write_text(''.join(json.dumps({'type':'user','uuid':f'u{source_index}-{i}','sessionId':f's{source_index}','message':{'content':f'{source_index}-{i}'}})+'\n' for i in range(3)))
            sources.append(('claude_code',path))
        for _ in range(21):
            ticks=iter((0.0,0.0,0.0,2.0))
            sync(self.db,sources,self.redactor,time_budget_seconds=1.0,clock=lambda:next(ticks,2.0))
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM messages').fetchone()[0],21)
        self.assertEqual(self.db.execute('SELECT COUNT(DISTINCT source_uid) FROM messages').fetchone()[0],21)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM chat_source_resume').fetchone()[0],0)

    def test_resume_prefix_hash_serialized_bytes_scale_linearly(self):
        from unittest.mock import patch
        import cos_memory.chat.ingest as ingest
        original=ingest._advance_prefix_hash
        costs=[]
        for count in (64,128):
            path=Path(self.tmp.name)/f'linear-{count}.jsonl'
            path.write_text(''.join(json.dumps({'type':'user','uuid':f'u{i}','sessionId':f'linear-{count}','message':{'content':'x'*40}})+'\n' for i in range(count)))
            measured=[0]
            def counted(state,row,index,byte_counter=None):
                measured[0]+=len(json.dumps(row,ensure_ascii=False,separators=(',',':'),default=str).encode('utf-8'))
                return original(state,row,index,byte_counter)
            with patch.object(ingest,'_advance_prefix_hash',counted):
                ingest.ingest_file(self.db,'claude_code',path,self.redactor)
            costs.append(measured[0])
        self.assertLessEqual(costs[1],costs[0]*2.1)
        self.assertGreaterEqual(costs[1],costs[0]*1.9)

    def test_deadline_resume_survives_append_and_restarts_after_prefix_edit(self):
        from cos_memory.chat.ingest import sync
        path=self.source('claude_code','')
        def append(uid, body):
            with path.open('a', encoding='utf-8') as stream:
                stream.write(json.dumps({'type':'user','uuid':uid,'sessionId':'growing','message':{'content':body}})+'\n')
        for index in range(6):
            append(f'u{index}',f'body-{index}')
            ticks=iter((0.0,0.0,0.0,2.0))
            sync(self.db,[('claude_code',path)],self.redactor,time_budget_seconds=1.0,clock=lambda:next(ticks,2.0))
        sync(self.db,[('claude_code',path)],self.redactor,time_budget_seconds=None)
        rows=self.db.execute("SELECT source_uid FROM messages WHERE log_id='session:claude_code:growing' ORDER BY seq").fetchall()
        self.assertEqual([row[0] for row in rows],[f'u{i}' for i in range(6)])
        # A same-length edit in the already-consumed prefix invalidates the cursor.
        content=path.read_text(encoding='utf-8').replace('body-0','edit-0',1)
        path.write_text(content,encoding='utf-8')
        sync(self.db,[('claude_code',path)],self.redactor,time_budget_seconds=None)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM messages WHERE log_id='session:claude_code:growing'").fetchone()[0],6)

    def test_truncate_invalidates_resume_and_reimports_remaining_prefix(self):
        from cos_memory.chat.ingest import ingest_file
        path=Path(self.tmp.name)/'truncate.jsonl'
        original=''.join(json.dumps({'type':'user','uuid':f't{i}','sessionId':'truncate','message':{'content':f'v{i}'}})+'\n' for i in range(3))
        path.write_text(original)
        ticks=iter((0.0,2.0))
        ingest_file(self.db,'claude_code',path,self.redactor,deadline=1.0,clock=lambda:next(ticks,2.0))
        path.write_text(json.dumps({'type':'user','uuid':'t0','sessionId':'truncate','message':{'content':'changed'}})+'\n')
        ingest_file(self.db,'claude_code',path,self.redactor)
        body=self.db.execute("SELECT b.body FROM messages m JOIN message_bodies b USING(body_id) WHERE m.source_uid='t0'").fetchone()[0]
        self.assertEqual(body,'changed')
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM messages WHERE log_id='session:claude_code:truncate'").fetchone()[0],1)

    def test_late_tool_results_update_pi_and_codex_rows(self):
        fixtures={
            'pi': ([{'type':'session','id':'pi-late'}, {'type':'message','id':'call','parentId':None,'timestamp':'2026-01-01','message':{'role':'assistant','content':[{'type':'toolCall','id':'p-call','name':'read','arguments':{'path':'x'}}]}}, {'type':'message','id':'next','parentId':'call','timestamp':'2026-01-02','message':{'role':'user','content':'next'}}],
                   {'type':'message','id':'result','parentId':'next','timestamp':'2026-01-01T00:00:01Z','message':{'role':'user','content':[{'type':'toolResult','toolCallId':'p-call','content':'pi-result'}]}}),
            'codex': ([{'type':'response_item','payload':{'type':'function_call','call_id':'c-call','name':'read','arguments':'{"path":"x"}','turn_id':'turn-1'}}, {'type':'response_item','payload':{'type':'message','id':'next','role':'user','content':'next'}}],
                      {'type':'response_item','payload':{'type':'function_call_output','call_id':'c-call','output':'codex-result'}})
        }
        from cos_memory.chat.ingest import ingest_file
        for agent,(initial,late) in fixtures.items():
            path=Path(self.tmp.name)/f'late-{agent}.jsonl'
            path.write_text(''.join(json.dumps(row)+'\n' for row in initial))
            ticks=iter((0.0,2.0))
            ingest_file(self.db,agent,path,self.redactor,deadline=1.0,clock=lambda:next(ticks,2.0))
            with path.open('a',encoding='utf-8') as stream: stream.write(json.dumps(late)+'\n')
            ingest_file(self.db,agent,path,self.redactor)
            call_id='tool:p-call' if agent=='pi' else 'tool:c-call'
            body=self.db.execute('SELECT b.body FROM messages m JOIN message_bodies b USING(body_id) WHERE m.source_id=? AND m.source_uid=?',(f'{agent}:'+__import__('hashlib').sha256(str(path.resolve()).encode()).hexdigest()[:24],call_id)).fetchone()
            self.assertIsNotNone(body,agent)
            self.assertIn(f'{agent}-result',body[0],agent)

    def test_changed_body_invalidates_old_job_and_archives_published_origin(self):
        path=self.source('claude_code',json.dumps({'type':'user','uuid':'stable','sessionId':'history','message':{'content':'before'}})+'\n')
        report=ingest_file(self.db,'claude_code',path,self.redactor)
        log=report['log_id']
        from cos_memory.chat.segment import ensure_schema
        ensure_schema(self.db)
        self.db.execute("INSERT INTO chat_learn_jobs(log_id,start_seq,end_seq,state,result,created_at) VALUES(?,0,0,'completed','cached result','now')",(log,))
        self.db.execute("INSERT INTO chat_knowledge_origins VALUES('published-id',1,?,0,0)",(log,))
        path.write_text(json.dumps({'type':'user','uuid':'stable','sessionId':'history','message':{'content':'after'}})+'\n')
        ingest_file(self.db,'claude_code',path,self.redactor)
        job=self.db.execute('SELECT start_seq,end_seq,state,result FROM chat_learn_jobs WHERE log_id=?',(log,)).fetchone()
        self.assertEqual(job['state'],'invalidated')
        self.assertIn('cached result',job['result'])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM chat_knowledge_origins WHERE knowledge_id='published-id'").fetchone()[0],0)
        history=self.db.execute("SELECT reason,message_ids_json FROM chat_origin_history WHERE knowledge_id='published-id'").fetchone()
        self.assertEqual(history['reason'],'source_content_changed')
        self.assertIn('stable',history['message_ids_json'])

    def test_deadline_append_resume_for_pi_claude_and_codex(self):
        from cos_memory.chat.ingest import sync
        for agent in ('pi','claude_code','codex'):
            path=Path(self.tmp.name)/f'growing-{agent}.jsonl'
            if agent=='pi':
                path.write_text(json.dumps({'type':'session','id':f'{agent}-session'})+'\n')
            else: path.write_text('')
            for index in range(3):
                uid=f'{agent}-{index}'
                if agent=='pi':
                    item={'type':'message','id':uid,'parentId':None if index==0 else f'{agent}-{index-1}','timestamp':'2026-01-01','message':{'role':'user','content':uid}}
                elif agent=='claude_code': item={'type':'user','uuid':uid,'sessionId':f'{agent}-session','message':{'content':uid}}
                else: item={'type':'response_item','payload':{'type':'message','id':uid,'role':'user','content':uid}}
                with path.open('a',encoding='utf-8') as stream: stream.write(json.dumps(item)+'\n')
                ticks=iter((0.0,0.0,0.0,2.0))
                sync(self.db,[(agent,path)],self.redactor,time_budget_seconds=1.0,clock=lambda:next(ticks,2.0))
            sync(self.db,[(agent,path)],self.redactor,time_budget_seconds=None)
            self.assertEqual(self.db.execute('SELECT COUNT(*) FROM messages WHERE source_id=?',(f'{agent}:'+__import__('hashlib').sha256(str(path.resolve()).encode()).hexdigest()[:24],)).fetchone()[0],3,agent)

    def test_late_claude_tool_result_updates_existing_body_and_leaf(self):
        from cos_memory.chat.ingest import sync
        path=Path(self.tmp.name)/'late-tool.jsonl'
        records=[{'type':'user','uuid':'u','sessionId':'late','message':{'content':'go'}},
                 {'type':'assistant','uuid':'a','sessionId':'late','message':{'content':[{'type':'tool_use','id':'call-1','name':'read','input':{'path':'x'}}]}}]
        path.write_text(''.join(json.dumps(record)+'\n' for record in records))
        ticks=iter((0.0,0.0,0.0,0.0,2.0))
        sync(self.db,[('claude_code',path)],self.redactor,time_budget_seconds=1.0,clock=lambda:next(ticks,2.0))
        log='session:claude_code:late'
        row=self.db.execute("SELECT m.seq,m.body_id,b.body FROM messages m JOIN message_bodies b USING(body_id) WHERE m.source_uid='tool:call-1'").fetchone()
        self.assertIsNotNone(row)
        old_body_id=row['body_id']
        result={'type':'user','uuid':'r','sessionId':'late','message':{'content':[{'type':'tool_result','tool_use_id':'call-1','content':'done'}]}}
        with path.open('a',encoding='utf-8') as stream: stream.write(json.dumps(result)+'\n')
        sync(self.db,[('claude_code',path)],self.redactor,time_budget_seconds=None)
        updated=self.db.execute("SELECT m.seq,m.body_id,m.byte_len,b.body FROM messages m JOIN message_bodies b USING(body_id) WHERE m.source_uid='tool:call-1'").fetchone()
        self.assertNotEqual(updated['body_id'],old_body_id)
        self.assertIn('done',updated['body'])
        leaf=self.db.execute('SELECT text FROM chat_nodes WHERE log_id=? AND level=0 AND node_index=?',(log,updated['seq'])).fetchone()
        self.assertIn('done',leaf['text'])

    def test_sync_resume_resets_on_source_replacement_and_old_cursor_is_compatible(self):
        from cos_memory.chat.ingest import sync
        path=self.source('claude_code',json.dumps({'type':'user','uuid':'old','sessionId':'replace','message':{'content':'old'}})+'\n')
        self.db.execute('CREATE TABLE chat_sync_cursor (cursor_id INTEGER PRIMARY KEY CHECK(cursor_id=1), source_key TEXT NOT NULL)')
        self.db.execute('INSERT INTO chat_sync_cursor VALUES (1,?)',('claude_code:'+str(path.resolve()),))
        ticks=iter((0.0,0.0,0.0,2.0))
        sync(self.db,[('claude_code',path)],self.redactor,time_budget_seconds=1.0,clock=lambda:next(ticks,2.0))
        path.write_text(json.dumps({'type':'user','uuid':'new','sessionId':'replace','message':{'content':'new'}})+'\n')
        sync(self.db,[('claude_code',path)],self.redactor,time_budget_seconds=None)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM messages WHERE source_uid='new'").fetchone()[0],1)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM messages').fetchone()[0],2)

    def test_native_hermes_sqlite_import_and_body_lookup(self):
        p=Path(self.tmp.name)/'hermes.sqlite3'
        src=sqlite3.connect(p)
        src.executescript('CREATE TABLE sessions(id TEXT, source TEXT); CREATE TABLE messages(id INTEGER,session_id TEXT,role TEXT,content TEXT,timestamp TEXT,message_uid TEXT);')
        src.execute("INSERT INTO sessions VALUES('hs','local')")
        src.execute("INSERT INTO sessions VALUES('hs-remote','remote')")
        src.execute("INSERT INTO messages VALUES(1,'hs','assistant','from hermes','2026-01-01T00:00:00Z','hm1')")
        src.execute("INSERT INTO messages VALUES(2,'hs-remote','assistant','remote source','2026-01-01T00:00:01Z','hm2')")
        src.commit(); src.close()
        result=ingest_file(self.db,'hermes',p,self.redactor)
        from cos_memory.chat.ingest import get_body
        self.assertEqual(result['total'],1)
        self.assertEqual(get_body(self.db,result['log_id'],0),'from hermes')
        remote=ingest_file(self.db,'hermes',p,self.redactor,hermes_sources=('local','remote'))
        self.assertIn('session:hermes:hs-remote',remote['log_ids'])
        src=sqlite3.connect(p)
        src.execute("INSERT INTO messages VALUES(3,'hs','user','appended','2026-01-02T00:00:00Z','hm3')")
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
