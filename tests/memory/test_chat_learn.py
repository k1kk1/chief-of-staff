from contextlib import closing
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from cos_memory.chat.segment import read_origins
from cos_memory.chat.store import put_body
from cos_memory.chat.view import build_view, ensure_schema as ensure_view_schema
from cos_memory.learn import run_chat_learn
from cos_memory.normalize.redact import Redactor
from cos_memory.review.provider import FakeProvider, ProviderError
from cos_memory.store.db import connect as _raw_connect
from cos_memory.store.migrate import ensure_schema


def connect(path):
    return closing(_raw_connect(path))


class ChatLearnTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'chat.db'
        with connect(self.path) as db:
            ensure_schema(db)
            ensure_view_schema(db)
            db.execute("INSERT INTO projects VALUES ('p','[]','project','now')")
            db.execute("INSERT INTO logs(log_id,agent,project,title,created_at,updated_at,total) VALUES ('log','pi','p','test','now','now',16)")
            for seq in range(16):
                body = ('message-%02d ' % seq) + ('x' * 490)
                bid = put_body(db, body)
                db.execute("INSERT INTO messages VALUES ('log',?,'user',NULL,'source',?,?,?,?)",
                           (seq, str(seq), str(seq), bid, len(body)))
                db.execute("INSERT INTO chat_nodes VALUES ('log',0,?,?, 'original','now')", (seq, body[:512]))
        self.cfg = SimpleNamespace(review=SimpleNamespace(review_max_input_tokens=10000, daily_token_budget=100000), timezone='UTC')
        self.redactor = Redactor(b'x' * 32)

    def response(self, digest):
        return json.dumps({'action':'propose_memory','proposals':[{'type':'memory','target_id':None,'scope':'p',
            'summary':'test','candidate_text':'Stable synthetic finding.', 'evidence_refs':[digest], 'uncertainties':[]}],
            'needs_evidence':[]})

    def test_fold_wait_then_reuse_summary_and_publish_origin_without_digest(self):
        provider = FakeProvider(self.response('chat-interval:PLACEHOLDER'))
        first = run_chat_learn(self.path, self.cfg, provider, self.redactor, log_id='log', start_seq=0, end_seq=15)
        self.assertEqual(first.stopped, 'waiting_fold')
        self.assertEqual(provider.prompts, [])
        with connect(self.path) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='fold_queue'").fetchone())
            calls = []
            view = build_view(
                db, 'log', 4000,
                summarize=lambda children: (calls.append(tuple(children)) or 'folded summary', 0),
                interval=(0, 15),
            )
            self.assertTrue(calls)
            self.assertEqual(view['summary_warnings'], [])
            self.assertEqual(db.execute("SELECT method FROM chat_nodes WHERE log_id='log' AND level=1 AND node_index=0").fetchone()[0], 'summary')
            self.assertGreater(db.execute("SELECT COUNT(*) FROM chat_nodes WHERE log_id='log' AND level>=1 AND method='summary'").fetchone()[0], 0)
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='fold_queue'").fetchone())
            # Cached nodes are retained and used by the subsequent segment render.
            from cos_memory.chat.segment import interval_id
            interval = interval_id('log', 0, 15)
            db.commit()
        provider = FakeProvider(self.response(interval))
        result = run_chat_learn(self.path, self.cfg, provider, self.redactor, log_id='log', start_seq=0, end_seq=15)
        self.assertEqual(result.published, 1)
        self.assertIn('\nlog_id: log\ninterval: [0,15]\nchat_tree:', provider.prompts[0])
        self.assertIn('0+2|folded summary', provider.prompts[0])
        self.assertNotIn('digest:', provider.prompts[0])
        with connect(self.path) as db:
            knowledge = db.execute("SELECT memory_id,version FROM memory_entries WHERE status='published'").fetchone()
            self.assertEqual(read_origins(db, knowledge['memory_id'], knowledge['version']), [('log',0,15)])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM digests").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM audit_metrics WHERE job_ref LIKE 'chat-job:%'").fetchone()[0], 1)

    def test_new_skill_is_published_with_chat_origin(self):
        from cos_memory.chat.segment import interval_id
        candidate = "---\nname: quick-steps\ndescription: Reusable steps\n---\n\n# Steps\n\nDo the thing.\n"
        interval = interval_id('log', 0, 15)
        response = json.dumps({'action':'propose_skill','proposals':[{'type':'skill_new','target_id':None,'scope':'p',
            'summary':'quick-steps','candidate_text':candidate,'evidence_refs':[interval],'uncertainties':[]}],
            'needs_evidence':[]})
        with connect(self.path) as db:
            db.execute("INSERT INTO chat_nodes VALUES ('log',4,0,'cached fold','summary','now')")
        result = run_chat_learn(self.path, self.cfg, FakeProvider(response), self.redactor,
                                log_id='log', start_seq=0, end_seq=15)
        self.assertEqual(result.published, 1)
        with connect(self.path) as db:
            row = db.execute("SELECT skill_id,version FROM skill_versions WHERE status='published'").fetchone()
            self.assertEqual(read_origins(db, row['skill_id'], row['version']), [('log',0,15)])
            self.assertEqual(db.execute("SELECT origin FROM knowledge_origins WHERE knowledge_id=?", (row['skill_id'],)).fetchone()[0], 'auto')

    def test_skill_patch_is_published_as_new_version_with_chat_origin(self):
        from cos_memory.chat.segment import interval_id
        candidate = "---\nname: quick-steps\ndescription: Updated reusable steps\n---\n\n# Steps\n\nDo it carefully.\n"
        base = "---\nname: quick-steps\ndescription: Reusable steps\n---\n\n# Steps\n\nDo the thing.\n"
        interval = interval_id('log', 0, 15)
        response = json.dumps({'action':'propose_patch','proposals':[{'type':'skill_patch','target_id':'skill-existing','scope':'p',
            'summary':'updated steps','candidate_text':candidate,'evidence_refs':[interval],'uncertainties':[]}],
            'needs_evidence':[]})
        with connect(self.path) as db:
            db.execute("INSERT INTO chat_nodes VALUES ('log',4,0,'cached fold','summary','now')")
            db.execute("INSERT INTO skills(skill_id,name,scope) VALUES ('skill-existing','quick-steps','p')")
            db.execute("INSERT INTO skill_versions VALUES ('skill-existing',1,?,?, 'published','now')",
                       (base, __import__('hashlib').sha256(base.encode()).hexdigest()))
        result = run_chat_learn(self.path, self.cfg, FakeProvider(response), self.redactor,
                                log_id='log', start_seq=0, end_seq=15)
        self.assertEqual(result.published, 1)
        with connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM skill_versions WHERE skill_id='skill-existing'").fetchone()[0], 2)
            self.assertEqual(read_origins(db, 'skill-existing', 2), [('log',0,15)])

    def test_invalid_response_leaves_no_knowledge_or_provenance(self):
        with connect(self.path) as db:
            db.execute("INSERT INTO chat_nodes VALUES ('log',4,0,'cached fold','summary','now')")
        provider = FakeProvider('not json')
        result = run_chat_learn(self.path, self.cfg, provider, self.redactor, log_id='log', start_seq=0, end_seq=15)
        self.assertEqual(result.failed, 1)
        with connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM memory_entries").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_knowledge_origins").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM digests").fetchone()[0], 0)

    def test_retry_failed_interval_preserves_job_and_records_publication(self):
        from cos_memory.chat.requeue import enqueue
        from cos_memory.chat.requeue_preview import preview
        from cos_memory.chat.segment import interval_id
        with connect(self.path) as db:
            db.execute("INSERT INTO chat_nodes VALUES ('log',4,0,'cached fold','summary','now')")
        self.assertEqual(run_chat_learn(self.path, self.cfg, FakeProvider('invalid'), self.redactor,
                                       log_id='log', start_seq=0, end_seq=15).failed, 1)
        selection = preview(self.path, 'failed', '2000-01-01T00:00:00Z')
        self.assertEqual(selection['matched'], 1)
        with connect(self.path) as db:
            original = tuple(db.execute('SELECT * FROM chat_learn_jobs').fetchone())
            db.execute("INSERT INTO chat_sources(log_id,source_id,source_path) VALUES ('log','source','/synthetic/source')")
            enqueue(db, selection, 'failed')
            request = db.execute('SELECT request_id FROM chat_retry_requests').fetchone()[0]
        result = run_chat_learn(self.path, self.cfg, FakeProvider(self.response(interval_id('log',0,15))), self.redactor,
                                log_id='log', start_seq=0, end_seq=15, retry_request_id=request)
        self.assertEqual(result.published, 1)
        with connect(self.path) as db:
            self.assertEqual(tuple(db.execute('SELECT * FROM chat_learn_jobs').fetchone()), original)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_retry_attempts WHERE outcome='completed'").fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM chat_knowledge_origins').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM audit_metrics WHERE job_kind=\'learn\'').fetchone()[0], 2)

    def test_origin_write_failure_rolls_back_publication_and_job_completion(self):
        from cos_memory.chat.segment import interval_id
        with connect(self.path) as db:
            db.execute("INSERT INTO chat_nodes VALUES ('log',4,0,'cached fold','summary','now')")
            db.execute("CREATE TRIGGER fail_chat_origin BEFORE INSERT ON chat_knowledge_origins BEGIN SELECT RAISE(ABORT,'forced'); END")
        provider = FakeProvider(self.response(interval_id('log',0,15)))
        result = run_chat_learn(self.path, self.cfg, provider, self.redactor, log_id='log', start_seq=0, end_seq=15)
        self.assertEqual(result.failed, 1)
        with connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM memory_entries").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM approvals").fetchone()[0], 0)
            job = db.execute("SELECT job_id,state FROM chat_learn_jobs").fetchone()
            self.assertEqual(job['state'], 'failed')
            audit = db.execute("SELECT job_ref,recorded_at FROM audit_metrics WHERE job_kind='learn'").fetchone()
            self.assertEqual(audit['job_ref'], f"chat-job:{job['job_id']}:failed")
            self.assertTrue(audit['recorded_at'])

    def test_daily_learn_budget_blocks_before_provider_call(self):
        from cos_memory.util import now_iso
        with connect(self.path) as db:
            db.execute("INSERT INTO chat_nodes VALUES ('log',4,0,'cached fold','summary','now')")
            db.execute("INSERT INTO audit_metrics(job_kind,input_tokens,output_tokens,recorded_at) VALUES ('learn',100000,0,?)", (now_iso(),))
        provider = FakeProvider(self.response('unused'))
        result = run_chat_learn(self.path, self.cfg, provider, self.redactor, log_id='log', start_seq=0, end_seq=15)
        self.assertEqual(result.stopped, 'budget')
        self.assertEqual(provider.prompts, [])

    def test_existing_published_knowledge_is_not_replaced_or_duplicated(self):
        from cos_memory.store.knowledge import add_manual
        with connect(self.path) as db:
            kid, version = add_manual(db, 'p', 'Stable synthetic finding.', redactor=self.redactor, author='owner')
            db.execute("INSERT INTO chat_nodes VALUES ('log',4,0,'cached fold','summary','now')")
        from cos_memory.chat.segment import interval_id
        provider = FakeProvider(self.response(interval_id('log',0,15)))
        result = run_chat_learn(self.path, self.cfg, provider, self.redactor, log_id='log', start_seq=0, end_seq=15)
        self.assertEqual(result.duplicate, 1)
        self.assertIn('0+16|cached fold', provider.prompts[0])
        with connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM memory_entries WHERE memory_id=?",(kid,)).fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_knowledge_origins").fetchone()[0], 0)

    def test_global_scope_proposal_is_never_auto_published_and_revoked_blocks_reproposal(self):
        from cos_memory.chat.segment import interval_id
        from cos_memory.store.knowledge import add_manual, revoke
        interval = interval_id('log', 0, 15)
        global_resp = json.dumps({'action': 'propose_memory', 'proposals': [{
            'type': 'memory', 'target_id': None, 'scope': 'global',
            'summary': 'g', 'candidate_text': 'Should stay quarantined.',
            'evidence_refs': [interval], 'uncertainties': []}], 'needs_evidence': []})
        with connect(self.path) as db:
            db.execute("INSERT INTO chat_nodes VALUES ('log',4,0,'cached fold','summary','now')")
            kid, _ = add_manual(db, 'p', 'Previously revoked fact.', redactor=self.redactor, author='owner')
            revoke(db, kid, actor='owner', reason='obsolete')
        provider = FakeProvider(global_resp)
        result = run_chat_learn(self.path, self.cfg, provider, self.redactor, log_id='log', start_seq=0, end_seq=15)
        self.assertIn('Previously revoked fact.', provider.prompts[0])
        self.assertEqual(result.published, 0)
        with connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM memory_entries WHERE scope='global'").fetchone()[0], 0)

    def test_learn_cli_is_noop_when_nothing_to_learn(self):
        import helpers
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mem = root / 'cos'
            mem.mkdir(mode=0o700)
            (mem / 'memory.toml').write_text('[[projects]]\nid = "p"\npaths = ["/tmp/p"]\n[review]\nprovider = "pi"\n', encoding='utf-8')
            env = {**__import__('os').environ, 'HOME': str(root), 'COS_HOME': str(mem), 'COS_MEMORY_HOME': str(mem)}
            with __import__('unittest').mock.patch.dict(__import__('os').environ, env):
                out = __import__('io').StringIO()
                with __import__('contextlib').redirect_stdout(out):
                    code = __import__('cos_memory.cli', fromlist=['main']).main(['learn'])
            self.assertEqual(code, 0)
            self.assertIn('stopped=idle', out.getvalue())
            self.assertIn('published=0', out.getvalue())

    def test_provider_failure_records_tokens_and_elapsed_on_report(self):
        class _FailingProvider:
            name = "fake"
            model = "m"
            effort = None
            def complete(self, prompt: str) -> str:
                err = ProviderError("boom")
                err.usage = (77, 19)
                raise err

        with connect(self.path) as db:
            db.execute("INSERT INTO chat_nodes VALUES ('log',4,0,'cached fold','summary','now')")
        result = run_chat_learn(self.path, self.cfg, _FailingProvider(), self.redactor, log_id='log', start_seq=0, end_seq=15)
        self.assertEqual((result.failed, result.stopped), (1, 'provider_error'))
        self.assertEqual((result.input_tokens, result.output_tokens), (77, 19))
        self.assertGreaterEqual(result.elapsed_ms, 0)

    def test_interval_prompt_exposes_interval_id_matching_validator_and_skill_rule(self):
        import re
        from cos_memory.chat.segment import interval_id
        from cos_memory.review.pi_provider import RULES_PATH

        class _EchoHeaderProvider:
            name = "fake"
            model = "m"
            effort = None

            def __init__(self):
                self.prompts = []

            def complete(self, prompt: str) -> str:
                self.prompts.append(prompt)
                project = re.search(r"^project_id: (\S+)$", prompt, re.M).group(1)
                ref = re.search(r"^interval_id: (\S+)$", prompt, re.M).group(1)
                return json.dumps({
                    "action": "propose_memory",
                    "proposals": [{
                        "type": "memory",
                        "target_id": None,
                        "scope": project,
                        "summary": "header ref",
                        "candidate_text": "Synthetic fact referencing prompt interval_id.",
                        "evidence_refs": [ref],
                        "uncertainties": [],
                    }],
                    "needs_evidence": [],
                })

        with connect(self.path) as db:
            db.execute("INSERT INTO chat_nodes VALUES ('log',4,0,'cached fold','summary','now')")
        provider = _EchoHeaderProvider()
        result = run_chat_learn(self.path, self.cfg, provider, self.redactor, log_id='log', start_seq=0, end_seq=15)
        self.assertEqual((result.published, result.failed, result.stopped), (1, 0, 'limit'))
        self.assertIn(f"\ninterval_id: {interval_id('log', 0, 15)}\n", provider.prompts[0])
        rules = RULES_PATH.read_text(encoding="utf-8")
        self.assertIn("`interval_id`", rules)
        self.assertNotIn("<log_id>:<start>-<end>", rules)

