import json
import tempfile
import unittest
from pathlib import Path

from cos_memory.conversation import ingest, pi_jsonl
from cos_memory.config import load_config
from cos_memory.normalize.redact import Redactor
from helpers import CompanionCase


def record(value):
    return (json.dumps(value, separators=(",", ":")) + "\n").encode()


class PiJsonlReaderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "synthetic.jsonl"
        self.header = {"type": "session", "version": 3, "id": "session-synthetic", "timestamp": "2025-01-01T00:00:00.000Z", "cwd": "/synthetic"}

    def entry(self, uid, parent, role, content, ts):
        return {"type": "message", "id": uid, "parentId": parent, "timestamp": ts,
                "message": {"role": role, "content": content, "timestamp": 1735689600000}}

    def test_reads_header_branches_string_and_text_blocks_deduplicating_entry_ids(self):
        lines = [record(self.header),
                 record(self.entry("u1", None, "user", "question", "2025-01-01T00:00:01Z")),
                 record(self.entry("a1", "u1", "assistant", [{"type": "text", "text": "answer"}, {"type": "image", "data": "ignored"}], "2025-01-01T00:00:02Z")),
                 record(self.entry("u2", "a1", "user", "branch one", "2025-01-01T00:00:03Z")),
                 record(self.entry("u3", "a1", "user", "branch two", "2025-01-01T00:00:04Z")),
                 record(self.entry("u2", "a1", "user", "duplicate", "2025-01-01T00:00:03Z"))]
        self.path.write_bytes(b"".join(lines))
        rows, offset, fp = pi_jsonl.read(str(self.path), 0, None, leaf_id="u2")
        self.assertEqual([(r[0], r[1], r[2], r[4]) for r in rows], [
            ("session-synthetic", "u1", "user", "question"),
            ("session-synthetic", "a1", "assistant", "answer"),
            ("session-synthetic", "u2", "user", "branch one")])
        self.assertEqual(offset, self.path.stat().st_size)
        rows_again, _, _ = pi_jsonl.read(str(self.path), offset, fp, leaf_id="u2")
        self.assertEqual(rows_again, [])

    def test_ambiguous_active_leaf_requires_explicit_leaf_and_rejects_invalid_leaf(self):
        self.path.write_bytes(record(self.header) + record(self.entry("root", None, "user", "common", "2025-01-01T00:00:01Z")) +
                              record(self.entry("left", "root", "assistant", "left branch", "2025-01-01T00:00:02Z")) +
                              record(self.entry("right", "root", "assistant", "right branch", "2025-01-01T00:00:03Z")))
        with self.assertRaisesRegex(pi_jsonl.PiSessionFormatError, "multiple branch leaves"):
            pi_jsonl.read(str(self.path), 0, None)
        with self.assertRaisesRegex(pi_jsonl.PiSessionFormatError, "current leaf"):
            pi_jsonl.read(str(self.path), 0, None, leaf_id="root")
        rows, _, _ = pi_jsonl.read(str(self.path), 0, None, leaf_id="left")
        self.assertEqual([row[1] for row in rows], ["root", "left"])

    def test_partial_line_is_retried_and_incremental_rows_keep_session_id(self):
        first = record(self.header) + record(self.entry("u1", None, "user", "hello", "2025-01-01T00:00:01Z"))
        partial = record(self.entry("a1", "u1", "assistant", "in progress", "2025-01-01T00:00:02Z"))[:-1]
        self.path.write_bytes(first + partial)
        rows, offset, fp = pi_jsonl.read(str(self.path), 0, None)
        self.assertEqual([r[1] for r in rows], ["u1"])
        self.assertEqual(offset, len(first))
        with self.path.open("ab") as stream:
            stream.write(b"\n")
        rows, new_offset, _ = pi_jsonl.read(str(self.path), offset, fp)
        self.assertEqual([(r[0], r[1], r[4]) for r in rows], [("session-synthetic", "a1", "in progress")])
        self.assertEqual(new_offset, self.path.stat().st_size)

    def test_unknown_or_invalid_header_does_not_yield_messages(self):
        self.path.write_bytes(record({"type": "message", "id": "u1", "parentId": None, "message": {"role": "user", "content": "x"}}))
        self.assertEqual(pi_jsonl.read(str(self.path), 0, None)[0], [])


