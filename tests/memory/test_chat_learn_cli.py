import json
import re
import sqlite3
import unittest
from unittest import mock

import helpers
from cos_memory.chat.segment import interval_id
from cos_memory.chat.store import put_body
from cos_memory.chat.view import ensure_schema as ensure_view_schema
from cos_memory.review.provider import FakeProvider
from cos_memory.store.db import connect
from cos_memory.store.migrate import ensure_schema


class IntervalProvider(FakeProvider):
    def complete(self, prompt):
        self.prompts.append(prompt)
        match = re.search(r"interval: \[(\d+),(\d+)\]", prompt)
        start, end = map(int, match.groups())
        interval = interval_id('session:pi:v2', start, end)
        response = {'action':'propose_memory','proposals':[{'type':'memory','target_id':None,
            'scope':'proj-a','summary':'fact','candidate_text':f'Synthetic learned range {start}-{end}.',
            'evidence_refs':[interval],'uncertainties':[]}],'needs_evidence':[]}
        return json.dumps(response)


class FailFirstIntervalProvider(IntervalProvider):
    def __init__(self):
        super().__init__('')
        self.calls = 0

    def complete(self, prompt):
        self.calls += 1
        if self.calls == 1:
            self.prompts.append(prompt)
            return 'invalid synthetic response'
        return super().complete(prompt)


