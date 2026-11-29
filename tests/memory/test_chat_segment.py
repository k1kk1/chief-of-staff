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
        self.assertEqual(render_segment(self.db, 'l', 1, 2), '1+1|b\n2+1|c')
        self.db.execute("INSERT INTO chat_nodes VALUES ('l',1,0,'pending','provisional','now')")
        self.assertIsNone(render_segment(self.db, 'l', 0, 1))
        self.assertEqual(tuple(self.db.execute("SELECT log_id,level,node_index,priority FROM fold_queue").fetchone()), ('l',1,0,3))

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
        self.assertEqual(db.execute("SELECT created_at FROM ct_conversations WHERE conv_id='legacy'").fetchone()[0], 'unchanged')
        names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertTrue({'fold_queue','chat_knowledge_origins','chat_learn_jobs','chat_learn_proposals','chat_sources'} <= names)
        self.assertEqual(db.execute("SELECT path FROM log_sources WHERE source_id='legacy-source'").fetchone()[0], '/synthetic/legacy.log')
        db.close()