class PiJsonlIngestTests(CompanionCase):
    def setUp(self):
        super().setUp()
        self.init()
        self.cfg = load_config(self.home / "config.toml")
        self.redactor = Redactor(b"synthetic-redaction-key-32bytes!!")
        self.path = self.root / "pi.jsonl"
        self.header = {"type": "session", "version": 3, "id": "pi-synthetic", "timestamp": "2025-01-01T00:00:00Z", "cwd": "/synthetic"}
        self.path.write_bytes(record(self.header))

    def append(self, uid, role, content, parent=None):
        value = {"type": "message", "id": uid, "parentId": parent, "timestamp": f"2025-01-01T00:00:0{len(self.items()) + 1}Z",
                 "message": {"role": role, "content": content, "timestamp": 1735689600000}}
        with self.path.open("ab") as stream:
            stream.write(record(value))

    def items(self, conv_id="main"):
        return self.db().execute("SELECT * FROM ct_items WHERE conv_id=? ORDER BY seq", (conv_id,)).fetchall()

    def test_increments_via_temporary_watermark_and_reingest_is_idempotent(self):
        self.append("u1", "user", "first")
        first = ingest.ingest_pi_jsonl(self.db(), self.cfg, self.redactor, self.path)
        self.assertEqual(first.new, 1)
        watermark = self.q("SELECT source_key,kind FROM ct_sources")
        self.assertEqual(len(watermark), 1)
        self.assertEqual(watermark[0]["kind"], "hermes")  # schema 9 legacy allowed category
        self.append("a1", "assistant", [{"type": "text", "text": "second"} ], "u1")
        second = ingest.ingest_pi_jsonl(self.db(), self.cfg, self.redactor, self.path)
        self.assertEqual(second.new, 1)
        self.assertEqual([r["message_uid"] for r in self.items()], ["u1", "a1"])
        repeat = ingest.ingest_pi_jsonl(self.db(), self.cfg, self.redactor, self.path)
        self.assertEqual((repeat.new, repeat.duplicates), (0, 0))
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM ct_watermarks"), 1)
        self.assertEqual(self.scalar("SELECT last_rowid FROM ct_watermarks"), self.path.stat().st_size)

    def test_same_inode_rewrite_rewinds_then_deduplicates_old_ids(self):
        self.append("u1", "user", "first")
        initial = ingest.ingest_pi_jsonl(self.db(), self.cfg, self.redactor, self.path)
        self.assertEqual(initial.new, 1)
        old_inode = self.path.stat().st_ino
        rewritten = record(self.header) + record({"type": "message", "id": "u1", "parentId": None, "timestamp": "2025-01-01T00:00:01Z",
                     "message": {"role": "user", "content": "first but edited", "timestamp": 1735689600000}}) + record({
                     "type": "message", "id": "u2", "parentId": "u1", "timestamp": "2025-01-01T00:00:02Z",
                     "message": {"role": "assistant", "content": "new suffix", "timestamp": 1735689601000}})
        self.path.write_bytes(rewritten)
        self.assertEqual(self.path.stat().st_ino, old_inode)
        report = ingest.ingest_pi_jsonl(self.db(), self.cfg, self.redactor, self.path)
        self.assertEqual((report.new, report.duplicates), (1, 1))
        self.assertEqual([row["message_uid"] for row in self.items()], ["u1", "u2"])

    def test_partial_line_waits_for_completion_then_ingests_once(self):
        partial = record({"type": "message", "id": "u1", "parentId": None, "timestamp": "2025-01-01T00:00:01Z",
                          "message": {"role": "user", "content": "partial", "timestamp": 1735689600000}})[:-1]
        with self.path.open("ab") as stream:
            stream.write(partial)
        before = ingest.ingest_pi_jsonl(self.db(), self.cfg, self.redactor, self.path)
        self.assertEqual(before.new, 0)
        offset = self.scalar("SELECT last_rowid FROM ct_watermarks")
        self.assertEqual(offset, len(record(self.header)))
        with self.path.open("ab") as stream:
            stream.write(b"\n")
        after = ingest.ingest_pi_jsonl(self.db(), self.cfg, self.redactor, self.path)
        self.assertEqual(after.new, 1)
        self.assertEqual(self.items()[0]["message_uid"], "u1")

    def test_cli_pi_session_is_explicit_single_file_incremental_and_conversation_scoped(self):
        self.append("u1", "user", "only this session")
        first = self.ok("ct", "ingest", "--pi-session", str(self.path), "--conversation", "cos-orchestrator:global")
        self.assertIn("new=1", first)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM ct_items WHERE conv_id='cos-orchestrator:global'"), 1)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM ct_items WHERE conv_id='main'"), 0)
        repeated = self.ok("ct", "ingest", "--pi-session", str(self.path), "--conversation", "cos-orchestrator:global")
        self.assertIn("new=0", repeated)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM ct_sources"), 1)

    def test_cli_requires_branch_leaf_and_rejects_irreversible_branch_switch(self):
        fork = record(self.header) + record({"type": "message", "id": "root", "parentId": None, "timestamp": "2025-01-01T00:00:01Z",
                 "message": {"role": "user", "content": "common", "timestamp": 1735689600000}}) + record({
                 "type": "message", "id": "left", "parentId": "root", "timestamp": "2025-01-01T00:00:02Z",
                 "message": {"role": "assistant", "content": "left", "timestamp": 1735689601000}}) + record({
                 "type": "message", "id": "right", "parentId": "root", "timestamp": "2025-01-01T00:00:03Z",
                 "message": {"role": "assistant", "content": "right", "timestamp": 1735689602000}})
        self.path.write_bytes(fork)
        code, _, err = self.cli("ct", "ingest", "--pi-session", str(self.path))
        self.assertEqual(code, 2)
        self.assertIn("multiple branch leaves", err)
        chosen = self.ok("ct", "ingest", "--pi-session", str(self.path), "--pi-leaf", "left")
        self.assertIn("new=2", chosen)
        code, _, err = self.cli("ct", "ingest", "--pi-session", str(self.path), "--pi-leaf", "right")
        self.assertEqual(code, 2)
        self.assertIn("differs from already imported history", err)
        with self.assertRaisesRegex(pi_jsonl.PiSessionFormatError, "differs from already imported history"):
            ingest.ingest_pi_jsonl(self.db(), self.cfg, self.redactor, self.path, leaf_id="right", full=True)
        self.assertEqual([row["message_uid"] for row in self.items()], ["root", "left"])

    def test_cli_invalid_pi_path_errors_and_legacy_entry_keeps_old_behavior(self):
        code, _, err = self.cli("ct", "ingest", "--pi-session", str(self.root / "missing.jsonl"))
        self.assertEqual(code, 1)
        self.assertIn("Pi session path", err)
        old = self.ok("ct", "ingest")
        self.assertIn("入力元が未設定", old)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM ct_sources"), 0)

    def test_main_remains_valid_and_conversation_ids_are_separate(self):
        self.append("u1", "user", "main line")
        ingest.ingest_pi_jsonl(self.db(), self.cfg, self.redactor, self.path, conv_id="main")
        other = self.root / "other.jsonl"
        other.write_bytes(record({**self.header, "id": "other-session"}) + record({
            "type": "message", "id": "u1", "parentId": None, "timestamp": "2025-01-01T00:00:02Z",
            "message": {"role": "user", "content": "other line", "timestamp": 1735689601000}}))
        ingest.ingest_pi_jsonl(self.db(), self.cfg, self.redactor, other, conv_id="cos-orchestrator:global")
        self.assertEqual([r["conv_id"] for r in self.q("SELECT conv_id FROM ct_items ORDER BY conv_id")], ["cos-orchestrator:global", "main"])
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM ct_conversations WHERE conv_id='main'"), 1)


if __name__ == "__main__":
    unittest.main()
