import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import scripts.mac_single_session_trial as trial
from scripts.mac_single_session_trial import ingest_one


class MacSingleSessionTrialTests(unittest.TestCase):
    def test_only_explicit_fixture_is_ingested_into_new_database(self):
        root = Path(__file__).resolve().parent.parent
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            selected = root / "tests/fixtures/codex_basic.jsonl"
            unrelated = tmp / "unrelated.jsonl"
            shutil.copyfile(root / "tests/fixtures/codex_chitchat.jsonl", unrelated)
            before = {p: p.read_bytes() for p in (selected, unrelated)}
            db = tmp / "fresh.sqlite"
            report = ingest_one(selected, db)
            self.assertGreater(report.events, 0)
            self.assertEqual({p: p.read_bytes() for p in before}, before)
            self.assertTrue(db.exists())
            import sqlite3
            conn = sqlite3.connect(db)
            try:
                paths = [r[0] for r in conn.execute("SELECT path FROM log_sources")]
                self.assertEqual(paths, [str(selected.resolve())])
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM events").fetchone()[0], report.events)
            finally:
                conn.close()

    def test_arbitrary_input_path_is_refused_before_database_creation(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "synthetic.jsonl"
            source.write_bytes(b'{"type":"session_meta","payload":{"id":"only"}}\n')
            db = Path(tmp) / "fresh.sqlite"
            with self.assertRaisesRegex(ValueError, "only the bundled synthetic"):
                ingest_one(source, db)
            self.assertFalse(db.exists())

    def test_session_meta_must_appear_exactly_once_with_one_present_id(self):
        from scripts.mac_single_session_trial import _single_session_id
        record = lambda ident: (f'{{"type":"session_meta","payload":{{"id":{ident}}}}}\n').encode()
        self.assertEqual(_single_session_id(record('"one"')), "one")
        mixed_reference = record('"one"') + b'{"type":"token_usage_record","payload":{"session_id":"two"}}\n'
        for data in (b'{"type":"response_item"}\n', record('"one"') + record('"two"'),
                     b'{"type":"session_meta","payload":{}}\n', mixed_reference):
            with self.subTest(data=data), self.assertRaises(ValueError):
                _single_session_id(data)

    def test_replacing_source_after_validation_does_not_change_ingested_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source = (tmp / "fixture.jsonl").resolve()
            approved = Path(__file__).resolve().parent.parent / "tests/fixtures/codex_basic.jsonl"
            original = approved.read_bytes()
            source.write_bytes(original)
            db = tmp / "fresh.sqlite"
            real_ingest = trial.ingest_source
            observed = {}

            def replace_original(conn, cfg, redactor, row, **kwargs):
                source.write_bytes(b"replaced\\n")
                observed["snapshot"] = Path(row["path"]).read_bytes()
                return real_ingest(conn, cfg, redactor, row, **kwargs)

            with (mock.patch.object(trial, "_FIXTURE", source),
                  mock.patch.object(trial, "ingest_source", side_effect=replace_original)):
                report = ingest_one(source, db)
            self.assertGreater(report.events, 0)
            self.assertEqual(observed["snapshot"], original)
            self.assertEqual(source.read_bytes(), b"replaced\\n")

    def test_database_appearing_at_exclusive_create_is_never_modified(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source = Path(__file__).resolve().parent.parent / "tests/fixtures/codex_basic.jsonl"
            db = tmp / "raced.sqlite"
            real_open = trial.os.open

            def race_create(path, flags, mode=0o777):
                if Path(path) == db:
                    db.write_bytes(b"raced-in-existing-database")
                return real_open(path, flags, mode)

            with mock.patch.object(trial.os, "open", side_effect=race_create):
                with self.assertRaises(FileExistsError):
                    ingest_one(source, db)
            self.assertEqual(db.read_bytes(), b"raced-in-existing-database")

    def test_existing_database_is_refused_without_modification(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source = Path(__file__).resolve().parent.parent / "tests/fixtures/codex_basic.jsonl"
            db = tmp / "already.sqlite"
            db.write_bytes(b"preserve")
            with self.assertRaises(FileExistsError):
                ingest_one(source, db)
            self.assertEqual(db.read_bytes(), b"preserve")


if __name__ == "__main__":
    unittest.main()
