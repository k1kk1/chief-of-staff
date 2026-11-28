import json
import tempfile
import unittest
from pathlib import Path

from cos_memory.conversation import pi_jsonl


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
        rows, offset, fp = pi_jsonl.read(str(self.path), 0, None)
        self.assertEqual([(r[0], r[1], r[2], r[4]) for r in rows], [
            ("session-synthetic", "u1", "user", "question"),
            ("session-synthetic", "a1", "assistant", "answer"),
            ("session-synthetic", "u2", "user", "branch one"),
            ("session-synthetic", "u3", "user", "branch two")])
        self.assertEqual(offset, self.path.stat().st_size)
        rows_again, _, _ = pi_jsonl.read(str(self.path), offset, fp)
        self.assertEqual(rows_again, [])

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


if __name__ == "__main__":
    unittest.main()
