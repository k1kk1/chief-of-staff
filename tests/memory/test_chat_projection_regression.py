"""Regression: candidate learning must publish a usable project projection."""
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.memory import test_chat_candidate_cli as fixture
from cos_memory.distribute import generate


class ChatProjectionRegression(unittest.TestCase):
    def test_candidate_learn_projects_its_published_knowledge(self):
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {
            "HOME": home, "COS_HOME": str(Path(home) / "cos"),
            "COS_MEMORY_HOME": str(Path(home) / "memory"),
        }):
            case = fixture.CandidateLearnCliTests(methodName="runTest")
            try:
                case.setUp()
                case.prepare_native_source_log('codex')
                code, out, err = case.run_learn()
                self.assertEqual(code, 0, err)
                self.assertIn('published=2', out)
                with case.db() as db:
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_origin_history").fetchone()[0], 2)
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM provenance").fetchone()[0], 0)
                    # This should accept the recorded chat origins as provenance.
                    generate(db, 'proj-a', include_evidence=True)
                self.assertNotIn('projection: failed', out)
                current = case.home / 'projection/proj-a/current'
                self.assertTrue((current / 'CONTEXT.md').is_file())
                evidence = json.loads((current / 'evidence.json').read_text())
                self.assertEqual(len(evidence), 2)
                self.assertTrue(all(refs[0]['origin'] == 'chat_candidate' for refs in evidence.values()))
                self.assertNotIn('msg-', json.dumps(evidence))
                kid = next(iter(evidence))
                code, out, err = case.cli('knowledge', 'revoke', kid, '--reason', 'synthetic')
                self.assertEqual(code, 0, err)
                self.assertNotIn(kid, json.loads((current / 'evidence.json').read_text()))
                code, out, err = case.cli('knowledge', 'rollback', kid, '--to', '1', '--reason', 'synthetic')
                self.assertEqual(code, 0, err)
                self.assertNotIn('projections_failed=1', out)
                self.assertEqual(json.loads((current / 'evidence.json').read_text())[kid][0]['knowledge_version'], 2)
                with case.db() as db:
                    encoded = json.dumps(['synthetic-id'], separators=(',', ':'))
                    db.execute("INSERT INTO chat_origin_history (knowledge_id,version,log_id,start_seq,end_seq,reason,message_ids_json,message_ids_hash,recorded_at) VALUES (?,1,'session:pi:interleaved',0,1,'candidate',?,?, 'now')", (kid, encoded, hashlib.sha256(encoded.encode()).hexdigest()))
                    refs = json.loads(generate(db, 'proj-a', include_evidence=True)['evidence.json'])[kid]
                    self.assertEqual(len(refs), 2)
                    db.execute("UPDATE logs SET project='other' WHERE log_id='session:pi:interleaved'")
                    with self.assertRaisesRegex(ValueError, 'project mismatch'):
                        generate(db, 'proj-a', include_evidence=True)
                    db.execute("UPDATE logs SET project='proj-a' WHERE log_id='session:pi:interleaved'")
                    skill = 'skill-chat:0123456789abcdef'
                    db.execute("INSERT INTO skills(skill_id,name,scope) VALUES (?, 'synthetic skill', 'proj-a')", (skill,))
                    db.execute("INSERT INTO skill_versions VALUES (?,1,?,'hash','published','now')", (skill, '---\nname: synthetic\ndescription: synthetic\n---\nbody\n'))
                    db.execute("INSERT INTO chat_knowledge_origins VALUES (?,1,'session:pi:interleaved',0,1)", (skill,))
                    files = generate(db, 'proj-a', include_evidence=True)
                    self.assertEqual(json.loads(files['evidence.json'])[skill][0]['origin'], 'chat_interval')
                    skill_paths = [name for name in files if name.startswith('skills/')]
                    self.assertEqual(len(skill_paths), 1)
                    self.assertIn(skill_paths[0], files['CONTEXT.md'].decode())
            finally:
                case.doCleanups()
