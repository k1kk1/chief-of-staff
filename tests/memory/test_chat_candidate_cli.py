import json
import re
import sqlite3
import unittest
from unittest import mock

import helpers
from cos_memory.review.provider import FakeProvider


class CandidateProvider(FakeProvider):
    def complete(self, prompt):
        self.prompts.append(prompt)
        candidate_id = re.search(r"candidate_id: (chat-candidate:[^\n]+)", prompt).group(1)
        return json.dumps({"action":"propose_memory", "proposals":[{
            "type":"memory", "target_id":None, "scope":"proj-a",
            "summary":"synthetic source fact", "candidate_text":f"Synthetic exact-source fact {candidate_id[-8:]}.",
            "evidence_refs":[candidate_id], "uncertainties":[]}], "needs_evidence":[]})


class CandidateLearnCliTests(helpers.CompanionCase):
    def setUp(self):
        super().setUp()
        self.force_legacy_learn = False
        self.init(codex=False, claude=False, extra='\n[review]\nprovider = "pi"\n')
        from cos_memory.chat.store import put_body
        from cos_memory.store.db import connect
        from cos_memory.store.migrate import ensure_schema
        db = connect(self.home / 'companion.sqlite3')
        ensure_schema(db)
        from cos_memory.chat.store import ensure_schema as ensure_chat_schema
        ensure_chat_schema(db)
        db.execute("INSERT INTO projects VALUES ('proj-a','[]','project','now')")
        db.execute("INSERT INTO logs(log_id,agent,project,title,created_at,updated_at,total) VALUES ('session:pi:interleaved','pi','proj-a','synthetic','now','now',4)")
        messages = [('user','Please keep this first synthetic setting.'),('talk','I will keep the first setting.'),
                    ('user','Please remember this second synthetic choice.'),('talk','The second choice is noted.')]
        for seq,(kind,text) in enumerate(messages):
            source = 'source-a' if seq < 2 else 'source-b'
            body_id = put_body(db, text)
            db.execute("INSERT INTO messages VALUES ('session:pi:interleaved',?,?,? ,?,?,?, ?,?)",
                       (seq,kind,'2026-01-01T00:00:00Z',source,str(seq),f'msg-{seq}',body_id,len(text.encode())))
            db.execute("INSERT INTO chat_nodes VALUES ('session:pi:interleaved',0,?,?, 'original','now')", (seq,text))
        db.commit()
        db.close()
        self.provider = CandidateProvider('')

    def prepare_native_source_log(self, agent):
        from cos_memory.store.db import connect
        from cos_memory.chat.segment import ensure_schema
        db = connect(self.home / 'companion.sqlite3')
        ensure_schema(db)
        native_log_id = 'session:pi:interleaved'
        db.execute("UPDATE logs SET agent=? WHERE log_id=?", (agent,native_log_id))
        db.execute("INSERT INTO sessions(session_id,agent_kind,native_session_id,project_id,first_seen_at,last_seen_at) VALUES (?,?,?,?,?,?)",
                   (f'{agent}-session',agent,native_log_id,'proj-a','now','now'))
        paths = {'source-a':f'/synthetic/{agent}-a.jsonl', 'source-b':f'/synthetic/{agent}-b.jsonl'}
        for source, path in paths.items():
            native = f'native-{source}'
            db.execute("INSERT INTO log_sources(source_id,agent_kind,path,session_id) VALUES (?,?,?,?)", (native,agent,path,f'{agent}-session'))
            db.execute("INSERT INTO chat_sources VALUES (?,?,?,?,0)", (native_log_id,source,path,f'fp-{source}'))
            db.execute("INSERT INTO chat_source_generation_proofs VALUES (?,?,?,?,?)", (source,native,1 if source == 'source-a' else 2,40,f'fp-{source}'))
        for seq in range(4):
            chat_source = 'source-a' if seq % 2 == 0 else 'source-b'
            uid = f'msg-{seq}'
            db.execute("UPDATE messages SET source_id=?,source_uid=? WHERE log_id=? AND seq=?", (chat_source,uid,native_log_id,seq))
            start = 10 + (seq % 2) * 10
            db.execute("INSERT INTO chat_message_offsets VALUES (?,?,?,?,?)", (native_log_id,chat_source,uid,start,start+10))
            db.execute("INSERT INTO chat_message_generations VALUES (?,?,?,?)", (native_log_id,chat_source,uid,1 if chat_source == 'source-a' else 2))
        from helpers import PROJECT_A
        for source in ('source-a','source-b'):
            native = f'native-{source}'
            events = [('start','turn_start',0,10,{'turn_id':source,'reason':'user_message','duration_ms':None}),
                      ('user','user_message',10,20,{'text':'Please remember this synthetic source decision.','cwd':PROJECT_A}),
                      ('assistant','assistant_message',20,30,{'text':'I will keep this synthetic source decision.','cwd':PROJECT_A}),
                      ('end','turn_end',30,40,{'turn_id':source,'reason':'completed','duration_ms':1000})]
            for suffix,kind,start,end,payload in events:
                db.execute("INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                           (f'{source}-{suffix}',f'{agent}-session',native,1 if source == 'source-a' else 2,start,end,kind,'2026-01-01T00:00:00Z',json.dumps(payload),0,'1','synthetic'))
        db.commit()
        db.close()

    def run_learn(self, limit=5):
        from cos_memory.chat import ingest
        reports = list(ingest.sync.return_value) if isinstance(ingest.sync, mock.Mock) else []
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            agent = db.execute("SELECT agent FROM logs WHERE log_id='session:pi:interleaved'").fetchone()[0]
        for suffix in ('a', 'b'):
            key = f'{agent}:/synthetic/{agent}-{suffix}.jsonl'
            if not any(item.get('source_key') == key for item in reports):
                reports.append({'source_key':key,'pending':0})
        with mock.patch('cos_memory.chat.ingest.discover_sources', return_value=[]), mock.patch(
                'cos_memory.chat.ingest.sync', return_value=reports), mock.patch(
                'cos_memory.review.provider.make_provider', return_value=self.provider):
            return self.cli('learn', '--limit', str(limit))

    def test_codex_and_claude_session_decisions_use_exact_candidate_routes_once(self):
        self.prepare_native_source_log('codex')
        code, out, err = self.run_learn()
        self.assertEqual(code, 0, err)
        self.assertIn('published=2', out)
        self.assertEqual(len(self.provider.prompts), 2)
        self.assertTrue(all('candidate_id: chat-candidate:' in prompt for prompt in self.provider.prompts))
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            origins = [json.loads(row[0]) for row in db.execute('SELECT message_ids_json FROM chat_origin_history ORDER BY start_seq')]
            self.assertEqual(origins, [['msg-0','msg-2'],['msg-1','msg-3']])
            jobs = db.execute('SELECT log_id,start_seq,end_seq,state FROM chat_learn_jobs').fetchall()
            self.assertEqual(len(jobs), 2)
            self.assertTrue(all(row[0].startswith('candidate-job:') and row[1:3] == (0,0) for row in jobs))
        code, out, err = self.run_learn()
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.provider.prompts), 2)
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM chat_origin_history').fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM memory_entries WHERE status='published'").fetchone()[0], 2)

    def test_retry_uses_snapshot_after_triage_prunes_candidates(self):
        self.prepare_native_source_log('codex')
        self.provider = FakeProvider('{"action":"learn_none","proposals":[],"needs_evidence":[]}')
        self.assertEqual(self.run_learn()[0], 0)
        self.assertEqual(self.cli('learn','--requeue','no_learn','--since','2000-01-01T00:00:00Z')[0], 0)
        def pruned(conn, log_id, *args, **kwargs):
            conn.execute('DELETE FROM chat_triage_candidates WHERE log_id=?', (log_id,))
            return [], []
        self.provider = CandidateProvider('')
        with mock.patch('cos_memory.chat.segment.extract_triage_candidates', side_effect=pruned), mock.patch(
                'cos_memory.chat.segment.triage_intervals', return_value=([], [])):
            code, out, err = self.run_learn()
        self.assertEqual(code, 0, err)
        self.assertIn('published=2', out)
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM chat_triage_candidates').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM chat_origin_history').fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_retry_requests WHERE state='completed'").fetchone()[0], 2)

    def test_interleaved_source_repartition_learns_only_new_complete_turn(self):
        import hashlib
        from cos_memory.chat.store import put_body
        self.prepare_native_source_log('codex')
        self.provider = FakeProvider('{"action":"learn_none","proposals":[],"needs_evidence":[]}')
        self.assertEqual(self.run_learn()[0], 0)
        self.assertEqual(self.cli('learn','--requeue','no_learn','--since','2000-01-01T00:00:00Z')[0], 0)
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            for seq, source, kind in [(4,'source-a','user'), (5,'source-b','user'), (6,'source-a','talk'), (7,'source-b','talk')]:
                body = f'new synthetic {source} {kind}'
                body_id = put_body(db, body)
                db.execute("INSERT INTO messages VALUES ('session:pi:interleaved',?,?,NULL,?,?,?,?,?)", (seq,kind,source,str(seq),f'msg-{seq}',body_id,len(body)))
                db.execute("INSERT INTO chat_message_generations VALUES ('session:pi:interleaved',?,?,?)", (source,f'msg-{seq}',1 if source == 'source-a' else 2))
            db.execute("UPDATE logs SET total=8 WHERE log_id='session:pi:interleaved'")
        def merged(conn, log_id, *args, **kwargs):
            ids = ['msg-0','msg-2','msg-4','msg-6']
            encoded = json.dumps(ids, separators=(',', ':'))
            digest = hashlib.sha256(encoded.encode()).hexdigest()
            cid = 'chat-candidate:' + hashlib.sha256(f'{log_id}|source-a|1|{digest}'.encode()).hexdigest()[:24]
            conn.execute('DELETE FROM chat_triage_candidates WHERE log_id=?', (log_id,))
            conn.execute('INSERT INTO chat_triage_candidates VALUES (?,?,?,?,?,?,?,?,?)', (cid,log_id,'codex','source-a',1,0,6,encoded,digest))
            return [dict(candidate_id=cid,log_id=log_id,agent='codex',source_id='source-a',generation=1,start_seq=0,end_seq=6,message_ids=ids,message_ids_hash=digest)], []
        class DerivedNoLearnProvider(CandidateProvider):
            def complete(self, prompt):
                if 'msg-4' in prompt:
                    self.prompts.append(prompt)
                    return '{"action":"learn_none","proposals":[],"needs_evidence":[]}'
                return super().complete(prompt)
        self.provider = DerivedNoLearnProvider('')
        with mock.patch('cos_memory.chat.segment.extract_triage_candidates', side_effect=merged), mock.patch(
                'cos_memory.chat.segment.triage_intervals', return_value=([], [])):
            code, out, err = self.run_learn()
            self.assertEqual(code, 0, err)
            self.assertEqual(len(self.provider.prompts), 3)
            prompt = next(p for p in self.provider.prompts if 'msg-4' in p)
            self.assertIn('msg-6', prompt)
            self.assertNotIn('msg-0', prompt)
            self.assertNotIn('msg-5', prompt)
            self.run_learn()
            self.assertEqual(len(self.provider.prompts), 3)
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_retry_attempts WHERE outcome='completed'").fetchone()[0], 2)
            history = db.execute("""SELECT e.snapshot_json,j.job_id FROM chat_candidate_execution_evidence e
                JOIN chat_learn_jobs j ON j.job_id=e.job_id WHERE j.result='learn_none'
                AND e.snapshot_json LIKE '%msg-4%'""").fetchone()
            snap, job_id = json.loads(history[0]), history[1]
            self.assertEqual([m[2] for m in snap['messages']], ['msg-4','msg-6'])
            self.assertEqual(snap['candidate']['source_id'], 'source-a')
            self.assertEqual(snap['candidate']['generation'], 1)
            self.assertTrue(all(len(m[4]) == 64 for m in snap['messages']))
            original_job = db.execute('SELECT * FROM chat_learn_jobs WHERE job_id=?', (job_id,)).fetchone()
            db.execute('DELETE FROM chat_triage_candidates')
        code, out, err = self.cli('learn','--preview','--requeue','no_learn','--since','2000-01-01T00:00:00Z')
        self.assertEqual(code, 0, err)
        self.assertIn('matched=1', out)
        code, out, err = self.cli('learn','--requeue','no_learn','--since','2000-01-01T00:00:00Z')
        self.assertEqual(code, 0, err)
        self.assertIn('queued=1', out)
        code, out, err = self.cli('learn','--requeue','no_learn','--since','2000-01-01T00:00:00Z')
        self.assertEqual(code, 0, err)
        self.assertIn('queued=0', out)
        self.provider = CandidateProvider('')
        with mock.patch('cos_memory.chat.segment.extract_triage_candidates', return_value=([], [])), mock.patch(
                'cos_memory.chat.segment.triage_intervals', return_value=([], [])):
            with mock.patch('cos_memory.learn.tokens_used_today', return_value=10**12):
                code, out, err = self.run_learn()
                self.assertEqual(code, 4, err)
                self.assertIn('budget', out)
                self.assertEqual(self.provider.prompts, [])
                with sqlite3.connect(self.home / 'companion.sqlite3') as db:
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_retry_requests WHERE state='pending'").fetchone()[0], 1)
            code, out, err = self.run_learn()
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.provider.prompts), 1)
        self.assertIn('msg-4', self.provider.prompts[0])
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            self.assertEqual(db.execute('SELECT * FROM chat_learn_jobs WHERE job_id=?', (job_id,)).fetchone(), original_job)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_retry_attempts WHERE outcome='completed'").fetchone()[0], 3)
            origins = [json.loads(row[0]) for row in db.execute('SELECT message_ids_json FROM chat_origin_history')]
            self.assertIn(['msg-4','msg-6'], origins)

    def test_missing_message_and_missing_legacy_snapshot_leave_no_pending_request(self):
        self.prepare_native_source_log('codex')
        self.provider = FakeProvider('{"action":"learn_none","proposals":[],"needs_evidence":[]}')
        self.assertEqual(self.run_learn()[0], 0)
        self.assertEqual(self.cli('learn','--requeue','no_learn','--since','2000-01-01T00:00:00Z')[0], 0)
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            db.execute("DELETE FROM messages WHERE log_id='session:pi:interleaved' AND source_uid='msg-0'")
            db.execute('DROP TRIGGER chat_retry_evidence_no_delete')
            db.execute('DELETE FROM chat_retry_evidence WHERE request_id=(SELECT MAX(request_id) FROM chat_retry_requests)')
        self.provider = CandidateProvider('')
        code, out, err = self.run_learn()
        self.assertEqual(code, 0, err)
        self.assertIn('missing_retry_evidence', out)
        self.assertIn('retry_source_changed', out)
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_retry_attempts WHERE outcome='stale'").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_retry_requests WHERE state='pending'").fetchone()[0], 0)

    def test_missing_registered_source_is_stale_without_guessing(self):
        self.prepare_native_source_log('codex')
        self.provider = FakeProvider('{"action":"learn_none","proposals":[],"needs_evidence":[]}')
        self.assertEqual(self.run_learn()[0], 0)
        self.assertEqual(self.cli('learn','--requeue','no_learn','--since','2000-01-01T00:00:00Z')[0], 0)
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            db.execute("DELETE FROM chat_sources WHERE source_id='source-a'")
        self.provider = CandidateProvider('')
        code, out, err = self.run_learn()
        self.assertEqual(code, 0, err)
        self.assertIn('retry_source_missing', out)
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_retry_attempts WHERE outcome='stale' AND result='retry_source_missing'").fetchone()[0], 1)

    def test_missing_generation_proof_is_stale(self):
        self.prepare_native_source_log('codex')
        self.provider = FakeProvider('{"action":"learn_none","proposals":[],"needs_evidence":[]}')
        self.assertEqual(self.run_learn()[0], 0)
        self.assertEqual(self.cli('learn','--requeue','no_learn','--since','2000-01-01T00:00:00Z')[0], 0)
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            db.execute("DELETE FROM chat_source_generation_proofs WHERE source_id='source-a'")
        self.provider = CandidateProvider('')
        code, out, err = self.run_learn()
        self.assertEqual(code, 0, err)
        self.assertIn('retry_source_generation_changed', out)
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_retry_attempts WHERE outcome='stale' AND result='retry_source_generation_changed'").fetchone()[0], 1)

    def test_changed_body_is_stale_even_when_identity_is_unchanged(self):
        self.prepare_native_source_log('codex')
        self.provider = FakeProvider('{"action":"learn_none","proposals":[],"needs_evidence":[]}')
        self.assertEqual(self.run_learn()[0], 0)
        self.assertEqual(self.cli('learn','--requeue','no_learn','--since','2000-01-01T00:00:00Z')[0], 0)
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            db.execute("UPDATE message_bodies SET body='changed' WHERE body_id=(SELECT body_id FROM messages WHERE source_uid='msg-0')")
        self.provider = CandidateProvider('')
        code, out, err = self.run_learn()
        self.assertEqual(code, 0, err)
        self.assertIn('retry_source_changed', out)
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_retry_attempts WHERE outcome='stale' AND result='retry_source_changed'").fetchone()[0], 1)

    def test_changed_source_generation_is_stale(self):
        self.prepare_native_source_log('codex')
        self.provider = FakeProvider('{"action":"learn_none","proposals":[],"needs_evidence":[]}')
        self.assertEqual(self.run_learn()[0], 0)
        self.assertEqual(self.cli('learn','--requeue','no_learn','--since','2000-01-01T00:00:00Z')[0], 0)
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            db.execute("UPDATE chat_source_generation_proofs SET generation=99 WHERE source_id='source-a'")
        self.provider = CandidateProvider('')
        code, out, err = self.run_learn()
        self.assertEqual(code, 0, err)
        self.assertIn('retry_source_generation_changed', out)
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_retry_attempts WHERE outcome='stale' AND result='retry_source_generation_changed'").fetchone()[0], 1)

    def test_project_move_marks_request_stale_with_reason_without_provider(self):
        self.prepare_native_source_log('codex')
        self.provider = FakeProvider('{"action":"learn_none","proposals":[],"needs_evidence":[]}')
        self.assertEqual(self.run_learn()[0], 0)
        self.assertEqual(self.cli('learn','--requeue','no_learn','--since','2000-01-01T00:00:00Z')[0], 0)
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            db.execute("UPDATE logs SET project='other' WHERE log_id='session:pi:interleaved'")
        self.provider = CandidateProvider('')
        code, out, err = self.run_learn()
        self.assertEqual(code, 0, err)
        self.assertIn('retry_project_or_log_changed', out)
        self.assertEqual(self.provider.prompts, [])
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_retry_attempts WHERE outcome='stale' AND result='retry_project_or_log_changed'").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_retry_requests WHERE state='pending'").fetchone()[0], 0)

    def test_retry_has_priority_over_new_candidate_and_shares_limit(self):
        self.prepare_native_source_log('codex')
        self.provider = FakeProvider('{"action":"learn_none","proposals":[],"needs_evidence":[]}')
        self.assertEqual(self.run_learn(limit=1)[0], 0)
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            candidate_id = db.execute("SELECT substr(job_ref,11) FROM audit_metrics WHERE job_ref LIKE 'candidate:%'").fetchone()[0]
        self.assertEqual(self.cli('learn','--requeue','no_learn','--since','2000-01-01T00:00:00Z')[0], 0)
        self.provider = CandidateProvider('')
        code, out, err = self.run_learn(limit=1)
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.provider.prompts), 1)
        self.assertIn('candidate_id: ' + candidate_id, self.provider.prompts[0])
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM chat_learn_jobs').fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_retry_requests WHERE state='completed'").fetchone()[0], 1)
        self.assertEqual(self.run_learn(limit=1)[0], 0)
        self.assertEqual(len(self.provider.prompts), 2)

    def test_requeued_candidates_run_on_normal_learn_once_and_preserve_jobs(self):
        self.prepare_native_source_log('codex')
        self.provider = FakeProvider('{"action":"learn_none","proposals":[],"needs_evidence":[]}')
        code, out, err = self.run_learn()
        self.assertEqual(code, 0, err)
        self.assertIn('no_learn=2', out)
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            before = db.execute('SELECT * FROM chat_learn_jobs ORDER BY job_id').fetchall()
        code, out, err = self.cli('learn','--requeue','no_learn','--since','2000-01-01T00:00:00Z')
        self.assertEqual(code, 0, err)
        self.assertIn('queued=2', out)
        code, out, err = self.cli('learn','--requeue','no_learn','--since','2000-01-01T00:00:00Z')
        self.assertEqual(code, 0, err)
        self.assertIn('queued=0', out)
        self.provider = CandidateProvider('')
        code, out, err = self.run_learn()
        self.assertEqual(code, 0, err)
        self.assertIn('published=2', out)
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            self.assertEqual(before, db.execute('SELECT * FROM chat_learn_jobs ORDER BY job_id').fetchall())
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_retry_requests WHERE state='completed'").fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM chat_retry_attempts').fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM chat_origin_history').fetchone()[0], 2)
        code, out, err = self.run_learn()
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.provider.prompts), 2)

    def test_claude_session_decisions_use_exact_candidate_routes_once(self):
        self.prepare_native_source_log('claude_code')
        code, out, err = self.run_learn()
        self.assertEqual(code, 0, err)
        self.assertIn('published=2', out)
        self.assertEqual(len(self.provider.prompts), 2)
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            origins = [json.loads(row[0]) for row in db.execute('SELECT message_ids_json FROM chat_origin_history ORDER BY start_seq')]
            self.assertEqual(origins, [['msg-0','msg-2'],['msg-1','msg-3']])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM chat_learn_jobs').fetchone()[0], 2)
        code, out, err = self.run_learn()
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.provider.prompts), 2)
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM chat_origin_history').fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM memory_entries WHERE status='published'").fetchone()[0], 2)

    def test_duplicate_uid_across_sources_remains_source_scoped(self):
        from cos_memory.store.db import connect
        self.prepare_native_source_log('claude_code')
        with connect(self.home / 'companion.sqlite3') as db:
            db.execute("UPDATE messages SET source_uid='msg-0' WHERE log_id='session:pi:interleaved' AND source_id='source-b' AND seq=1")
            db.execute("UPDATE chat_message_offsets SET source_uid='msg-0' WHERE log_id='session:pi:interleaved' AND source_id='source-b' AND source_uid='msg-1'")
            db.execute("UPDATE chat_message_generations SET source_uid='msg-0' WHERE log_id='session:pi:interleaved' AND source_id='source-b' AND source_uid='msg-1'")
        code, out, err = self.run_learn()
        self.assertEqual(code, 0, err)
        self.assertIn('published=2', out)
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            origins = {tuple(json.loads(row[0])) for row in db.execute('SELECT message_ids_json FROM chat_origin_history')}
            self.assertEqual(origins, {('msg-0','msg-2'),('msg-0','msg-3')})

    def test_complete_nonmonotonic_offsets_keep_late_tool_user_talk_candidate(self):
        from cos_memory.chat.store import put_body
        from cos_memory.store.db import connect
        from helpers import PROJECT_A
        self.prepare_native_source_log('codex')
        with connect(self.home / 'companion.sqlite3') as db:
            # Same timestamp, but late arrival/resequence puts the assistant before its
            # byte-earlier tool messages in chat seq order (source pattern A,B,A,B,A).
            tool_body = put_body(db, 'Synthetic tool output.')
            assistant_text = 'Synthetic source A assistant response.'
            assistant_body = put_body(db, assistant_text)
            db.execute("UPDATE messages SET kind='talk',body_id=?,byte_len=? WHERE log_id='session:pi:interleaved' AND seq=2", (assistant_body,len(assistant_text.encode())))
            db.execute("UPDATE chat_nodes SET text='Synthetic source A assistant response.' WHERE log_id='session:pi:interleaved' AND level=0 AND node_index=2")
            db.execute("UPDATE chat_message_offsets SET byte_start=25,byte_end=30 WHERE log_id='session:pi:interleaved' AND source_id='source-a' AND source_uid='msg-2'")
            db.execute("INSERT INTO messages VALUES ('session:pi:interleaved',4,'tool','2026-01-01T00:00:00Z','source-a','late-tool','msg-tool',?,22)", (tool_body,))
            db.execute("INSERT INTO chat_nodes VALUES ('session:pi:interleaved',0,4,'Synthetic tool output.','original','now')")
            db.execute("INSERT INTO chat_message_offsets VALUES ('session:pi:interleaved','source-a','msg-tool',20,25)")
            db.execute("INSERT INTO chat_message_generations VALUES ('session:pi:interleaved','source-a','msg-tool',1)")
            db.execute("UPDATE logs SET total=5 WHERE log_id='session:pi:interleaved'")
            db.execute("UPDATE events SET byte_start=25,byte_end=30 WHERE event_id='source-a-assistant'")
            for event_id,kind,start,end,payload in (
                ('source-a-tool-call','tool_call',20,22,{'call_id':'tool-1','name':'synthetic','args_summary':'fixture'}),
                ('source-a-tool-result','tool_result',22,25,{'call_id':'tool-1','outcome':'success'})):
                db.execute("INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                           (event_id,'codex-session','native-source-a',1,start,end,kind,'2026-01-01T00:00:00Z',json.dumps(payload),0,'1','synthetic'))
        code, out, err = self.run_learn()
        self.assertEqual(code, 0, err)
        self.assertIn('published=2', out)
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            origins = {tuple(json.loads(row[0])) for row in db.execute('SELECT message_ids_json FROM chat_origin_history')}
            self.assertEqual(origins, {('msg-0','msg-2','msg-tool'),('msg-1','msg-3')})

    def test_nonmonotonic_complete_offsets_select_exact_messages_and_preserve_history(self):
        from cos_memory.store.db import connect
        self.prepare_native_source_log('codex')
        with connect(self.home / 'companion.sqlite3') as db:
            # Seq order is not byte order, but every identity/offset is present and
            # both source-A messages overlap its exact event byte interval.
            db.execute("UPDATE chat_message_offsets SET byte_start=20,byte_end=30 WHERE log_id='session:pi:interleaved' AND source_id='source-a' AND source_uid='msg-0'")
            db.execute("UPDATE chat_message_offsets SET byte_start=10,byte_end=20 WHERE log_id='session:pi:interleaved' AND source_id='source-a' AND source_uid='msg-2'")
            db.execute("INSERT INTO chat_knowledge_origins VALUES ('historic',1,'historic-log',0,0)")
        code, out, err = self.run_learn()
        self.assertEqual(code, 0, err)
        self.assertIn('published=2', out)
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            origins = {tuple(json.loads(row[0])) for row in db.execute('SELECT message_ids_json FROM chat_origin_history')}
            self.assertEqual(origins, {('msg-0','msg-2'),('msg-1','msg-3')})
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_knowledge_origins WHERE knowledge_id='historic'").fetchone()[0], 1)

    def _assert_new_generation_learns_with_old_messages_preserved(self, agent):
        from cos_memory.store.db import connect
        from cos_memory.chat.store import put_body
        self.prepare_native_source_log(agent)
        with connect(self.home / 'companion.sqlite3') as db:
            db.execute("INSERT INTO chat_knowledge_origins VALUES ('historic',1,'old-log',0,1)")
            for seq, uid, kind in ((4,'gen:3:new-user','user'),(5,'gen:3:new-assistant','talk')):
                text = 'Synthetic new generation message.'
                db.execute("INSERT INTO messages VALUES ('session:pi:interleaved',?,?,?,'source-a',?,?,?,?)",
                           (seq,kind,'2026-01-01T00:00:00Z',str(seq),uid,put_body(db,text),len(text)))
                db.execute("INSERT INTO chat_nodes VALUES ('session:pi:interleaved',0,?,?, 'original','now')",(seq,text))
                db.execute("INSERT INTO chat_message_offsets VALUES ('session:pi:interleaved','source-a',?,?,?)",(uid,10 if seq==4 else 20,20 if seq==4 else 30))
                db.execute("INSERT INTO chat_message_generations VALUES ('session:pi:interleaved','source-a',?,3)",(uid,))
            db.execute("UPDATE chat_source_generation_proofs SET generation=3 WHERE source_id='source-a'")
            db.execute("INSERT INTO events SELECT event_id || '-new',session_id,source_id,3,byte_start,byte_end,kind,occurred_at,safe_payload,redaction_hits,schema_version,parser_version FROM events WHERE source_id='native-source-a'")
        code, out, err = self.run_learn()
        self.assertEqual(code, 0, err)
        self.assertIn('published=2', out)
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            origins={tuple(json.loads(row[0])) for row in db.execute('SELECT message_ids_json FROM chat_origin_history')}
            self.assertIn(('gen:3:new-user','gen:3:new-assistant'), origins)
            self.assertNotIn(('msg-0','msg-2'), origins)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM messages WHERE source_id='source-a'").fetchone()[0], 4)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_knowledge_origins WHERE knowledge_id='historic'").fetchone()[0], 1)

    def test_codex_new_generation_keeps_old_messages_and_learns(self):
        self._assert_new_generation_learns_with_old_messages_preserved('codex')

    def test_claude_new_generation_keeps_old_messages_and_learns(self):
        self._assert_new_generation_learns_with_old_messages_preserved('claude_code')

    def test_generation_reuse_cannot_fall_back_but_other_source_progresses(self):
        from cos_memory.store.db import connect
        self.prepare_native_source_log('codex')
        with connect(self.home / 'companion.sqlite3') as db:
            db.execute("INSERT INTO events SELECT 'old-generation',session_id,source_id,3,byte_start,byte_end,kind,occurred_at,safe_payload,redaction_hits,schema_version,parser_version FROM events WHERE event_id='source-a-user'")
        code, out, err = self.run_learn()
        self.assertEqual(code, 0, err)
        self.assertIn('published=2', out)
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            self.assertEqual({tuple(json.loads(row[0])) for row in db.execute('SELECT message_ids_json FROM chat_origin_history')}, {('msg-0','msg-2'),('msg-1','msg-3')})

    def test_undiscovered_source_is_held_while_other_source_progresses(self):
        self.prepare_native_source_log('codex')
        reports = [{'source_key':'codex:/synthetic/codex-b.jsonl','pending':0}]
        with mock.patch('cos_memory.chat.ingest.discover_sources', return_value=[]), mock.patch(
                'cos_memory.chat.ingest.sync', return_value=reports), mock.patch(
                'cos_memory.review.provider.make_provider', return_value=self.provider):
            code, out, err = self.cli('learn', '--limit', '5')
        self.assertEqual(code, 0, err)
        self.assertIn('stopped=waiting_chat_sync', out)
        self.assertIn('failed=0', out)
        self.assertIn('published=1', out)
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            self.assertEqual([json.loads(row[0]) for row in db.execute('SELECT message_ids_json FROM chat_origin_history')], [['msg-1','msg-3']])

    def test_single_claude_source_without_proof_holds_and_preserves_history(self):
        from cos_memory.store.db import connect
        self.prepare_native_source_log('claude_code')
        with connect(self.home / 'companion.sqlite3') as db:
            db.execute("DELETE FROM messages WHERE source_id='source-b'")
            db.execute("DELETE FROM chat_source_generation_proofs WHERE source_id='source-a'")
            db.execute("INSERT INTO chat_knowledge_origins VALUES ('historic',1,'session:pi:interleaved',0,2)")
        code, out, err = self.run_learn()
        self.assertEqual(code, 0, err)
        self.assertIn('candidate_generation_unverified', out)
        self.assertEqual(self.provider.prompts, [])
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_knowledge_origins WHERE knowledge_id='historic'").fetchone()[0], 1)

    def test_pending_source_keeps_interleaved_candidate_and_recovers(self):
        from cos_memory.store.db import connect
        self.prepare_native_source_log('codex')
        with connect(self.home / 'companion.sqlite3') as db:
            db.execute("UPDATE chat_message_offsets SET byte_start=byte_start+100,byte_end=byte_end+100 WHERE source_id='source-a'")
        key = 'codex:/synthetic/codex-a.jsonl'
        for pending in (1, None):
            with self.subTest(pending=pending), mock.patch('cos_memory.chat.ingest.sync', return_value=[{'source_key':key,'pending':pending}]):
                code, out, err = self.run_learn()
                self.assertEqual(code, 0, err)
                self.assertIn('failed=0', out)
                self.assertIn('stopped=waiting_chat_sync', out)
        self.assertEqual(len(self.provider.prompts), 1)
        with connect(self.home / 'companion.sqlite3') as db:
            db.execute("UPDATE chat_message_offsets SET byte_start=byte_start-100,byte_end=byte_end-100 WHERE source_id='source-a'")
        code, out, err = self.run_learn()
        self.assertEqual(code, 0, err)
        self.assertIn('published=1', out)
        self.assertEqual(len(self.provider.prompts), 2)

    def test_pending_source_does_not_learn_partial_candidate_or_report_missing_lineage(self):
        from cos_memory.store.db import connect
        self.prepare_native_source_log('codex')
        key = 'codex:/synthetic/codex-a.jsonl'
        with connect(self.home / 'companion.sqlite3') as db:
            db.execute("UPDATE chat_message_offsets SET byte_start=120,byte_end=130 WHERE source_id='source-a' AND source_uid='msg-2'")
        with mock.patch('cos_memory.chat.ingest.sync', return_value=[{'source_key':key,'pending':1}]):
            code, out, err = self.run_learn()
        self.assertEqual(code, 0, err)
        self.assertIn('failed=0', out)
        self.assertIn('published=1', out)
        with connect(self.home / 'companion.sqlite3') as db:
            db.execute("DELETE FROM chat_sources WHERE source_id='source-a'")
        with mock.patch('cos_memory.chat.ingest.sync', return_value=[{'source_key':key,'pending':None}]):
            code, out, err = self.run_learn()
        self.assertEqual(code, 0, err)
        self.assertIn('failed=0', out)
        self.assertIn('stopped=waiting_chat_sync', out)
        self.assertEqual(len(self.provider.prompts), 1)

    def test_unrelated_or_completed_sync_does_not_hide_missing_messages(self):
        from cos_memory.store.db import connect
        self.prepare_native_source_log('codex')
        with connect(self.home / 'companion.sqlite3') as db:
            db.execute("UPDATE chat_message_offsets SET byte_start=byte_start+100,byte_end=byte_end+100 WHERE source_id='source-a'")
        for reports in ([{'source_key':'codex:/synthetic/codex-a.jsonl','pending':0}],
                        [{'source_key':'codex:/synthetic/codex-b.jsonl','pending':1}]):
            with self.subTest(reports=reports), mock.patch('cos_memory.chat.ingest.sync', return_value=reports):
                code, out, err = self.run_learn()
                self.assertEqual(code, 0, err)
                self.assertIn('failed=1', out)
                self.assertIn('triage_segment_has_no_chat_messages', out)

    def test_missing_source_mapping_keeps_other_candidate_and_retries_after_sync(self):
        from cos_memory.store.db import connect
        self.prepare_native_source_log('codex')
        with connect(self.home / 'companion.sqlite3') as db:
            db.execute("DELETE FROM chat_sources WHERE log_id='session:pi:interleaved' AND source_id='source-a'")
        code, out, err = self.run_learn()
        self.assertEqual(code, 0, err)
        self.assertIn('published=1', out)
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            self.assertEqual([json.loads(row[0]) for row in db.execute('SELECT message_ids_json FROM chat_origin_history')], [['msg-1','msg-3']])
            db.execute("INSERT INTO chat_sources VALUES ('session:pi:interleaved','source-a','/synthetic/codex-a.jsonl','fp-source-a',0)")
        code, out, err = self.run_learn()
        self.assertEqual(code, 0, err)
        self.assertIn('published=1', out)
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            origins = {tuple(json.loads(row[0])) for row in db.execute('SELECT message_ids_json FROM chat_origin_history')}
            self.assertEqual(origins, {('msg-0','msg-2'),('msg-1','msg-3')})

    def test_missing_candidate_offset_keeps_other_candidate_and_retries(self):
        from cos_memory.store.db import connect
        self.prepare_native_source_log('claude_code')
        with connect(self.home / 'companion.sqlite3') as db:
            db.execute("DELETE FROM chat_message_offsets WHERE log_id='session:pi:interleaved' AND source_id='source-a' AND source_uid='msg-2'")
        code, out, err = self.run_learn()
        self.assertEqual(code, 0, err)
        self.assertIn('published=1', out)
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            self.assertEqual([json.loads(row[0]) for row in db.execute('SELECT message_ids_json FROM chat_origin_history')], [['msg-1','msg-3']])
            db.execute("INSERT INTO chat_message_offsets VALUES ('session:pi:interleaved','source-a','msg-2',20,30)")
        code, out, err = self.run_learn()
        self.assertEqual(code, 0, err)
        self.assertIn('published=1', out)
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            origins = {tuple(json.loads(row[0])) for row in db.execute('SELECT message_ids_json FROM chat_origin_history')}
            self.assertEqual(origins, {('msg-0','msg-2'),('msg-1','msg-3')})

    def test_ambiguous_chat_source_path_rejects_native_candidate_mapping(self):
        from cos_memory.chat.segment import extract_triage_candidates
        from cos_memory.store.db import connect
        self.prepare_native_source_log('codex')
        with connect(self.home / 'companion.sqlite3') as db:
            db.execute("INSERT INTO chat_sources VALUES ('session:pi:interleaved','ambiguous-source','/synthetic/codex-a.jsonl','other-fingerprint',0)")
            candidates, errors = extract_triage_candidates(db, 'session:pi:interleaved', ())
        self.assertEqual(candidates, [])
        self.assertEqual(errors, ['candidate_source_lineage_ambiguous'])

    def test_interleaved_source_candidate_stops_at_daily_budget(self):
        from cos_memory.store.db import connect
        from cos_memory.util import now_iso
        with connect(self.home / 'companion.sqlite3') as db:
            db.execute("INSERT INTO audit_metrics(job_kind,input_tokens,output_tokens,recorded_at) VALUES ('learn',200000,0,?)", (now_iso(),))
        code, out, err = self.run_learn()
        self.assertEqual(code, 4, err)
        self.assertIn('stopped=budget', out)
        self.assertEqual(self.provider.prompts, [])
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM chat_origin_history').fetchone()[0], 0)

    def test_interleaved_sources_use_candidate_view_and_publish_exact_origins_once(self):
        code, out, err = self.run_learn()
        self.assertEqual(code, 0, err)
        self.assertIn('published=2', out)
        self.assertEqual(len(self.provider.prompts), 2)
        self.assertTrue(all('candidate_id: chat-candidate:' in prompt for prompt in self.provider.prompts))
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            rows = db.execute("SELECT message_ids_json FROM chat_origin_history ORDER BY start_seq").fetchall()
            self.assertEqual([json.loads(row[0]) for row in rows], [['msg-0','msg-1'], ['msg-2','msg-3']])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM chat_candidate_views').fetchone()[0], 2)
        code, out, err = self.run_learn()
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.provider.prompts), 2)
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM chat_origin_history').fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM memory_entries WHERE status='published'").fetchone()[0], 2)
