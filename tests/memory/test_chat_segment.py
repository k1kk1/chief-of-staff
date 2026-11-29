import sqlite3
import unittest

from cos_memory.chat.segment import ensure_schema, record_origin, read_origins, render_segment
from cos_memory.chat.store import ensure_schema as ensure_chat_schema, put_body


class ChatSegmentTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        ensure_chat_schema(self.db)
        from cos_memory.chat.view import ensure_schema as ensure_view_schema
        ensure_view_schema(self.db)
        self.db.execute("INSERT INTO logs(log_id,agent,created_at,updated_at,total) VALUES ('l','pi','now','now',4)")
        for seq, body in enumerate(('a', 'b', 'c', 'd')):
            bid = put_body(self.db, body)
            self.db.execute("INSERT INTO messages VALUES ('l',?,'user',NULL,'s',?,?,?,1)", (seq, str(seq), str(seq), bid))
        for seq, body in enumerate(('a', 'b', 'c', 'd')):
            self.db.execute("INSERT INTO chat_nodes VALUES ('l',0,?,?, 'original','now')", (seq, body))
        self.db.commit()

    def tearDown(self):
        self.db.close()

    def test_inclusive_interval_exact_cover_and_fold_wait(self):
        self.db.execute("INSERT INTO chat_nodes VALUES ('l',1,0,'outside-inclusive-summary','summary','now')")
        self.assertEqual(render_segment(self.db, 'l', 1, 2), '1+1|b\n2+1|c')
        self.db.execute("UPDATE chat_nodes SET text='pending',method='provisional' WHERE log_id='l' AND level=1 AND node_index=0")
        self.assertIsNone(render_segment(self.db, 'l', 0, 1, max_chars=5))
        self.assertEqual(tuple(self.db.execute("SELECT log_id,level,node_index,priority FROM fold_queue").fetchone()), ('l',1,0,3))

    def test_triage_boundaries_are_preserved_for_non_codex_and_new_turn_append(self):
        from cos_memory.chat.segment import triage_intervals
        messages = (
            (0, 'user', '2026-01-01T00:00:00Z', 'Please keep this synthetic setting in mind.'),
            (1, 'talk', '2026-01-01T00:00:01Z', 'I will retain the setting.'),
            (2, 'user', '2026-01-01T00:01:00Z', 'Please remember this second synthetic choice.'),
            (3, 'talk', '2026-01-01T00:01:01Z', 'The second choice is noted.'),
        )
        for seq, kind, stamp, text in messages:
            self.db.execute("UPDATE messages SET kind=?,occurred_at=? WHERE log_id='l' AND seq=?", (kind,stamp,seq))
            self.db.execute("UPDATE chat_nodes SET text=?,method='original' WHERE log_id='l' AND level=0 AND node_index=?", (text,seq))
        self.assertEqual(triage_intervals(self.db, 'l', [])[0], [(0,1),(2,3)])
        self.db.execute("UPDATE logs SET agent='hermes' WHERE log_id='l'")
        self.assertEqual(triage_intervals(self.db, 'l', [])[0], [(0,1),(2,3)])
        self.db.execute("UPDATE logs SET agent='pi' WHERE log_id='l'")
        body = put_body(self.db, 'Please remember this appended synthetic decision.')
        self.db.execute("INSERT INTO messages VALUES ('l',4,'user','2026-01-01T00:02:00Z','s','4','4',?,50)", (body,))
        self.db.execute("INSERT INTO chat_nodes VALUES ('l',0,4,'Please remember this appended synthetic decision.','original','now')")
        self.assertEqual(triage_intervals(self.db, 'l', [])[0], [(0,1),(2,3),(4,4)])

    def test_tool_and_return_kinds_stay_inside_pi_learning_turn(self):
        from cos_memory.chat.segment import triage_intervals
        kinds = ('user','tool','return','talk')
        texts = ('Please remember this synthetic tool decision.',
                 '{"calls":[{"name":"synthetic","result":"success"}]}',
                 'Synthetic worker return record.', 'The work is complete.')
        for seq,(kind,text) in enumerate(zip(kinds,texts)):
            self.db.execute("UPDATE messages SET kind=?,occurred_at='2026-01-01T00:00:00Z',source_id='one-source',source_uid=? WHERE log_id='l' AND seq=?",
                            (kind,f'pi-{seq}',seq))
            self.db.execute("UPDATE chat_nodes SET text=? WHERE log_id='l' AND level=0 AND node_index=?", (text,seq))
        intervals, errors = triage_intervals(self.db,'l',[])
        self.assertEqual(errors, [])
        self.assertEqual(intervals, [(0,3)])
        # Unknown kinds still fail closed rather than being treated as assistant text.
        self.db.execute("UPDATE messages SET kind='unknown' WHERE log_id='l' AND seq=2")
        self.assertEqual(triage_intervals(self.db,'l',[]), ([],['chat_message_kind_unmapped']))

    def test_codex_intervals_map_triage_byte_boundaries_to_chat_sequences(self):
        from types import SimpleNamespace
        from cos_memory.chat.segment import triage_intervals
        from cos_memory.store.migrate import ensure_schema
        ensure_schema(self.db)
        self.db.execute("INSERT INTO projects VALUES ('p','[]','project','now')")
        self.db.execute("UPDATE logs SET agent='codex',project='p' WHERE log_id='l'")
        self.db.execute("INSERT INTO sessions(session_id,agent_kind,native_session_id,project_id,first_seen_at,last_seen_at) VALUES ('sess','codex','l','p','now','now')")
        self.db.execute("INSERT INTO log_sources(source_id,agent_kind,path,session_id) VALUES ('legacy-source','codex','/synthetic/codex.jsonl','sess')")
        self.db.execute("INSERT INTO chat_sources VALUES ('l','chat-source','/synthetic/codex.jsonl','fp',0)")
        for seq,uid in enumerate(('user-0','assistant-0','user-1','assistant-1')):
            self.db.execute("UPDATE messages SET source_id='chat-source',source_uid=? WHERE log_id='l' AND seq=?", (uid,seq))
        for uid,start,end in (('user-0',10,20),('assistant-0',20,30),('user-1',50,60),('assistant-1',60,70)):
            self.db.execute("INSERT INTO chat_message_offsets VALUES ('l','chat-source',?,?,?)", (uid,start,end))
        events = (
            ('start','turn_start',0,10,{'turn_id':'t','reason':'user_message','duration_ms':None}),
            ('user','user_message',10,20,{'text':'Please retain this meaningful synthetic request.','cwd':'/tmp/project'}),
            ('assistant','assistant_message',20,30,{'text':'Acknowledged.','cwd':'/tmp/project'}),
            ('end','turn_end',30,40,{'turn_id':'t','reason':'completed','duration_ms':1000}),
            ('start-2','turn_start',40,50,{'turn_id':'t2','reason':'user_message','duration_ms':None}),
            ('user-2','user_message',50,60,{'text':'Please retain this second meaningful synthetic request.','cwd':'/tmp/project'}),
            ('assistant-2','assistant_message',60,70,{'text':'Second acknowledgment.','cwd':'/tmp/project'}),
            ('end-2','turn_end',70,80,{'turn_id':'t2','reason':'completed','duration_ms':1000}),
        )
        for eid,kind,start,end,payload in events:
            self.db.execute("INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                            (eid,'sess','legacy-source',1,start,end,kind,'2026-01-01T00:00:00Z',__import__('json').dumps(payload),0,'1','test'))
        projects=[SimpleNamespace(id='p',paths=('/tmp/project',))]
        from cos_memory.chat.segment import ensure_schema as ensure_segment_schema
        ensure_segment_schema(self.db)
        self.db.execute("INSERT INTO chat_source_generation_proofs VALUES ('chat-source','legacy-source',1,80,'fp')")
        self.db.execute("INSERT INTO chat_message_generations SELECT log_id,source_id,source_uid,1 FROM messages WHERE source_id='chat-source'")
        self.assertEqual(triage_intervals(self.db,'l',projects), ([(0,1),(2,3)],[]))
        from cos_memory.chat.segment import extract_triage_candidates
        candidates, errors = extract_triage_candidates(self.db, 'l', projects)
        self.assertEqual(errors, [])
        self.assertEqual([c['message_ids'] for c in candidates], [['user-0','assistant-0'], ['user-1','assistant-1']])
        self.assertEqual({c['generation'] for c in candidates}, {1})
        self.db.execute("INSERT INTO chat_knowledge_origins VALUES ('published-k',1,'l',0,1)")
        self.db.execute("DELETE FROM chat_message_offsets WHERE source_uid='assistant-1'")
        missing, errors = extract_triage_candidates(self.db, 'l', projects)
        self.assertEqual([candidate['message_ids'] for candidate in missing], [['user-0','assistant-0']])
        self.assertIn('chat_source_offsets_missing', errors)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM chat_triage_candidates").fetchone()[0], 1)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM chat_knowledge_origins WHERE knowledge_id='published-k'").fetchone()[0], 1)
        self.db.execute("INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                        ('late-generation','sess','legacy-source',2,10,30,'assistant_message','2026-01-01T00:00:00Z','{}',0,'1','test'))
        self.db.execute("INSERT INTO chat_message_offsets VALUES ('l','chat-source','assistant-1',60,70)")
        mixed_generation, errors = extract_triage_candidates(self.db, 'l', projects)
        self.assertEqual([candidate['message_ids'] for candidate in mixed_generation], [['user-0','assistant-0'], ['user-1','assistant-1']])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM chat_triage_candidates WHERE log_id='l'").fetchone()[0], 2)
        self.db.execute("DELETE FROM events WHERE event_id='late-generation'")
        retried, errors = extract_triage_candidates(self.db, 'l', projects)
        self.assertEqual(errors, [])
        self.assertEqual(len(retried), 2)
        # A missing offset between the first candidate and the next known boundary
        # cannot be attributed safely, so neither potentially affected decision is emitted.
        self.db.execute("DELETE FROM chat_message_offsets WHERE source_uid='assistant-0'")
        ambiguous, errors = extract_triage_candidates(self.db, 'l', projects)
        self.assertEqual(ambiguous, [])
        self.assertIn('chat_source_offsets_missing', errors)
        self.db.execute("INSERT INTO chat_message_offsets VALUES ('l','chat-source','assistant-0',20,30)")
        self.db.execute("INSERT INTO log_sources(source_id,agent_kind,path,session_id) VALUES ('other-native','codex','/synthetic/other.jsonl','sess')")
        self.db.execute("INSERT INTO chat_sources VALUES ('l','other-chat','/synthetic/other.jsonl','other-fp',0)")
        self.db.execute("UPDATE messages SET source_id='other-chat',source_uid='interleaved' WHERE log_id='l' AND seq=1")
        self.db.execute("UPDATE chat_message_offsets SET byte_start=20,byte_end=30 WHERE source_uid='user-1'")
        self.db.execute("INSERT INTO chat_message_offsets VALUES ('l','other-chat','interleaved',20,25)")
        interleaved, errors = extract_triage_candidates(self.db, 'l', projects)
        self.assertEqual(errors, [])
        self.assertTrue(interleaved)
        self.assertTrue(all(candidate['source_id'] == 'chat-source' for candidate in interleaved))
        ranges,errors=triage_intervals(self.db,'l',projects)
        self.assertIn('triage_segments_interleave_chat_sources', errors)
        self.assertNotIn('triage_intervals_overlap',errors)
        self.db.execute("INSERT OR REPLACE INTO chat_message_offsets VALUES ('l','chat-source','assistant-1',60,70)")
        self.db.execute("DELETE FROM events WHERE kind='turn_start'")
        self.assertEqual(triage_intervals(self.db,'l',projects), ([],['codex_turn_boundaries_missing']))

    def test_claude_candidate_tracks_generation_and_rejects_ambiguous_arrival(self):
        import json
        from types import SimpleNamespace
        from cos_memory.chat.segment import extract_triage_candidates
        from cos_memory.store.migrate import ensure_schema
        ensure_schema(self.db)
        self.db.execute("INSERT INTO projects VALUES ('p','[]','project','now')")
        self.db.execute("UPDATE logs SET agent='claude_code',project='p' WHERE log_id='l'")
        self.db.execute("INSERT INTO sessions(session_id,agent_kind,native_session_id,project_id,first_seen_at,last_seen_at) VALUES ('claude-sess','claude_code','l','p','now','now')")
        self.db.execute("INSERT INTO log_sources(source_id,agent_kind,path,session_id) VALUES ('claude-native','claude_code','/synthetic/claude.jsonl','claude-sess')")
        self.db.execute("INSERT INTO chat_sources VALUES ('l','claude-chat','/synthetic/claude.jsonl','fp',0)")
        for seq, uid, kind, text in ((0,'c-user','user','Please remember this synthetic Claude decision.'), (1,'c-assistant','talk','I will remember this synthetic Claude decision.')):
            self.db.execute("UPDATE messages SET source_id='claude-chat',source_uid=?,kind=?,occurred_at='2026-01-01T00:00:00Z' WHERE log_id='l' AND seq=?", (uid,kind,seq))
            self.db.execute("UPDATE chat_nodes SET text=? WHERE log_id='l' AND level=0 AND node_index=?", (text,seq))
        for uid,start,end in (('c-user',10,20),('c-assistant',20,30)):
            self.db.execute("INSERT INTO chat_message_offsets VALUES ('l','claude-chat',?,?,?)", (uid,start,end))
        for event_id,kind,start,end,payload in (('cu','user_message',10,20,{'text':'Please remember this synthetic Claude decision.','cwd':'/tmp/project'}),('ca','assistant_message',20,30,{'text':'I will remember this synthetic Claude decision.','cwd':'/tmp/project'})):
            self.db.execute("INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (event_id,'claude-sess','claude-native',7,start,end,kind,'2026-01-01T00:00:00Z',json.dumps(payload),0,'1','test'))
        projects=[SimpleNamespace(id='p',paths=('/tmp/project',))]
        from cos_memory.chat.segment import ensure_schema as ensure_segment_schema
        ensure_segment_schema(self.db)
        self.db.execute("INSERT INTO chat_source_generation_proofs VALUES ('claude-chat','claude-native',7,30,'fp')")
        self.db.execute("INSERT INTO chat_message_generations SELECT log_id,source_id,source_uid,7 FROM messages WHERE source_id='claude-chat'")
        candidates, errors = extract_triage_candidates(self.db,'l',projects)
        self.assertEqual(errors, [])
        self.assertEqual(len(candidates),1)
        self.assertEqual(candidates[0]['generation'],7)
        self.assertEqual(candidates[0]['message_ids'],['c-user','c-assistant'])
        self.db.execute("INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", ('late-claude','claude-sess','claude-native',8,10,30,'assistant_message','2026-01-01T00:00:00Z','{}',0,'1','test'))
        candidates, errors = extract_triage_candidates(self.db,'l',projects)
        self.assertEqual(len(candidates),1)
        self.assertEqual(candidates[0]['generation'],7)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM chat_triage_candidates WHERE log_id='l'").fetchone()[0],1)

    def test_candidate_identity_is_stable_and_exact_across_reruns(self):
        from cos_memory.chat.segment import extract_triage_candidates
        for seq, kind, stamp, text in ((0,'user','2026-01-01T00:00:00Z','Please remember this specific synthetic decision.'), (1,'talk','2026-01-01T00:00:01Z','I will remember this specific synthetic decision.')):
            self.db.execute("UPDATE messages SET kind=?,occurred_at=? WHERE log_id='l' AND seq=?", (kind,stamp,seq))
            self.db.execute("UPDATE chat_nodes SET text=? WHERE log_id='l' AND level=0 AND node_index=?", (text,seq))
        first, errors = extract_triage_candidates(self.db, 'l', [])
        second, errors2 = extract_triage_candidates(self.db, 'l', [])
        self.assertEqual(errors, [])
        self.assertEqual(errors2, [])
        self.assertEqual(len(first), 1)
        self.assertEqual(first[0]['message_ids'], ['0','1'])
        self.assertEqual(first[0]['candidate_id'], second[0]['candidate_id'])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM chat_triage_candidates").fetchone()[0], 1)
        self.db.execute("UPDATE messages SET source_id='other-source' WHERE log_id='l' AND seq=1")
        mixed, errors = extract_triage_candidates(self.db, 'l', [])
        self.assertEqual(mixed, [])
        self.assertIn('candidate_source_or_message_set_incomplete', errors)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM chat_triage_candidates").fetchone()[0], 0)

    def test_origins_store_inclusive_bounds_and_do_not_touch_other_tables(self):
        record_origin(self.db, 'k', 1, 'l', 0, 3)
        self.assertEqual(read_origins(self.db, 'k', 1), [('l', 0, 3)])
        record_origin(self.db, 'k', 1, 'l', 0, 3)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM chat_knowledge_origins").fetchone()[0], 1)

    def test_schema_13_to_14_adds_tables_and_preserves_existing_rows(self):
        from cos_memory.store.migrate import ensure_schema
        db = sqlite3.connect(':memory:')
        db.row_factory = sqlite3.Row
        ensure_schema(db, target=13)
        db.execute("INSERT INTO ct_conversations VALUES ('legacy','unchanged')")
        db.execute("INSERT INTO log_sources(source_id,agent_kind,path) VALUES ('legacy-source','codex','/synthetic/legacy.log')")
        db.commit()
        ensure_schema(db, target=14)
        from cos_memory.chat.segment import ensure_schema as ensure_segment_schema
        ensure_segment_schema(db)
        db.execute("INSERT INTO chat_learn_jobs(log_id,start_seq,end_seq,state,created_at) VALUES ('legacy-log',0,1,'queued','now')")
        db.execute("INSERT INTO chat_knowledge_origins VALUES ('legacy-k',1,'legacy-log',0,1)")
        ensure_segment_schema(db)
        self.assertEqual(db.execute("SELECT state FROM chat_learn_jobs WHERE log_id='legacy-log'").fetchone()[0], 'queued')
        self.assertEqual(tuple(db.execute("SELECT start_seq,end_seq FROM chat_knowledge_origins WHERE knowledge_id='legacy-k'").fetchone()), (0,1))
        self.assertEqual(db.execute("SELECT created_at FROM ct_conversations WHERE conv_id='legacy'").fetchone()[0], 'unchanged')
        names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertTrue({'fold_queue','chat_knowledge_origins','chat_learn_jobs','chat_learn_proposals','chat_sources'} <= names)
        self.assertEqual(db.execute("SELECT path FROM log_sources WHERE source_id='legacy-source'").fetchone()[0], '/synthetic/legacy.log')
        db.close()
