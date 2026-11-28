import sqlite3
import unittest
import tempfile
import json
import hashlib
from unittest import mock
from pathlib import Path
from cos_memory.conversation.schema import create_tables
from cos_memory.conversation.tree import add_leaf, TreeStats
from cos_memory.conversation.build import build_tree
from cos_memory.util import now_iso

class Fake:
    name='fake'; model='fake-model'; effort=''
    last_usage=None
    def __init__(self): self.calls=[]
    def complete(self, prompt):
        self.calls.append(prompt)
        return 'summary'

class TreeBuildTests(unittest.TestCase):
    def test_provider_uses_conversation_rules_only_for_summary_purpose(self):
        from cos_memory.review.provider import make_provider
        from cos_memory.review.pi_provider import RULES_PATH
        learn = make_provider('pi')
        summary = make_provider('pi', purpose='conversation_summary')
        self.assertEqual(learn.rules_path, RULES_PATH)
        self.assertNotEqual(summary.rules_path, learn.rules_path)
        self.assertIn('要約器', summary.rules_path.read_text(encoding='utf-8'))
        self.assertIn('判断 JSON', summary.rules_path.read_text(encoding='utf-8'))

    def setUp(self):
        self.db=sqlite3.connect(':memory:'); self.db.row_factory=sqlite3.Row
        self.source = tempfile.TemporaryDirectory()
        self.addCleanup(self.source.cleanup)
        self.hermes = Path(self.source.name) / 'hermes.db'
        h = sqlite3.connect(self.hermes)
        h.executescript("CREATE TABLE sessions(id TEXT,source TEXT); CREATE TABLE messages(id INTEGER PRIMARY KEY,session_id TEXT,role TEXT,content TEXT,timestamp REAL,message_uid TEXT,_compressed_summary INTEGER,tool_calls TEXT);")
        h.execute("INSERT INTO sessions VALUES('s','local')")
        for i, text in enumerate(('short','x'*600)):
            h.execute("INSERT INTO messages(session_id,role,content,timestamp,message_uid) VALUES('s','user',?,?,?)",(text,i,str(i)))
        h.commit(); h.close()
        create_tables(self.db)
        from cos_memory.conversation.hdb import source_key
        self.source_key = source_key(self.hermes)
        self.db.execute("CREATE TABLE audit_metrics(job_kind,job_ref,input_tokens,output_tokens,retries,elapsed_ms,cpu_ms,recorded_at)")
        self.db.execute("INSERT INTO ct_conversations VALUES ('main','now')")
        for i, text in enumerate(('short','x'*600)):
            self.db.execute("INSERT INTO ct_items(conv_id,seq,source_key,session_id,message_uid,part,role,occurred_at,appended_at,content_hash,byte_len) VALUES ('main',?,?,?,?,?,'user','now','now',?,?)", (i,self.source_key,'s',str(i),'body',hashlib.sha256(text.encode()).hexdigest(),len(text)))
            add_leaf(self.db,i,kind='verbatim' if len(text)<=512 else 'summary',line=text,reason=None,limit=512,now='now',stats=TreeStats())
        self.db.commit()
    def test_success_and_failure_audits_record_per_call_elapsed_ms(self):
        from cos_memory.review.provider import ProviderError

        class Outcomes(Fake):
            def __init__(self):
                super().__init__()
                self.outcomes = [ProviderError('temporary'), 'summary']
            def complete(self, prompt):
                self.calls.append(prompt)
                outcome = self.outcomes.pop(0)
                if isinstance(outcome, Exception):
                    raise outcome
                return outcome

        provider = Outcomes()
        clock = iter((10.0, 10.125, 20.0, 20.375))
        with mock.patch('cos_memory.conversation.build.time.monotonic', side_effect=lambda: next(clock)):
            failed = build_tree(self.db, provider, line_limit=512, limit=10,
                                daily_budget=10000, timezone_name='UTC', hermes_db=self.hermes)
        self.assertEqual(failed.calls, 1)
        self.assertEqual(len(provider.calls), 1)
        self.assertEqual(failed.failures, 1)
        row = self.db.execute("select job_ref,elapsed_ms,retries from audit_metrics where job_kind='ct_summary'").fetchone()
        self.assertEqual(tuple(row), ('0:1', 125, 1))
        self.db.execute("update ct_work set state='ready', attempts=0, next_attempt_at=NULL where level=0 and idx=1")
        self.db.commit()
        clock = iter((30.0, 30.250))
        with mock.patch('cos_memory.conversation.build.time.monotonic', side_effect=lambda: next(clock)):
            built = build_tree(self.db, Fake(), line_limit=512, limit=10,
                               daily_budget=10000, timezone_name='UTC', hermes_db=self.hermes)
        self.assertEqual(built.built, 1)
        rows = self.db.execute("select elapsed_ms from audit_metrics where job_kind='ct_summary' order by rowid").fetchall()
        self.assertEqual([row[0] for row in rows], [125, 250])

    def test_usage_limit_audit_records_elapsed_without_retrying_work(self):
        from cos_memory.review.provider import ProviderUsageLimit

        class Limited(Fake):
            def complete(self, prompt):
                self.calls.append(prompt)
                raise ProviderUsageLimit('daily_limit')

        clock = iter((40.0, 40.625))
        with mock.patch('cos_memory.conversation.build.time.monotonic', side_effect=lambda: next(clock)):
            result = build_tree(self.db, Limited(), line_limit=512, limit=10,
                                daily_budget=10000, timezone_name='UTC', hermes_db=self.hermes)
        self.assertTrue(result.usage_limit)
        self.assertEqual(result.calls, 1)
        self.assertEqual(result.failures, 0)
        work = self.db.execute('select attempts,state from ct_work where level=0 and idx=1').fetchone()
        self.assertEqual(tuple(work), (0, 'ready'))
        audit = self.db.execute("select job_ref,elapsed_ms,retries from audit_metrics where job_kind='ct_summary'").fetchone()
        self.assertEqual(tuple(audit), ('0:1', 625, 0))

    def test_long_leaf_and_parents_are_built_by_mock(self):
        fake=Fake()
        result=build_tree(self.db, fake, line_limit=512, limit=10, daily_budget=10000, timezone_name='UTC', hermes_db=self.hermes)
        self.assertEqual(result.calls,1)
        self.assertEqual(self.db.execute('select kind,line from ct_nodes where level=0 and idx=0').fetchone()['kind'],'verbatim')
        self.assertEqual(self.db.execute('select kind from ct_nodes where level=0 and idx=1').fetchone()[0],'summary')
        self.assertEqual(self.db.execute('select kind from ct_nodes where level=1 and idx=0').fetchone()[0],'concat')

    def test_learning_decision_json_is_rejected_but_plain_summary_is_saved(self):
        class Responses(Fake):
            def __init__(self):
                super().__init__()
                self.responses = ['{"action":"learn_none","proposals":[],"needs_evidence":[]}', '通常の会話要約']
            def complete(self, prompt):
                self.calls.append(prompt)
                return self.responses.pop(0)

        fake=Responses()
        result=build_tree(self.db, fake, line_limit=512, limit=10, daily_budget=10000,
                          timezone_name='UTC', hermes_db=self.hermes, max_attempts=1)
        self.assertEqual(result.failures, 1)
        self.assertEqual(result.built, 0)
        self.assertEqual(self.db.execute("select state from ct_work where level=0 and idx=1").fetchone()[0], 'failed')
        self.db.execute("update ct_work set state='ready', attempts=0 where level=0 and idx=1")
        self.db.commit()
        result=build_tree(self.db, fake, line_limit=512, limit=10, daily_budget=10000,
                          timezone_name='UTC', hermes_db=self.hermes)
        self.assertEqual(result.failures, 0)
        self.assertEqual(result.built, 1)
        self.assertEqual(self.db.execute("select line from ct_nodes where level=0 and idx=1").fetchone()[0], '通常の会話要約')
        self.assertFalse(self.db.execute("select 1 from ct_nodes where line like '%learn_none%'").fetchone())

    def test_invalid_summary_reasons_are_classified_without_persisting_bodies(self):
        input_marker = 'INPUT_ONLY_MARKER'
        source_text = input_marker + 'x' * 600
        h = sqlite3.connect(self.hermes)
        h.execute("update messages set content=? where message_uid='1'", (source_text,))
        h.commit()
        h.close()
        self.db.execute('update ct_items set content_hash=?, byte_len=? where seq=1',
                        (hashlib.sha256(source_text.encode()).hexdigest(), len(source_text)))
        self.db.commit()
        cases = (
            ('invalid_summary_empty', '   ', None),
            ('invalid_summary_multiline', 'first line\nRESPONSE_MULTILINE_MARKER', 'RESPONSE_MULTILINE_MARKER'),
            ('invalid_summary_too_long', 'x' * 512 + 'RESPONSE_TOO_LONG_MARKER', 'RESPONSE_TOO_LONG_MARKER'),
            ('invalid_summary_learning_decision_json', '{"action":"learn_none","private":"RESPONSE_DECISION_MARKER"}', 'RESPONSE_DECISION_MARKER'),
        )
        for expected, response, response_marker in cases:
            with self.subTest(reason=expected):
                class Response(Fake):
                    def complete(self, prompt):
                        self.calls.append(prompt)
                        return response

                fake = Response()
                result = build_tree(self.db, fake, line_limit=512, limit=10,
                                    daily_budget=10000, timezone_name='UTC', hermes_db=self.hermes)
                self.assertIn(input_marker, fake.calls[0])
                self.assertEqual(result.failure_kinds, {expected: 1})
                last_error = self.db.execute(
                    'select last_error from ct_work where level=0 and idx=1').fetchone()[0]
                self.assertEqual(last_error, expected)
                error_record = repr((result.failure_kinds, last_error))
                self.assertNotIn(input_marker, error_record)
                if response_marker is not None:
                    self.assertNotIn(response_marker, error_record)
                self.assertEqual(self.db.execute(
                    "select count(*) from audit_metrics where job_kind='ct_summary'").fetchone()[0], 0)
                self.db.execute("update ct_work set state='ready', attempts=0, next_attempt_at=NULL, last_error=NULL where level=0 and idx=1")
                self.db.commit()

    def test_summary_metadata_and_token_truncation(self):
        fake=Fake()
        result=build_tree(self.db, fake, line_limit=512, limit=10, daily_budget=10000, timezone_name='UTC', hermes_db=self.hermes, max_input_tokens=10)
        node=self.db.execute("select provider,model,effort from ct_nodes where level=0 and idx=1").fetchone()
        self.assertEqual(tuple(node), ('fake','fake-model',''))
        self.assertLessEqual(len(fake.calls[0]), 3*10 + 100)

    def test_daily_limit_still_builds_non_model_nodes_and_dynamic_parents(self):
        fake=Fake()
        self.db.execute("INSERT INTO audit_metrics VALUES('learn','x',100,0,0,0,NULL,'2026-11-27T00:00:00+00:00')")
        self.db.execute("INSERT INTO ct_items SELECT conv_id,2,source_key,session_id,'2','body',role,occurred_at,appended_at,content_hash,byte_len,late FROM ct_items WHERE seq=0")
        self.db.execute("INSERT INTO ct_work VALUES('main',0,2,'ready',0,NULL,NULL,'now')")
        self.db.execute("INSERT INTO ct_items SELECT conv_id,3,source_key,session_id,'3','body',role,occurred_at,appended_at,content_hash,byte_len,late FROM ct_items WHERE seq=0")
        from cos_memory.conversation.tree import _insert_node
        _insert_node(self.db,0,3,'verbatim','short',None,'now')
        self.db.commit()
        result=build_tree(self.db, fake, line_limit=512, limit=0, daily_budget=1, timezone_name='UTC', hermes_db=self.hermes)
        self.assertTrue(self.db.execute("select 1 from ct_nodes where level=0 and idx=2").fetchone())
        self.assertTrue(self.db.execute("select 1 from ct_nodes where level=1 and idx=1").fetchone())

    def test_no_provider_continues_to_later_omitted_nodes_and_concat(self):
        from cos_memory.conversation.tree import _insert_node
        # Long first item needs a model. The next item's source is gone and can
        # still become omitted; a ready short sibling then enables concat.
        self.db.execute("INSERT INTO ct_items SELECT conv_id,2,source_key,session_id,'gone','body',role,occurred_at,appended_at,content_hash,byte_len,late FROM ct_items WHERE seq=0")
        self.db.execute("INSERT INTO ct_work VALUES('main',0,2,'ready',0,NULL,NULL,'now')")
        self.db.execute("UPDATE ct_items SET message_uid='missing' WHERE seq=2")
        self.db.execute("INSERT INTO ct_items SELECT conv_id,3,source_key,session_id,'3','body',role,occurred_at,appended_at,content_hash,byte_len,late FROM ct_items WHERE seq=0")
        _insert_node(self.db,0,3,'verbatim','short',None,'now')
        self.db.commit()
        result=build_tree(self.db, None, line_limit=512, limit=10, daily_budget=10000, hermes_db=self.hermes)
        self.assertEqual(result.calls,0)
        self.assertEqual(self.db.execute("select kind from ct_nodes where level=0 and idx=2").fetchone()[0], 'omitted')
        self.assertEqual(self.db.execute("select kind from ct_nodes where level=1 and idx=1").fetchone()[0], 'concat')
        self.assertTrue(self.db.execute("select 1 from ct_work where level=0 and idx=1").fetchone())

    def test_daily_limit_leaves_work_for_next_run(self):
        fake=Fake()
        self.db.execute("INSERT INTO audit_metrics VALUES('learn','x',1,0,0,0,NULL,?)", (now_iso(),))
        self.db.commit()
        result=build_tree(self.db, fake, line_limit=512, limit=10, daily_budget=1, timezone_name='UTC', hermes_db=self.hermes)
        self.assertTrue(result.budget_exhausted)
        self.assertEqual(len(fake.calls),0)
        self.assertTrue(self.db.execute("select 1 from ct_work where state='ready'").fetchone())

if __name__=='__main__': unittest.main()
