import contextlib
import io
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scripts import mac_single_session_ingest as ingest


class MacSingleSessionIngestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.source = self.root / "selected.jsonl"
        fixture = Path(__file__).parent / "fixtures" / "codex_basic.jsonl"
        shutil.copyfile(fixture, self.source)

    def tearDown(self):
        self.tmp.cleanup()

    def test_ingests_explicit_snapshot_into_new_database(self):
        before = self.source.read_bytes()
        db = self.root / "isolated.sqlite"
        report = ingest.ingest_one(self.source, db)
        self.assertEqual(report.status, "ok")
        self.assertGreater(report.events, 0)
        self.assertEqual(self.source.read_bytes(), before)
        conn = sqlite3.connect(db)
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM events").fetchone()[0], report.events)
            self.assertEqual(conn.execute("SELECT path FROM log_sources").fetchone()[0], "[private snapshot removed]")
        finally:
            conn.close()

    def test_rejects_mixed_or_missing_session_before_creating_database(self):
        db = self.root / "bad.sqlite"
        for contents in (
            b'{"type":"session_meta","payload":{"id":"one"}}\n{"type":"session_meta","payload":{"id":"two"}}\n',
            b'{"type":"session_meta","payload":{"id":"one"}}\n{"type":"x","payload":{"thread_id":"two"}}\n',
            b'{"type":"x"}\n', b'{broken\n',
        ):
            self.source.write_bytes(contents)
            with self.subTest(contents=contents), self.assertRaises(ValueError):
                ingest.ingest_one(self.source, db)
            self.assertFalse(db.exists())

    def test_refuses_existing_database_without_modification(self):
        db = self.root / "old.sqlite"
        db.write_bytes(b"preserve")
        with self.assertRaises(FileExistsError):
            ingest.ingest_one(self.source, db)
        self.assertEqual(db.read_bytes(), b"preserve")

    def test_detects_source_replacement_during_snapshot(self):
        real_read = ingest.os.read
        replaced = False

        def racing_read(fd, size):
            nonlocal replaced
            chunk = real_read(fd, size)
            if chunk and not replaced:
                replaced = True
                self.source.write_bytes(self.source.read_bytes().replace(b"codex", b"CODEX"))
            return chunk

        with mock.patch.object(ingest.os, "read", racing_read):
            with self.assertRaisesRegex(ValueError, "changed while snapshotting"):
                ingest._snapshot(self.source)

    def test_failed_ingest_never_deletes_replaced_database_or_sidecars(self):
        db = self.root / "raced.sqlite"
        detached = self.root / "detached.sqlite"
        sentinels = {
            db: b"replacement database",
            Path(str(db) + "-wal"): b"replacement wal",
            Path(str(db) + "-shm"): b"replacement shm",
        }

        def replace_paths_then_fail(*args, **kwargs):
            db.replace(detached)
            for path, contents in sentinels.items():
                path.write_bytes(contents)
            raise RuntimeError("synthetic failure")

        with mock.patch.object(ingest, "ingest_source", side_effect=replace_paths_then_fail):
            with self.assertRaisesRegex(RuntimeError, "synthetic failure"):
                ingest.ingest_one(self.source, db)

        for path, contents in sentinels.items():
            with self.subTest(path=path):
                self.assertEqual(path.read_bytes(), contents)
        self.assertTrue(detached.exists())

    def test_failure_output_does_not_include_source_or_payload(self):
        self.source.write_bytes(b"private-secret-payload")
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), mock.patch("sys.argv", ["ingest", str(self.source), str(self.root / "db")]):
            result = ingest.main()
        self.assertEqual(result, 1)
        self.assertNotIn("private-secret-payload", stderr.getvalue())
        self.assertNotIn(str(self.source), stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
