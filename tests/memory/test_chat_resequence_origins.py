import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import helpers
from cos_memory.chat.ingest import ingest_file
from cos_memory.chat.mcp import MemoryMCP
from cos_memory.chat.segment import ensure_schema as ensure_segment_schema
from cos_memory.chat.store import put_body
from cos_memory.chat.view import ensure_schema as ensure_view_schema
from cos_memory.normalize.redact import Redactor
from cos_memory.store.db import connect
from cos_memory.store.migrate import ensure_schema


class ChatResequenceOriginTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "memory.sqlite3"
        self.source = Path(self.tmp.name) / "session.jsonl"
        self.redactor = Redactor(b"synthetic-secret-key")
        self.log_id = "session:pi:synthetic-session"
        self.conn = connect(self.path)
        ensure_schema(self.conn)
        ensure_view_schema(self.conn)
        ensure_segment_schema(self.conn)
        self.conn.execute("INSERT INTO projects VALUES ('p','[]','project','now')")
        self.conn.commit()
        self.rows = [
            ("u1", None, "user", "2026-01-01T00:10:00Z", "First synthetic question for provenance."),
            ("a1", "u1", "assistant", "2026-01-01T00:11:00Z", "First synthetic answer with unique wording."),
            ("u2", "a1", "user", "2026-01-01T00:12:00Z", "Second synthetic question for provenance."),
            ("a2", "u2", "assistant", "2026-01-01T00:13:00Z", "Second synthetic answer with unique wording."),
        ]
        self._write_source(self.rows)
        ingest_file(self.conn, "pi", self.source, self.redactor, project="p")
        self.conn.commit()

    def tearDown(self):
        self.conn.close()

    def _write_source(self, rows):
        records = [{"type": "session", "id": "synthetic-session", "cwd": self.tmp.name}]
        for uid, parent, role, stamp, text in rows:
            records.append({"type": "message", "id": uid, "parentId": parent,
                            "timestamp": stamp, "message": {"role": role, "content": text}})
        self.source.write_text("".join(json.dumps(row) + "\n" for row in records), encoding="utf-8")

    def _publish_synthetic_knowledge(self, origins, jobs):
        self.conn.execute("INSERT INTO memory_entries VALUES ('knowledge',1,'p','Synthetic published knowledge.','published','now')")
        self.conn.execute("INSERT INTO knowledge_origins VALUES ('knowledge',1,'auto','test',NULL,'now',NULL,NULL,NULL)")
        for start, end in origins:
            self.conn.execute("INSERT INTO chat_knowledge_origins VALUES ('knowledge',1,?,?,?)",
                              (self.log_id, start, end))
        for start, end, state in jobs:
            self.conn.execute("INSERT INTO chat_learn_jobs(log_id,start_seq,end_seq,state,result,created_at) VALUES (?,?,?,?,?,?)",
                              (self.log_id, start, end, state, "propose_memory" if state == "completed" else None, "now"))
        self.conn.commit()

    def _server(self):
        return MemoryMCP(self.conn, own_log=self.log_id, scope="full")

    def test_insert_before_interval_rebases_origin_and_completed_job_to_same_leaf(self):
        self._publish_synthetic_knowledge([(1, 2), (2, 3)], [(1, 2, "completed"), (2, 3, "queued")])
        late = ("late", "a2", "user", "2026-01-01T00:05:00Z", "Late synthetic message before prior turns.")
        self.rows.append(late)
        self._write_source(self.rows)
        ingest_file(self.conn, "pi", self.source, self.redactor, project="p")
        self.conn.commit()

        found = self._server().call("memory_origin", {"knowledge_id": "knowledge", "version": 1})
        self.assertEqual(found, [
            {"log_id": self.log_id, "start_seq": 2, "end_seq": 3, "version": 1},
            {"log_id": self.log_id, "start_seq": 3, "end_seq": 4, "version": 1},
        ])
        zoom = self._server().call("memory_zoom", {"log": self.log_id, "id": 2, "n": 1})
        self.assertEqual(zoom["content"]["text"], "First synthetic answer with unique wording.")
        self.assertEqual({(row[0], row[1], row[2]) for row in self.conn.execute(
            "SELECT start_seq,end_seq,state FROM chat_learn_jobs")},
            {(2, 3, "completed"), (3, 4, "queued")})

    def test_late_message_inside_origin_invalidates_it_and_never_marks_new_range_done(self):
        self._publish_synthetic_knowledge([(0, 1)], [(0, 1, "completed"), (0, 3, "queued")])
        self.conn.execute("INSERT INTO fold_queue(log_id,level,node_index,priority) VALUES (?,1,0,3)", (self.log_id,))
        self.conn.commit()
        late = ("late", "a2", "assistant", "2026-01-01T00:10:30Z", "Late synthetic message inside the learned interval.")
        self.rows.append(late)
        self._write_source(self.rows)
        ingest_file(self.conn, "pi", self.source, self.redactor, project="p")
        self.conn.commit()

        self.assertEqual(self._server().call("memory_origin", {"knowledge_id": "knowledge"}),
                         {"error": "出所の形式は未対応"})
        self.assertEqual(self.conn.execute("SELECT status FROM memory_entries WHERE memory_id='knowledge'").fetchone()[0], "published")
        jobs = self.conn.execute("SELECT start_seq,end_seq,state,result FROM chat_learn_jobs ORDER BY job_id").fetchall()
        self.assertTrue(all(row[2] == "invalidated" for row in jobs))
        self.assertTrue(all(row[0] < 0 and row[0] == row[1] for row in jobs))
        self.assertTrue(all(json.loads(row[3])["reason"] == "resequence_noncontiguous" for row in jobs))
        self.assertFalse(self.conn.execute(
            "SELECT 1 FROM chat_learn_jobs WHERE log_id=? AND start_seq=0 AND end_seq=2 AND state='completed'",
            (self.log_id,)).fetchone())
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM fold_queue WHERE log_id=?", (self.log_id,)).fetchone()[0], 0)
        self.rows.append(("late2", "late", "assistant", "2026-01-01T00:04:00Z", "Another late synthetic message."))
        self._write_source(self.rows)
        ingest_file(self.conn, "pi", self.source, self.redactor, project="p")
        self.conn.commit()
        self.assertEqual(self.conn.execute("SELECT state FROM chat_learn_jobs").fetchone()[0], "invalidated")

    def test_resequence_failure_rolls_back_messages_origins_jobs_and_fold_queue(self):
        self._publish_synthetic_knowledge([(1, 2)], [(1, 2, "completed")])
        self.conn.execute("INSERT INTO fold_queue(log_id,level,node_index,priority) VALUES (?,1,0,3)", (self.log_id,))
        self.conn.execute("CREATE TRIGGER fail_job_rebase BEFORE UPDATE ON chat_learn_jobs BEGIN SELECT RAISE(ABORT,'synthetic rollback'); END")
        self.conn.commit()
        before = [tuple(row) for row in self.conn.execute(
            "SELECT seq,source_uid FROM messages WHERE log_id=? ORDER BY seq", (self.log_id,))]
        late = ("late", "a2", "user", "2026-01-01T00:05:00Z", "Late synthetic rollback trigger.")
        self.rows.append(late)
        self._write_source(self.rows)
        with self.assertRaisesRegex(sqlite3.IntegrityError, "synthetic rollback"):
            ingest_file(self.conn, "pi", self.source, self.redactor, project="p")
        after = [tuple(row) for row in self.conn.execute(
            "SELECT seq,source_uid FROM messages WHERE log_id=? ORDER BY seq", (self.log_id,))]
        self.assertEqual(after, before)
        self.assertEqual([tuple(row) for row in self.conn.execute(
            "SELECT log_id,start_seq,end_seq FROM chat_knowledge_origins")], [(self.log_id,1,2)])
        self.assertEqual([tuple(row) for row in self.conn.execute(
            "SELECT start_seq,end_seq,state FROM chat_learn_jobs")], [(1,2,"completed")])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM fold_queue").fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
