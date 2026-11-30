"""Projection keeps provable chat-only candidates after candidate pruning."""
import contextlib
import hashlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.memory import test_chat_candidate_learn as candidate_fixture
from tests.memory import test_chat_candidate_cli as cli_fixture
from cos_memory.distribute import generate
from cos_memory.store.db import connect
from cos_memory.review.provider import FakeProvider


class PrunedChatOriginsTest(unittest.TestCase):
    def test_pi_and_hermes_use_registered_chat_source_and_publication_job(self):
        for agent in ('pi', 'hermes'):
            with self.subTest(agent=agent), tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {
                'HOME': home, 'COS_HOME': str(Path(home) / 'cos'), 'COS_MEMORY_HOME': str(Path(home) / 'memory'),
            }):
                case = candidate_fixture.ChatCandidateLearnTests(methodName='runTest')
                try:
                    case.setUp()
                    digest = case.message_ids_hash
                    candidate = 'chat-candidate:' + hashlib.sha256(f'log|source|0|{digest}'.encode()).hexdigest()[:24]
                    with connect(case.path) as db:
                        db.execute('UPDATE logs SET agent=?', (agent,))
                        db.execute("INSERT OR REPLACE INTO chat_sources VALUES ('log','source','synthetic-path','fingerprint',0)")
                        db.execute('UPDATE chat_triage_candidates SET candidate_id=?,agent=?', (candidate, agent))
                        db.execute('UPDATE chat_candidate_views SET candidate_id=?', (candidate,))
                    case.candidate_id = candidate
                    self.assertEqual(case.run_candidate(FakeProvider(case.response())).published, 1)
                    with connect(case.path) as db:
                        db.execute('DELETE FROM chat_triage_candidates')
                        kid = db.execute('SELECT memory_id FROM memory_entries').fetchone()[0]
                        db.execute("INSERT INTO chat_knowledge_origins VALUES (?,1,'log',0,2)", (kid,))
                        pairs = json.dumps([['source', 'source-a']], separators=(',', ':'))
                        db.execute("INSERT INTO chat_origin_history (knowledge_id,version,log_id,start_seq,end_seq,reason,message_ids_json,message_ids_hash,recorded_at) VALUES (?,1,'log',0,0,'source_content_changed',?,?, 'now')", (kid, pairs, hashlib.sha256(pairs.encode()).hexdigest()))
                        refs = json.loads(generate(db, 'p', include_evidence=True)['evidence.json'])[kid]
                        self.assertEqual({r['origin'] for r in refs}, {'chat_candidate', 'chat_interval', 'chat_history'})
                        db.execute("DELETE FROM chat_sources WHERE log_id='log' AND source_id='source'")
                        with self.assertRaisesRegex(ValueError, 'source or generation missing'):
                            generate(db, 'p', include_evidence=True)
                        db.execute("INSERT INTO chat_sources VALUES ('log','source','synthetic-path','fingerprint',0)")
                        db.execute("UPDATE chat_learn_proposals SET state='rejected'")
                        with self.assertRaisesRegex(ValueError, 'source or generation missing'):
                            generate(db, 'p', include_evidence=True)
                        db.execute("UPDATE chat_learn_proposals SET state='approved'")
                        db.execute("UPDATE logs SET project='other'")
                        with self.assertRaisesRegex(ValueError, 'project mismatch'):
                            generate(db, 'p', include_evidence=True)
                        db.execute("UPDATE logs SET project='p'")
                        db.execute("DELETE FROM messages WHERE source_uid='source-b'")
                        with self.assertRaisesRegex(ValueError, 'messages missing'):
                            generate(db, 'p', include_evidence=True)
                finally:
                    case.doCleanups()

    def test_cli_explains_missing_provenance(self):
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {
            'HOME': home, 'COS_HOME': str(Path(home) / 'cos'), 'COS_MEMORY_HOME': str(Path(home) / 'memory'),
        }):
            case = cli_fixture.CandidateLearnCliTests(methodName='runTest')
            try:
                case.setUp()
                case.prepare_native_source_log('codex')
                self.assertEqual(case.run_learn()[0], 0)
                with case.db() as db:
                    db.execute('DELETE FROM chat_origin_history')
                    db.execute("UPDATE projections SET state='planned'")
                from cos_memory.cli import _publish_planned_projections
                from cos_memory.config import resolve_paths
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    self.assertEqual(_publish_planned_projections(resolve_paths()), 1)
                self.assertIn('published knowledge has no verified provenance', output.getvalue())
            finally:
                case.doCleanups()