class ChatLearnCommandTest(helpers.CompanionCase):
    def setUp(self):
        super().setUp()
        self.force_legacy_learn = False
        self.init(codex=False, claude=False, extra='\n[review]\nprovider = "pi"\n')
        conn = connect(self.home / 'companion.sqlite3')
        ensure_schema(conn)
        from cos_memory.chat.store import ensure_schema as ensure_chat_schema
        ensure_chat_schema(conn)
        ensure_view_schema(conn)
        conn.execute("INSERT INTO projects VALUES ('proj-a','[]','project','now')")
        conn.execute("INSERT INTO logs(log_id,agent,project,title,created_at,updated_at,total) VALUES ('session:pi:v2','pi','proj-a','synthetic','now','now',4)")
        messages = [('user','Please keep this first synthetic setting.'),('talk','I will keep the first setting.'),
                    ('user','Please remember this second synthetic choice.'),('talk','The second choice is noted.')]
        for seq,(kind,text) in enumerate(messages):
            body_id = put_body(conn, text)
            conn.execute("INSERT INTO messages VALUES ('session:pi:v2',?,?,?,'source',?,?,?,?)", (seq,kind,'2026-01-01T00:00:00Z',str(seq),f'msg-{seq}',body_id,len(text.encode())))
            conn.execute("INSERT INTO chat_nodes VALUES ('session:pi:v2',0,?,?, 'original','now')", (seq,text))
        conn.commit()
        conn.close()
        self.provider = IntervalProvider('')

    def _run_command(self, *args):
        with mock.patch('cos_memory.chat.ingest.discover_sources', return_value=[]), mock.patch(
                'cos_memory.review.provider.make_provider', return_value=self.provider):
            return self.cli(*args)

    def test_cos_learn_defaults_to_chat_interval_without_digest_creation(self):
        code, out, err = self._run_command('learn', '--limit', '5')
        self.assertEqual(code, 0, err)
        self.assertIn('published=2', out)
        self.assertIn('interval: [0,1]', self.provider.prompts[0])
        self.assertIn('interval: [2,3]', self.provider.prompts[1])
        conn = sqlite3.connect(self.home / 'companion.sqlite3')
        try:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM digests').fetchone()[0], 0)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM memory_entries WHERE status="published"').fetchone()[0], 2)
            self.assertEqual({(row[0],row[1]) for row in conn.execute('SELECT start_seq,end_seq FROM chat_knowledge_origins')}, {(0,1),(2,3)})
            body_id = put_body(conn, 'Please remember this appended synthetic third choice.')
            conn.execute("INSERT INTO messages VALUES ('session:pi:v2',4,'user','2026-01-01T00:02:00Z','source','4','msg-4',?,51)", (body_id,))
            conn.execute("INSERT INTO messages VALUES ('session:pi:v2',5,'talk','2026-01-01T00:02:01Z','source','5','msg-5',?,28)", (put_body(conn,'The third choice is noted.'),))
            conn.execute("INSERT INTO chat_nodes VALUES ('session:pi:v2',0,4,'Please remember this appended synthetic third choice.','original','now')")
            conn.execute("INSERT INTO chat_nodes VALUES ('session:pi:v2',0,5,'The third choice is noted.','original','now')")
            conn.execute("UPDATE logs SET total=6 WHERE log_id='session:pi:v2'")
            conn.commit()
        finally:
            conn.close()
        second_code, second_out, second_err = self._run_command('learn', '--limit', '1')
        self.assertEqual(second_code, 0, second_err)
        self.assertIn('published=1', second_out)
        self.assertIn('interval: [4,5]', self.provider.prompts[-1])
        conn = sqlite3.connect(self.home / 'companion.sqlite3')
        try:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM digests').fetchone()[0], 0)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM memory_entries WHERE status="published"').fetchone()[0], 3)
            self.assertEqual({(row[0],row[1]) for row in conn.execute('SELECT start_seq,end_seq FROM chat_knowledge_origins')}, {(0,1),(2,3),(4,5)})
        finally:
            conn.close()

    def test_retry_interval_uses_snapshot_when_current_triage_has_no_range(self):
        self.provider = FakeProvider('{"action":"learn_none","proposals":[],"needs_evidence":[]}')
        self.assertEqual(self._run_command('learn', '--limit', '1')[0], 0)
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            db.execute("INSERT INTO chat_sources(log_id,source_id,source_path) VALUES ('session:pi:v2','source','/synthetic/deleted')")
        self.assertEqual(self._run_command('learn','--requeue','no_learn','--since','2000-01-01T00:00:00Z')[0], 0)
        self.provider = IntervalProvider('')
        with mock.patch('cos_memory.chat.segment.triage_intervals', return_value=([], [])):
            code, out, err = self._run_command('learn', '--limit', '1')
        self.assertEqual(code, 0, err)
        self.assertIn('published=1', out)
        self.assertIn('interval: [0,1]', self.provider.prompts[0])

    def test_changed_triage_partition_does_not_duplicate_retry_messages(self):
        self.provider = FakeProvider('{"action":"learn_none","proposals":[],"needs_evidence":[]}')
        self.assertEqual(self._run_command('learn', '--limit', '1')[0], 0)
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            db.execute("INSERT INTO chat_sources(log_id,source_id,source_path) VALUES ('session:pi:v2','source','/synthetic/deleted')")
        self.assertEqual(self._run_command('learn','--requeue','no_learn','--since','2000-01-01T00:00:00Z')[0], 0)
        self.provider = IntervalProvider('')
        # A rediscovered source allows ordinary triage; retain the new turn
        # while excluding the already retried turn.
        reports = [{'source_key':'pi:/synthetic/deleted','pending':0}]
        with mock.patch('cos_memory.chat.ingest.sync', return_value=reports), mock.patch(
                'cos_memory.chat.segment.triage_intervals', return_value=([(0, 3)], [])):
            code, out, err = self._run_command('learn', '--limit', '5')
            self.assertEqual(code, 0, err)
            code, out, err = self._run_command('learn', '--limit', '5')
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.provider.prompts), 2)
        self.assertIn('interval: [0,1]', self.provider.prompts[0])
        self.assertIn('interval: [2,3]', self.provider.prompts[1])

    def test_changed_source_does_not_mask_new_partition(self):
        self.provider = FakeProvider('{"action":"learn_none","proposals":[],"needs_evidence":[]}')
        self.assertEqual(self._run_command('learn', '--limit', '1')[0], 0)
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            db.execute("INSERT INTO chat_sources(log_id,source_id,source_path) VALUES ('session:pi:v2','source','/synthetic/deleted')")
        self.assertEqual(self._run_command('learn','--requeue','no_learn','--since','2000-01-01T00:00:00Z')[0], 0)
        self.provider = IntervalProvider('')
        reports = [{'source_key':'pi:/synthetic/deleted','pending':0}]
        with mock.patch('cos_memory.chat.ingest.sync', return_value=reports), mock.patch(
                'cos_memory.chat.segment.triage_intervals', return_value=([], [])):
            self.assertEqual(self._run_command('learn', '--limit', '1')[0], 0)
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            body_id = put_body(db, 'changed synthetic source')
            db.execute("UPDATE messages SET body_id=? WHERE log_id='session:pi:v2' AND seq=0", (body_id,))
            db.execute("UPDATE chat_nodes SET text='changed synthetic source' WHERE log_id='session:pi:v2' AND level=0 AND node_index=0")
        with mock.patch('cos_memory.chat.ingest.sync', return_value=reports), mock.patch(
                'cos_memory.chat.segment.triage_intervals', return_value=([(0, 3)], [])):
            code, out, err = self._run_command('learn', '--limit', '5')
        self.assertEqual(code, 0, err)
        self.assertIn('interval: [0,3]', self.provider.prompts[-1])

    def test_partial_turn_is_reported_and_progresses_when_context_arrives(self):
        self.provider = FakeProvider('{"action":"learn_none","proposals":[],"needs_evidence":[]}')
        self.assertEqual(self._run_command('learn', '--limit', '1')[0], 0)
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            db.execute("INSERT INTO chat_sources(log_id,source_id,source_path) VALUES ('session:pi:v2','source','/synthetic/deleted')")
        self.assertEqual(self._run_command('learn','--requeue','no_learn','--since','2000-01-01T00:00:00Z')[0], 0)
        self.provider = IntervalProvider('')
        reports = [{'source_key':'pi:/synthetic/deleted','pending':0}]
        with mock.patch('cos_memory.chat.ingest.sync', return_value=reports), mock.patch(
                'cos_memory.chat.segment.triage_intervals', return_value=([(0, 2)], [])):
            code, out, err = self._run_command('learn', '--limit', '5')
            self.assertEqual(code, 0, err)
            self.assertIn('retry_partial_overlap_context', out)
            self.assertEqual(len(self.provider.prompts), 1)
        with mock.patch('cos_memory.chat.ingest.sync', return_value=reports), mock.patch(
                'cos_memory.chat.segment.triage_intervals', return_value=([(0, 3)], [])):
            code, out, err = self._run_command('learn', '--limit', '5')
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.provider.prompts), 2)
        self.assertIn('interval: [2,3]', self.provider.prompts[-1])

    def test_failed_interval_requeue_is_prioritized_and_original_failure_is_not_replayed(self):
        self.provider = FailFirstIntervalProvider()
        code, out, err = self._run_command('learn', '--limit', '1')
        self.assertEqual(code, 0, err)
        self.assertIn('failed=1', out)
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            original = db.execute('SELECT * FROM chat_learn_jobs').fetchone()
            db.execute("INSERT INTO chat_sources(log_id,source_id,source_path) VALUES ('session:pi:v2','source','/synthetic/deleted')")
        code, out, err = self._run_command('learn','--requeue','failed','--since','2000-01-01T00:00:00Z')
        self.assertEqual(code, 0, err)
        self.assertIn('queued=1', out)
        code, out, err = self._run_command('learn', '--limit', '1')
        self.assertEqual(code, 0, err)
        self.assertIn('published=1', out)
        self.assertIn('interval: [0,1]', self.provider.prompts[-1])
        with sqlite3.connect(self.home / 'companion.sqlite3') as db:
            self.assertEqual(db.execute('SELECT * FROM chat_learn_jobs').fetchone(), original)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_retry_attempts WHERE outcome='completed'").fetchone()[0], 1)
        with mock.patch('cos_memory.chat.ingest.sync', return_value=[{'source_key':'pi:/synthetic/deleted','pending':0}]):
            code, out, err = self._run_command('learn', '--limit', '1')
        self.assertEqual(code, 0, err)
        self.assertIn('interval: [2,3]', self.provider.prompts[-1])

    def test_learn_resyncs_chat_after_event_ingestion(self):
        from cos_memory.chat.ingest import sync as real_sync
        calls = []
        def tracked_sync(*args, **kwargs):
            calls.append(len(calls) + 1)
            return real_sync(*args, **kwargs)
        with mock.patch('cos_memory.chat.ingest.sync', side_effect=tracked_sync):
            code, out, err = self._run_command('learn', '--limit', '5')
        self.assertEqual(code, 0, err)
        self.assertEqual(calls, [1, 2])
        self.assertIn('published=2', out)

    def test_pi_and_hermes_pending_or_unvisited_source_is_not_published(self):
        for agent in ('pi', 'hermes'):
            with self.subTest(agent=agent):
                with sqlite3.connect(self.home / 'companion.sqlite3') as db:
                    db.execute("UPDATE logs SET agent=? WHERE log_id='session:pi:v2'", (agent,))
                    db.execute("INSERT OR REPLACE INTO chat_sources VALUES ('session:pi:v2','source',?,'fp',0)", (f'/synthetic/{agent}',))
                for key in (f'{agent}:/synthetic/{agent}',):
                    with mock.patch('cos_memory.chat.ingest.sync', return_value=[{'source_key':key,'pending':None}]):
                        code, out, err = self._run_command('learn', '--limit', '5')
                    self.assertEqual(code, 0, err)
                    self.assertIn('failed=0', out)
                    self.assertIn('stopped=waiting_chat_sync', out)
                    self.assertEqual(self.provider.prompts, [])
                with sqlite3.connect(self.home / 'companion.sqlite3') as db:
                    db.execute("DELETE FROM chat_sources WHERE log_id='session:pi:v2'")

    def test_unrelated_unregistered_pi_source_does_not_starve_existing_log(self):
        with mock.patch('cos_memory.chat.ingest.sync', return_value=[{'source_key':'pi:/synthetic/unvisited.jsonl','pending':None}]):
            code, out, err = self._run_command('learn', '--limit', '5')
        self.assertEqual(code, 0, err)
        self.assertIn('published=2', out)

    def test_pi_and_hermes_pending_source_keeps_other_decision(self):
        for agent in ('pi', 'hermes'):
            with self.subTest(agent=agent):
                with sqlite3.connect(self.home / 'companion.sqlite3') as db:
                    db.execute("UPDATE logs SET agent=? WHERE log_id='session:pi:v2'", (agent,))
                    db.execute("UPDATE messages SET source_id=CASE WHEN seq<2 THEN 'pending-source' ELSE 'ready-source' END WHERE log_id='session:pi:v2'")
                    for source in ('pending-source', 'ready-source'):
                        db.execute("INSERT OR REPLACE INTO chat_sources VALUES ('session:pi:v2',?,?, 'fp',0)", (source,f'/synthetic/{agent}/{source}'))
                reports = [{'source_key':f'{agent}:/synthetic/{agent}/pending-source','pending':1},
                           {'source_key':f'{agent}:/synthetic/{agent}/ready-source','pending':0}]
                with mock.patch('cos_memory.chat.ingest.sync', return_value=reports):
                    code, out, err = self._run_command('learn', '--limit', '5')
                self.assertEqual(code, 0, err)
                self.assertIn('failed=0', out)
                self.assertIn('stopped=waiting_chat_sync', out)
                self.assertIn('interval: [2,3]', self.provider.prompts[-1])
                with sqlite3.connect(self.home / 'companion.sqlite3') as db:
                    db.execute("DELETE FROM chat_sources WHERE log_id='session:pi:v2'")
                    db.execute("DELETE FROM chat_learn_jobs")
                    db.execute("DELETE FROM chat_knowledge_origins")

    def test_waiting_fold_resumes_and_preserves_interval_boundaries(self):
        conn=sqlite3.connect(self.home / 'companion.sqlite3')
        conn.execute("UPDATE chat_nodes SET text=substr(text || ?,1,10000) WHERE log_id='session:pi:v2'", (' x'*5200,))
        conn.commit(); conn.close()
        with mock.patch('cos_memory.cli._chat_summary_callbacks', return_value=(None,None)):
            code, out, err = self._run_command('learn', '--limit', '5')
        self.assertEqual(code, 0, err)
        self.assertIn('stopped=waiting_fold', out)
        self.assertIn('no_learn=0', out)
        self.assertIn('processed=0', out)
        self.assertEqual(self.provider.prompts, [])
        with sqlite3.connect(self.home / 'companion.sqlite3') as conn:
            self.assertEqual(conn.execute('SELECT COALESCE(SUM(tokens),0) FROM chat_summary_usage').fetchone()[0], 0)
        summary_calls = []
        def summary(children):
            summary_calls.append(children)
            return 'Synthetic closed summary.', 20
        from cos_memory.chat.view import MAX_SUMMARY_CALLS_PER_LEARN
        self.assertEqual(MAX_SUMMARY_CALLS_PER_LEARN, 8)
        snapshots = []
        with mock.patch('cos_memory.cli._chat_summary_callbacks', return_value=(summary,lambda children:100)):
            previous_calls = 0
            previous_completed = 0
            for _ in range(20):
                code, out, err = self._run_command('learn', '--limit', '5')
                call_delta = len(summary_calls) - previous_calls
                self.assertLessEqual(call_delta, MAX_SUMMARY_CALLS_PER_LEARN)
                previous_calls = len(summary_calls)
                self.assertEqual(code, 0, err)
                with sqlite3.connect(self.home / 'companion.sqlite3') as conn:
                    completed = conn.execute("SELECT COUNT(*) FROM chat_nodes WHERE method='summary'").fetchone()[0]
                    provisional = conn.execute("SELECT COUNT(*) FROM chat_nodes WHERE method='provisional'").fetchone()[0]
                    spent = conn.execute("SELECT COALESCE(SUM(tokens),0) FROM chat_summary_usage").fetchone()[0]
                self.assertGreaterEqual(completed, previous_completed)
                previous_completed = completed
                snapshots.append((call_delta, completed, provisional, spent))
                if 'published=2' in out:
                    break
                self.assertIn('stopped=waiting_fold', out)
        self.assertIn('published=2', out)
        self.assertTrue(snapshots)
        self.assertTrue(any(completed > 0 for _, completed, _, _ in snapshots))
        self.assertEqual(len(summary_calls), len({tuple(call) for call in summary_calls}))
        self.assertEqual(len(self.provider.prompts), 2)
        with sqlite3.connect(self.home / 'companion.sqlite3') as conn:
            self.assertEqual({(start,end) for start,end in conn.execute(
                'SELECT start_seq,end_seq FROM chat_knowledge_origins')}, {(0,1),(2,3)})
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM fold_queue').fetchone()[0], 0)

    def test_one_interval_failure_does_not_block_later_interval(self):
        provider = FailFirstIntervalProvider()
        self.provider = provider
        code, out, err = self._run_command('learn', '--limit', '5')
        self.assertEqual(code, 0, err)
        self.assertIn('failed=1', out)
        self.assertIn('published=1', out)
        with sqlite3.connect(self.home / 'companion.sqlite3') as conn:
            self.assertEqual({(start,end,state) for start,end,state in conn.execute(
                'SELECT start_seq,end_seq,state FROM chat_learn_jobs')},
                {(0,1,'failed'),(2,3,'completed')})
            self.assertEqual({(start,end) for start,end in conn.execute(
                'SELECT start_seq,end_seq FROM chat_knowledge_origins')}, {(2,3)})

    def test_daily_limit_is_sequential_across_chat_intervals(self):
        from cos_memory.util import now_iso
        conn=sqlite3.connect(self.home / 'companion.sqlite3')
        conn.execute("INSERT INTO audit_metrics(job_kind,input_tokens,output_tokens,recorded_at) VALUES ('learn',200000,0,?)", (now_iso(),))
        conn.commit(); conn.close()
        code, out, err = self._run_command('learn', '--limit', '5')
        self.assertEqual(code, 4, f'{err}\n{out}')
        self.assertIn('stopped=budget', out)
        self.assertEqual(self.provider.prompts, [])
        with sqlite3.connect(self.home / 'companion.sqlite3') as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM memory_entries').fetchone()[0], 0)

    def test_schedule_run_uses_chat_learn_without_creating_digests(self):
        code, out, err = self._run_command('schedule', 'run', '--limit', '1')
        self.assertEqual(code, 0, err)
        self.assertIn('published=1', out)
        conn = sqlite3.connect(self.home / 'companion.sqlite3')
        try:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM digests').fetchone()[0], 0)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM chat_knowledge_origins').fetchone()[0], 1)
        finally:
            conn.close()
