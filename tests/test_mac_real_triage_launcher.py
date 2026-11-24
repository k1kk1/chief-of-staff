from __future__ import annotations

import hashlib
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import unittest
from pathlib import Path

import helpers
from scripts import mac_real_triage_launcher as launcher


class MacRealTriageLauncherTest(helpers.CompanionCase):
    def setUp(self):
        super().setUp()
        self.init({"fixture-project": [helpers.PROJECT_A]})
        self.stage_codex("codex_fix_after_error.jsonl")
        self.ok("run")
        self.source = self.home / "companion.sqlite3"
        self.config = self.home / "config.toml"

    def test_backup_busy_lock_deadline_is_fail_closed_and_source_unchanged(self):
        import sqlite3

        sandbox = shutil.which("sandbox-exec")
        py = str(Path(sys.executable).resolve())
        script_dir = str(Path(launcher.__file__).resolve().parent)
        child_code = (
            "import sys\nfrom pathlib import Path\n"
            "sys.path.insert(0,sys.argv[1])\n"
            "from mac_real_triage_launcher import _child,_backup_with_deadline,TriageStageError\n"
            "def bounded_backup(origin,destination):\n"
            "    _backup_with_deadline(origin,destination,timeout=0.5)\n"
            "try:\n"
            "    _child(Path(sys.argv[2]),Path(sys.argv[3]),Path(sys.argv[4]),_backup_fn=bounded_backup)\n"
            "except TriageStageError as exc:\n"
            "    sys.exit(exc.exit_code)\n")

        # On macOS, reading a SQLite-locked file in the lock-owning process can
        # release its process-scoped POSIX locks; fingerprint from a helper process.
        def fingerprints(paths):
            code = ("import hashlib,pathlib,sys; "
                    "print('\\n'.join(p.name+'='+hashlib.sha256(p.read_bytes()).hexdigest() "
                    "for p in map(pathlib.Path,sys.argv[1:])))")
            result = subprocess.run([sys.executable, "-c", code, *(str(path) for path in paths)],
                                    check=True, capture_output=True, text=True, timeout=5)
            return result.stdout

        def run_locked_backup(source_path, output_dir):
            output_dir.mkdir(mode=0o700)
            profile = self.root / (output_dir.name + ".sb")
            profile.write_text(launcher._profile(source_path.resolve(), self.config.resolve(), output_dir))
            command = [sandbox, "-f", str(profile), py, "-B", "-S", "-c", child_code,
                       script_dir, str(source_path.resolve()), str(self.config.resolve()), str(output_dir)]
            started = time.monotonic()
            result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, timeout=5)
            return result.returncode, time.monotonic() - started

        source = self.root / "rollback-locked-source.sqlite3"
        writer = sqlite3.connect(source)
        writer.execute("CREATE TABLE item (value INTEGER NOT NULL)")
        writer.execute("INSERT INTO item VALUES (1)")
        writer.commit()
        writer.execute("BEGIN EXCLUSIVE")
        writer.execute("UPDATE item SET value=2")
        journal = Path(str(source) + "-journal")
        try:
            self.assertTrue(journal.exists(), "rollback-journal lock fixture must be active")
            source_files = (source, journal)
            before = fingerprints(source_files)
            rc, elapsed = run_locked_backup(source, self.root / "locked-source-output")
            self.assertEqual(rc, launcher._BACKUP_DEADLINE_EXIT_CODE)
            self.assertLess(elapsed, 2.0, "progress deadline must interrupt repeated SQLITE_BUSY")
            self.assertEqual(launcher._read_backup_status(self.root / "locked-source-output"), "BUSY")
            error = launcher._child_error(rc, self.root / "locked-source-output")
            self.assertEqual(error.backup_status, "BUSY")
            diagnostic = error.backup_diagnostic
            assert diagnostic is not None
            # A single BUSY callback can arrive after the deadline; repetition
            # is observable only if SQLite invokes the callback again.
            self.assertIn(diagnostic.progress, ("UNKNOWN", "REPEATED"))
            for bucket in (diagnostic.first_remaining, diagnostic.first_total,
                           diagnostic.last_remaining, diagnostic.last_total):
                self.assertIn(bucket, launcher._BACKUP_PAGE_BUCKET_ENUM)
            marker_tokens = (self.root / "locked-source-output" / ".backup-status").read_text(
                encoding="ascii").splitlines()
            self.assertEqual(len(marker_tokens), 6)
            self.assertEqual(marker_tokens, [diagnostic.status, diagnostic.progress,
                                             diagnostic.first_remaining, diagnostic.first_total,
                                             diagnostic.last_remaining, diagnostic.last_total])
            self.assertNotRegex("\n".join(marker_tokens), r"\d")
            self.assertNotRegex(str(error), r"\d")
            self.assertNotIn(str(source), str(error))
            self.assertEqual(fingerprints(source_files), before)
        finally:
            writer.rollback()
            writer.close()

        destination_dir = self.root / "locked-destination-output"
        destination_dir.mkdir(mode=0o700)
        destination_db = destination_dir / "triage.sqlite3"
        destination_writer = sqlite3.connect(destination_db)
        destination_writer.execute("CREATE TABLE held (value INTEGER)")
        destination_writer.execute("INSERT INTO held VALUES (1)")
        destination_writer.commit()
        destination_writer.execute("BEGIN EXCLUSIVE")
        destination_writer.execute("UPDATE held SET value=2")
        destination_journal = Path(str(destination_db) + "-journal")
        try:
            dest_files = (destination_db, destination_journal)
            dest_before = fingerprints(dest_files)
            # Existing output is normally refused by the public launcher; exercise the
            # sandbox child directly to isolate SQLite's destination lock behavior.
            profile = self.root / "locked-destination.sb"
            profile.write_text(launcher._profile(self.source.resolve(), self.config.resolve(), destination_dir))
            dest_command = [sandbox, "-f", str(profile), py, "-B", "-S", "-c", child_code,
                            script_dir, str(self.source.resolve()), str(self.config.resolve()), str(destination_dir)]
            started = time.monotonic()
            result = subprocess.run(dest_command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, timeout=5)
            self.assertEqual(result.returncode, launcher._STAGE_CODES["backup"])
            self.assertLess(time.monotonic() - started, 2.0)
            self.assertFalse((destination_dir / ".backup-status").exists(),
                             "an immediate lock failure is not reported as a deadline status")
            self.assertEqual(fingerprints(dest_files), dest_before)
        finally:
            destination_writer.rollback()
            destination_writer.close()

    def test_backup_status_is_fixed_enum_and_unknown_for_untrusted_marker(self):
        import sqlite3

        self.assertEqual(launcher._sqlite_backup_status(sqlite3.SQLITE_BUSY), "BUSY")
        self.assertEqual(launcher._sqlite_backup_status(sqlite3.SQLITE_LOCKED | 0x100), "LOCKED")
        self.assertEqual(launcher._sqlite_backup_status(sqlite3.SQLITE_READONLY), "READONLY")
        self.assertEqual(launcher._sqlite_backup_status(sqlite3.SQLITE_IOERR), "IOERR")
        self.assertEqual(launcher._sqlite_backup_status(sqlite3.SQLITE_OK), "PROGRESS")
        self.assertEqual(launcher._sqlite_backup_status(sqlite3.SQLITE_DONE), "DONE")
        self.assertEqual(launcher._sqlite_backup_status(999), "UNKNOWN")
        self.assertEqual(launcher._sqlite_backup_status(None), "UNKNOWN")

        advancing = launcher._BackupProgress()
        advancing.observe(sqlite3.SQLITE_OK, 4096, 4096)
        advancing.observe(sqlite3.SQLITE_OK, 512, 4096)
        advancing.observe(sqlite3.SQLITE_DONE, 0, 4096)
        advanced = advancing.diagnostic()
        self.assertEqual((advanced.status, advanced.progress), ("DONE", "ADVANCED"))
        self.assertEqual((advanced.first_remaining, advanced.first_total,
                          advanced.last_remaining, advanced.last_total),
                         ("MEDIUM", "MEDIUM", "ZERO", "MEDIUM"))
        repeated = launcher._BackupProgress()
        repeated.observe(sqlite3.SQLITE_BUSY, 128, 512)
        repeated.observe(sqlite3.SQLITE_BUSY, 128, 512)
        self.assertEqual(repeated.diagnostic().progress, "REPEATED")
        mixed = launcher._BackupProgress()
        mixed.observe(sqlite3.SQLITE_OK, 256, 512)
        mixed.observe(sqlite3.SQLITE_OK, 128, 512)
        mixed.observe(sqlite3.SQLITE_BUSY, 128, 512)
        self.assertEqual(mixed.diagnostic().progress, "MIXED")
        restarted = launcher._BackupProgress()
        restarted.observe(sqlite3.SQLITE_BUSY, 128, 512)
        restarted.observe(sqlite3.SQLITE_BUSY, 256, 512)
        self.assertEqual(restarted.diagnostic().progress, "INCREASED")
        self.assertEqual(launcher._BackupProgress().diagnostic().progress, "UNKNOWN")

        output = self.root / "fixed-backup-status"
        output.mkdir()
        marker = output / ".backup-status"
        marker.write_text("SQLITE_BUSY /Users/private/secret.db 5", encoding="ascii")
        error = launcher._child_error(launcher._BACKUP_DEADLINE_EXIT_CODE, output)
        self.assertEqual(error.stage, "backup")
        self.assertTrue(error.timed_out)
        self.assertEqual(error.backup_status, "UNKNOWN")
        self.assertNotIn("SQLITE_BUSY", str(error))
        self.assertNotIn("/Users/private", str(error))

    @unittest.skipUnless(sys.platform == "darwin" and shutil.which("sandbox-exec"),
                         "requires macOS sandbox-exec; synthetic backup diagnostic only")
    def test_parent_maps_fixed_backup_deadline_status(self):
        from unittest.mock import patch

        output = self.root / "backup-deadline-output"
        def fake_child(_command, _env, _timeout, database_dir):
            launcher._write_backup_status(database_dir, "BUSY")
            return launcher._BACKUP_DEADLINE_EXIT_CODE

        with patch.object(launcher, "_run_child_process", side_effect=fake_child):
            with self.assertRaises(launcher.TriageStageError) as caught:
                launcher.run(self.source, self.config, output)
        self.assertEqual(caught.exception.stage, "backup")
        self.assertTrue(caught.exception.timed_out)
        self.assertEqual(caught.exception.backup_status, "BUSY")
        self.assertIn("sqlite_status=BUSY", str(caught.exception))
        self.assertNotIn(str(self.source), str(caught.exception))
        self.assertFalse((output / "triage" / ".backup-status").exists())

    @unittest.skipUnless(sys.platform == "darwin" and shutil.which("sandbox-exec"),
                         "requires macOS sandbox-exec; synthetic WAL DB only")
    def test_wal_backup_works_with_readonly_source_directory_and_sidecars(self):
        import sqlite3

        source_dir = self.root / "readonly-source-dir"
        source_dir.mkdir(mode=0o700)
        source = source_dir / "synthetic.sqlite3"
        original = sqlite3.connect(f"file:{self.source.resolve()}?mode=ro", uri=True)
        copy = sqlite3.connect(source)
        original.backup(copy)
        copy.close()
        original.close()
        writer = sqlite3.connect(source)
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("CREATE TABLE wal_probe (value TEXT NOT NULL)")
        writer.execute("INSERT INTO wal_probe VALUES ('synthetic WAL content')")
        writer.commit()
        sidecars = tuple(Path(str(source) + suffix) for suffix in ("-wal", "-shm"))
        self.assertTrue(all(path.is_file() for path in sidecars))
        paths = (source, *sidecars)
        before = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in paths}
        try:
            for path in paths:
                path.chmod(0o444)
            source_dir.chmod(0o555)
            output = self.root / "readonly-wal-output"
            launcher.run(source, self.config, output)
            after = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in paths}
            self.assertEqual(after, before)
            result = sqlite3.connect(output / "triage" / "triage.sqlite3")
            self.assertEqual(result.execute("SELECT value FROM wal_probe").fetchone()[0],
                             "synthetic WAL content")
            result.close()
        finally:
            source_dir.chmod(0o755)
            for path in paths:
                path.chmod(0o600)
            writer.close()

    @unittest.skipUnless(sys.platform == "darwin" and shutil.which("sandbox-exec"),
                         "requires macOS sandbox-exec; synthetic WAL DB only")
    def test_missing_wal_shm_fails_closed_without_writing_source_sidecars(self):
        import sqlite3
        import shutil as file_shutil

        build_dir = self.root / "wal-build"
        build_dir.mkdir()
        build_source = build_dir / "source.sqlite3"
        original = sqlite3.connect(f"file:{self.source.resolve()}?mode=ro", uri=True)
        copy = sqlite3.connect(build_source)
        original.backup(copy)
        copy.close()
        original.close()
        writer = sqlite3.connect(build_source)
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("CREATE TABLE marker (value TEXT NOT NULL)")
        writer.execute("INSERT INTO marker VALUES ('synthetic WAL without shm')")
        writer.commit()

        readonly_dir = self.root / "wal-no-shm-readonly"
        readonly_dir.mkdir(mode=0o700)
        source = readonly_dir / "copy.sqlite3"
        wal = Path(str(source) + "-wal")
        shm = Path(str(source) + "-shm")
        file_shutil.copyfile(build_source, source)
        file_shutil.copyfile(Path(str(build_source) + "-wal"), wal)
        writer.close()
        self.assertFalse(shm.exists())
        before = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in (source, wal)}
        try:
            source.chmod(0o444)
            wal.chmod(0o444)
            readonly_dir.chmod(0o555)
            out = self.root / "wal-no-shm-output"
            with self.assertRaises(launcher.TriageStageError) as caught:
                launcher.run(source, self.config, out)
            self.assertEqual(caught.exception.stage, "backup")
            self.assertFalse(shm.exists(), "sandboxed backup must not create a sidecar beside source")
            self.assertEqual({path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                              for path in (source, wal)}, before)
        finally:
            readonly_dir.chmod(0o755)
            source.chmod(0o600)
            wal.chmod(0o600)

        # Safe staging alternative: let SQLite initialize shm only on this
        # synthetic private copy, then make the entire source tree read-only.
        staging_conn = sqlite3.connect(source)
        try:
            staging_conn.execute("SELECT value FROM marker").fetchall()
            self.assertTrue(shm.is_file())
            staged_files = (source, wal, shm)
            staged_before = {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                             for path in staged_files}
            for path in staged_files:
                path.chmod(0o444)
            readonly_dir.chmod(0o555)
            staged_output = self.root / "wal-staged-output"
            launcher.run(source, self.config, staged_output)
            self.assertEqual({path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                              for path in staged_files}, staged_before)
        finally:
            readonly_dir.chmod(0o755)
            for path in (source, wal, shm):
                if path.exists():
                    path.chmod(0o600)
            staging_conn.close()

    @unittest.skipUnless(sys.platform == "darwin" and shutil.which("sandbox-exec"),
                         "requires macOS sandbox-exec; synthetic sidecar fixture only")
    def test_empty_wal_nonempty_shm_without_open_handles_backs_up_readonly(self):
        import sqlite3
        import shutil as file_shutil

        build_dir = self.root / "empty-wal-build"
        build_dir.mkdir(mode=0o700)
        build_db = build_dir / "seed.sqlite3"
        original = sqlite3.connect(f"file:{self.source.resolve()}?mode=ro", uri=True)
        seed = sqlite3.connect(build_db)
        original.backup(seed)
        seed.close()
        original.close()
        builder = sqlite3.connect(build_db)
        builder.execute("PRAGMA journal_mode=WAL")
        builder.execute("CREATE TABLE marker (value TEXT NOT NULL)")
        builder.execute("INSERT INTO marker VALUES ('metadata-only synthetic fixture')")
        builder.commit()
        checkpoint = builder.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        self.assertEqual(checkpoint[0], 0)
        self.assertTrue(Path(str(build_db) + "-wal").is_file())
        self.assertEqual(Path(str(build_db) + "-wal").stat().st_size, 0)
        self.assertGreater(Path(str(build_db) + "-shm").stat().st_size, 0)

        source_dir = self.root / "empty-wal-source"
        source_dir.mkdir(mode=0o700)
        source = source_dir / "isolated.sqlite3"
        wal = Path(str(source) + "-wal")
        shm = Path(str(source) + "-shm")
        for src, dst in ((build_db, source), (Path(str(build_db) + "-wal"), wal),
                         (Path(str(build_db) + "-shm"), shm)):
            file_shutil.copyfile(src, dst)
        builder.close()
        # No connection has opened source/wal/shm since copying; this models OPEN=NO.
        self.assertEqual(wal.stat().st_size, 0)
        self.assertGreater(shm.stat().st_size, 0)
        files = (source, wal, shm)
        before = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in files}
        try:
            for path in files:
                path.chmod(0o444)
            source_dir.chmod(0o555)
            output = self.root / "empty-wal-output"
            launcher.run(source, self.config, output)
            self.assertEqual({path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                              for path in files}, before)
            result = sqlite3.connect(output / "triage" / "triage.sqlite3")
            self.assertEqual(result.execute("SELECT value FROM marker").fetchone()[0],
                             "metadata-only synthetic fixture")
            result.close()
        finally:
            source_dir.chmod(0o755)
            for path in files:
                path.chmod(0o600)

    @unittest.skipUnless(sys.platform == "darwin" and shutil.which("sandbox-exec"),
                         "requires macOS sandbox-exec; synthetic large DB only")
    def test_large_empty_wal_backup_progress_advances_in_readonly_sandbox(self):
        import sqlite3
        import shutil as file_shutil

        build_dir = self.root / "large-wal-build"
        build_dir.mkdir(mode=0o700)
        build_db = build_dir / "seed.sqlite3"
        original = sqlite3.connect(f"file:{self.source.resolve()}?mode=ro", uri=True)
        seed = sqlite3.connect(build_db)
        original.backup(seed)
        seed.close()
        original.close()
        builder = sqlite3.connect(build_db)
        builder.execute("PRAGMA journal_mode=WAL")
        builder.execute("CREATE TABLE payloads (payload BLOB NOT NULL)")
        builder.executemany("INSERT INTO payloads VALUES (zeroblob(4096))", [()] * 512)
        builder.commit()
        self.assertGreaterEqual(builder.execute("PRAGMA page_count").fetchone()[0], 256)
        checkpoint = builder.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        self.assertEqual(checkpoint[0], 0)
        build_wal = Path(str(build_db) + "-wal")
        build_shm = Path(str(build_db) + "-shm")
        self.assertTrue(build_wal.is_file())
        self.assertEqual(build_wal.stat().st_size, 0)
        self.assertGreater(build_shm.stat().st_size, 0)

        source_dir = self.root / "large-wal-source"
        source_dir.mkdir(mode=0o700)
        source = source_dir / "isolated.sqlite3"
        wal, shm = Path(str(source) + "-wal"), Path(str(source) + "-shm")
        for src, dst in ((build_db, source), (build_wal, wal), (build_shm, shm)):
            file_shutil.copyfile(src, dst)
        builder.close()
        # The copied source is not opened before the sandbox child; its sidecars are static.
        files = (source, wal, shm)
        self.assertEqual(wal.stat().st_size, 0)
        self.assertGreater(shm.stat().st_size, 0)
        before = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in files}
        identity = {path.name: (path.stat().st_dev, path.stat().st_ino) for path in files}
        try:
            for path in files:
                path.chmod(0o444)
            source_dir.chmod(0o555)

            # First prove the production deadline-enabled launcher completes.
            production_output = self.root / "large-wal-production-output"
            launcher.run(source, self.config, production_output)
            production_db = sqlite3.connect(production_output / "triage" / "triage.sqlite3")
            self.assertEqual(production_db.execute("SELECT count(*) FROM payloads").fetchone()[0], 512)
            production_db.close()

            # Then observe the same SQLite backup callback under the same fixed Seatbelt
            # profile, persisting only enum tokens and coarse buckets for this test.
            sandbox = shutil.which("sandbox-exec")
            py = str(Path(sys.executable).resolve())
            script_dir = str(Path(launcher.__file__).resolve().parent)
            probe_output = self.root / "large-wal-probe-output"
            probe_db_dir = probe_output / "triage"
            probe_output.mkdir(mode=0o700)
            probe_db_dir.mkdir(mode=0o700)
            profile = self.root / "large-wal-probe.sb"
            profile_text = launcher._profile(source.resolve(), self.config.resolve(), probe_db_dir)
            self.assertIn("(deny network*)", profile_text)
            profile.write_text(profile_text, encoding="ascii")
            child_code = (
                "import sys\nfrom pathlib import Path\n"
                "sys.path.insert(0,sys.argv[1])\n"
                "from mac_real_triage_launcher import _child,_backup_with_deadline,_write_backup_diagnostic,TriageStageError\n"
                "def probe(origin,destination):\n"
                "    latest=[]\n"
                "    def observe(diagnostic): latest[:] = [diagnostic]\n"
                "    _backup_with_deadline(origin,destination,timeout=3,_progress_observer=observe)\n"
                "    if latest: _write_backup_diagnostic(Path(sys.argv[4]),latest[-1])\n"
                "try:\n"
                "    _child(Path(sys.argv[2]),Path(sys.argv[3]),Path(sys.argv[4]),_backup_fn=probe)\n"
                "except TriageStageError as exc:\n"
                "    sys.exit(exc.exit_code)\n")
            command = [sandbox, "-f", str(profile), py, "-B", "-S", "-c", child_code,
                       script_dir, str(source), str(self.config.resolve()), str(probe_db_dir)]
            env = {"PATH": "/usr/bin:/bin", "HOME": str(probe_output),
                   "TMPDIR": str(probe_output), "PYTHONDONTWRITEBYTECODE": "1"}
            self.assertEqual(launcher._run_child_process(command, env, 10, probe_db_dir), 0)
            diagnostic = launcher._read_backup_diagnostic(probe_db_dir)
            self.assertEqual(diagnostic.status, "DONE")
            self.assertEqual(diagnostic.progress, "ADVANCED")
            self.assertEqual(diagnostic.first_total, "MEDIUM")
            self.assertEqual(diagnostic.last_remaining, "ZERO")
            self.assertEqual(diagnostic.last_total, "MEDIUM")
            after = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in files}
            self.assertEqual(after, before)
            self.assertEqual({path.name: (path.stat().st_dev, path.stat().st_ino) for path in files}, identity)
        finally:
            source_dir.chmod(0o755)
            for path in files:
                path.chmod(0o600)

    def test_paths_are_narrow_and_profile_input_rejects_injection(self):
        out = self.root / "out"
        out.mkdir()
        db_dir = out / "triage"
        db_dir.mkdir()
        profile = launcher._profile(self.source, self.config, db_dir)
        self.assertIn("(deny network*)", profile)
        self.assertIn(launcher._quoted(self.source), profile)
        self.assertIn("-wal", profile)
        self.assertIn(f"(allow file-write* (subpath {launcher._quoted(db_dir)}))", profile)
        self.assertNotIn(f"(allow file-write* (subpath {launcher._quoted(out)}))", profile)
        self.assertNotIn("(allow file-read* (subpath " + str(self.source.parent), profile)
        for path in (Path('/tmp/a\\nb'), Path('/tmp/a"b'), Path('/tmp/a;b')):
            with self.subTest(path=path), self.assertRaises(ValueError):
                launcher._quoted(path)

    def test_child_failures_use_fixed_stage_codes_without_input_details(self):
        import sqlite3

        def invoke(stage, source, config, triage_fn=None, secrets=()):
            out = self.root / ("stage-output-" + stage)
            out.mkdir()
            with self.assertRaises(launcher.TriageStageError) as caught:
                launcher._child(source, config, out, _triage_fn=triage_fn)
            error = caught.exception
            self.assertEqual(error.stage, stage)
            self.assertEqual(error.exit_code, launcher._STAGE_CODES[stage])
            text = str(error) + repr(error)
            for secret in secrets:
                self.assertNotIn(str(secret), text)
            self.assertIn("stage=" + stage, str(error))

        missing = self.root / "secret-path-source-open.sqlite3"
        invoke("source-open", missing, self.config, secrets=(missing,))

        invalid_db = self.root / "secret-payload-backup.sqlite3"
        invalid_db.write_text("UNIQUE-SYNTHETIC-PAYLOAD-42", encoding="utf-8")
        invoke("backup", invalid_db, self.config, secrets=(invalid_db, "UNIQUE-SYNTHETIC-PAYLOAD-42"))

        bad_config = self.root / "secret-path-config.toml"
        bad_config.write_text('invalid = "UNIQUE-CONFIG-PAYLOAD-87', encoding="utf-8")
        invoke("config", self.source, bad_config, secrets=(bad_config, "UNIQUE-CONFIG-PAYLOAD-87"))

        empty_db = self.root / "empty-synthetic.sqlite3"
        sqlite3.connect(empty_db).close()
        invoke("triage", empty_db, self.config, secrets=(empty_db,))

        def fail_at_commit(conn, _projects):
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("CREATE TABLE synthetic_parent (id INTEGER PRIMARY KEY)")
            conn.execute("CREATE TABLE synthetic_child (parent_id INTEGER, FOREIGN KEY(parent_id) "
                         "REFERENCES synthetic_parent(id) DEFERRABLE INITIALLY DEFERRED)")
            conn.execute("BEGIN")
            conn.execute("INSERT INTO synthetic_child VALUES (999)")
            conn.execute("COMMIT")

        invoke("commit", self.source, self.config, triage_fn=fail_at_commit,
               secrets=(self.source, self.config))

        for code, name in launcher._CODE_STAGES.items():
            self.assertEqual(launcher.TriageStageError(name).exit_code, code)
        unknown_marker_dir = self.root / "unknown-marker"
        unknown_marker_dir.mkdir()
        (unknown_marker_dir / ".stage").write_text("UNIQUE-SYNTHETIC-SECRET-PAYLOAD\\n", encoding="ascii")
        self.assertEqual(launcher._read_stage(unknown_marker_dir), "unknown")

    @unittest.skipUnless(sys.platform == "darwin" and shutil.which("sandbox-exec"),
                         "requires macOS launcher; child process is mocked")
    def test_parent_maps_fixed_exit_code_without_details(self):
        out = self.root / "parent-code-output"
        mock_process = unittest.mock.Mock(return_value=launcher._STAGE_CODES["backup"])
        with unittest.mock.patch.object(launcher, "_run_child_process", mock_process):
            with self.assertRaises(launcher.TriageStageError) as parent_error:
                launcher.run(self.source, self.config, out)
        mock_process.assert_called_once()
        self.assertEqual(mock_process.call_args.args[0][0], shutil.which("sandbox-exec"))
        self.assertEqual(parent_error.exception.stage, "backup")
        self.assertNotIn(str(self.source), str(parent_error.exception))

    @unittest.skipUnless(sys.platform == "darwin" and shutil.which("sandbox-exec"),
                         "requires macOS sandbox-exec; synthetic DB only")
    def test_parent_receives_only_fixed_child_stage_code(self):
        bad_source = self.root / "private-path-marker-not-for-output.sqlite3"
        bad_source.write_text("PRIVATE-SYNTHETIC-CONTENTS-NOT-FOR-OUTPUT", encoding="utf-8")
        out = self.root / "stage-transport-output"
        with self.assertRaises(launcher.TriageStageError) as caught:
            launcher.run(bad_source, self.config, out)
        self.assertEqual(caught.exception.stage, "backup")
        diagnostic = str(caught.exception)
        self.assertNotIn(str(bad_source), diagnostic)
        self.assertNotIn("PRIVATE-SYNTHETIC-CONTENTS-NOT-FOR-OUTPUT", diagnostic)

    @unittest.skipUnless(sys.platform == "darwin" and shutil.which("sandbox-exec"),
                         "requires macOS sandbox-exec; synthetic DB only")
    def test_sandbox_backup_and_triage_stalls_report_heartbeat_and_terminate(self):
        import sqlite3
        source_path = self.root / "isolated-synthetic-stall-source.sqlite3"
        sqlite3.connect(source_path).close()
        source_sidecars = tuple(Path(str(source_path) + suffix)
                                for suffix in ("-wal", "-shm", "-journal"))
        before = {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                  for path in (source_path, *source_sidecars) if path.exists()}
        sandbox = shutil.which("sandbox-exec")
        py = str(Path(sys.executable).resolve())
        script_dir = str(Path(launcher.__file__).resolve().parent)
        source = str(source_path.resolve())
        config = str(self.config.resolve())
        for stage in ("backup", "triage"):
            with self.subTest(stage=stage):
                out = self.root / ("stall-" + stage)
                out.mkdir(mode=0o700)
                child_dir = out / "triage"
                child_dir.mkdir(mode=0o700)
                profile = self.root / ("stall-" + stage + ".sb")
                profile.write_text(launcher._profile(Path(source), Path(config), child_dir))
                child_code = (
                    "import sys,time\nfrom pathlib import Path\n"
                    "sys.path.insert(0,sys.argv[1])\n"
                    "from mac_real_triage_launcher import _child\n"
                    "def stall(*args,**kwargs): time.sleep(60)\n"
                    "hooks={'_backup_fn':stall} if sys.argv[5]=='backup' else {'_triage_fn':stall}\n"
                    "_child(Path(sys.argv[2]),Path(sys.argv[3]),Path(sys.argv[4]),**hooks)\n")
                proc = subprocess.Popen(
                    [sandbox, "-f", str(profile), py, "-B", "-S", "-c", child_code,
                     script_dir, source, config, str(child_dir), stage],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    start_new_session=True)
                marker = child_dir / ".stage"
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    if launcher._read_stage(child_dir) == stage:
                        break
                    if proc.poll() is not None:
                        self.fail(f"synthetic {stage} stall child exited before heartbeat")
                    time.sleep(0.01)
                else:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait(timeout=10)
                    self.fail(f"synthetic {stage} heartbeat timed out")
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(timeout=10)
                self.assertLess(proc.returncode, 0)
                self.assertEqual(launcher._read_stage(child_dir), stage)
                after = {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                         for path in (source_path, *source_sidecars) if path.exists()}
                self.assertEqual(after, before)
                launcher._clear_stage(child_dir)

    @unittest.skipUnless(sys.platform == "darwin" and shutil.which("sandbox-exec"),
                         "requires macOS sandbox-exec; synthetic DB only")
    def test_parent_timeout_reports_only_allowlisted_last_stage(self):
        for stage in ("backup", "triage"):
            with self.subTest(stage=stage):
                out = self.root / ("parent-timeout-" + stage)

                def timeout(_command, _env, _timeout, output):
                    launcher._write_stage(output, stage)
                    raise launcher.TriageStageError(stage, timed_out=True)

                with unittest.mock.patch.object(launcher, "_run_child_process", side_effect=timeout):
                    with self.assertRaises(launcher.TriageStageError) as caught:
                        launcher.run(self.source, self.config, out, timeout=0.2)
                self.assertTrue(caught.exception.timed_out)
                self.assertEqual(caught.exception.stage, stage)
                self.assertEqual(str(caught.exception), f"sandbox child timed out at stage={stage}")
                self.assertFalse((out / "triage" / ".stage").exists())
        too_long = self.root / "too-long-timeout"
        with self.assertRaises(ValueError):
            launcher.run(self.source, self.config, too_long, timeout=launcher._MAX_CHILD_TIMEOUT + 1)
        self.assertFalse(too_long.exists())

    @unittest.skipUnless(sys.platform == "darwin" and shutil.which("sandbox-exec"),
                         "requires macOS sandbox-exec; synthetic DB only")
    def test_launcher_timeout_kills_child_and_grandchild_process_group(self):
        out = self.root / "process-tree-timeout"
        fake_sandbox = self.root / "synthetic-sandbox-exec"
        real_sandbox = shutil.which("sandbox-exec")
        tree_code = (
            "from pathlib import Path; import os,subprocess,sys,time; "
            "out=Path(sys.argv[1]); (out/'.stage').write_text('triage\\n'); "
            "grand=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']); "
            "(out/'.pids').write_text(f'{os.getpid()} {grand.pid}\\n'); time.sleep(60)"
        )
        fake_sandbox.write_text(
            f"#!{Path(sys.executable).resolve()}\nimport os,sys\n"
            f"code={tree_code!r}\n"
            f"os.execv({real_sandbox!r}, [{real_sandbox!r}, '-f', sys.argv[2], sys.argv[3], "
            "'-B', '-S', '-c', code, sys.argv[-1]])\n",
            encoding="utf-8")
        fake_sandbox.chmod(0o700)
        before = hashlib.sha256(self.source.read_bytes()).hexdigest()
        with unittest.mock.patch.object(launcher.shutil, "which", return_value=str(fake_sandbox)):
            with self.assertRaises(launcher.TriageStageError) as caught:
                launcher.run(self.source, self.config, out, timeout=2)
        self.assertTrue(caught.exception.timed_out)
        self.assertEqual(caught.exception.stage, "triage")
        pids_file = out / "triage" / ".pids"
        self.assertTrue(pids_file.is_file(), "both synthetic processes must start before timeout")
        pids = [int(pid) for pid in pids_file.read_text(encoding="ascii").split()]
        self.assertEqual(len(pids), 2)

        def running(pid):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return False
            status = subprocess.run(["/bin/ps", "-o", "stat=", "-p", str(pid)],
                                    capture_output=True, text=True, timeout=2).stdout.strip()
            return bool(status and not status.startswith("Z"))

        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and any(running(pid) for pid in pids):
            time.sleep(0.05)
        self.assertFalse(any(running(pid) for pid in pids), "child/group descendant survived timeout")
        self.assertFalse((out / "triage" / ".stage").exists())
        self.assertEqual(hashlib.sha256(self.source.read_bytes()).hexdigest(), before)

    def test_public_cli_rejects_direct_child_invocation(self):
        out = self.root / "direct-child-output"
        result = subprocess.run([sys.executable, str(Path(launcher.__file__).resolve()), "--child",
                                 str(self.source), str(self.config), str(out)],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
        self.assertEqual(result.returncode, 2)
        self.assertFalse(out.exists())

    def test_reject_existing_output_and_symlink_inputs(self):
        out = self.root / "occupied"
        out.mkdir()
        marker = out / "keep"
        marker.write_text("synthetic")
        with self.assertRaises(FileExistsError):
            launcher.run(self.source, self.config, out)
        self.assertEqual(marker.read_text(), "synthetic")
        link = self.root / "source-link"
        link.symlink_to(self.source)
        with self.assertRaises(ValueError):
            launcher.run(link, self.config, self.root / "never-created")
        self.assertFalse((self.root / "never-created").exists())

    @unittest.skipUnless(sys.platform == "darwin" and shutil.which("sandbox-exec"),
                         "requires macOS sandbox-exec; synthetic DB only")
    def test_synthetic_wal_copy_and_triage(self):
        import sqlite3
        writer = sqlite3.connect(self.source)
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("CREATE TABLE marker (value TEXT)")
        writer.execute("INSERT INTO marker VALUES ('synthetic WAL')")
        writer.commit()
        sidecars = tuple(Path(str(self.source) + suffix) for suffix in ("-wal", "-shm", "-journal"))
        before = {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                  for path in (self.source, *sidecars) if path.exists()}
        out = self.root / "fresh-output"
        launcher.run(self.source, self.config, out)
        db_path = out / "triage" / "triage.sqlite3"
        copy = sqlite3.connect(db_path)
        self.assertEqual(copy.execute("SELECT value FROM marker").fetchone()[0], "synthetic WAL")
        self.assertGreater(copy.execute("SELECT COUNT(*) FROM digests").fetchone()[0], 0)
        copy.close()
        after = {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                 for path in (self.source, *sidecars) if path.exists()}
        self.assertEqual(after, before)
        writer.close()
        self.assertEqual([p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()],
                         ["triage/triage.sqlite3"])

    @unittest.skipUnless(sys.platform == "darwin" and shutil.which("sandbox-exec"),
                         "requires macOS sandbox-exec; synthetic probes only")
    def test_fixed_sandbox_denies_outside_io_and_localhost(self):
        out = self.root / "probe-out"
        out.mkdir()
        synthetic = out / "source.sqlite3"
        synthetic.touch()
        config = out / "config.toml"
        config.write_text("synthetic")
        outside = self.root / "outside"
        outside.write_text("synthetic secret")
        parent_sentinel = out / "synthetic-parent-sentinel"
        parent_sentinel.write_text("must stay unchanged")
        parent_sentinel_before = hashlib.sha256(parent_sentinel.read_bytes()).hexdigest()
        db_dir = out / "triage"
        db_dir.mkdir()
        policy = self.root / "policy.sb"
        policy.write_text(launcher._profile(synthetic, config, db_dir))
        sandbox, py = shutil.which("sandbox-exec"), str(Path(sys.executable).resolve())
        env = {"PATH": "/usr/bin:/bin", "HOME": str(out), "TMPDIR": str(out), "PYTHONDONTWRITEBYTECODE": "1"}
        def probe(code, *args, policy_path=policy):
            return subprocess.run([sandbox, "-f", str(policy_path), py, "-B", "-S", "-c", code, *args],
                                  env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        write_code = "from pathlib import Path; Path(__import__('sys').argv[1]).write_text('synthetic')"
        nested_file = db_dir / "write-control"
        self.assertEqual(probe(write_code, str(nested_file)).returncode, 0)
        nested_file.unlink()
        literal_policy = self.root / "literal-parent.sb"
        literal_text = launcher._profile(synthetic, config, db_dir)
        for path in {db_dir, db_dir.resolve()}:
            literal_text = literal_text.replace(
                f"(allow file-write* (subpath {launcher._quoted(path)}))\n", "")
        for path in {out, out.resolve()}:
            literal_text += f"(allow file-write* (literal {launcher._quoted(path)}))\n"
        literal_policy.write_text(literal_text)
        self.assertNotEqual(probe(write_code, str(nested_file), policy_path=literal_policy).returncode, 0)
        self.assertFalse(nested_file.exists())
        self.assertNotEqual(probe("from pathlib import Path; Path(__import__('sys').argv[1]).read_text()", str(outside)).returncode, 0)
        self.assertNotEqual(probe("from pathlib import Path; Path(__import__('sys').argv[1]).write_text('x')", str(outside)).returncode, 0)
        self.assertNotEqual(probe(write_code, str(parent_sentinel)).returncode, 0)
        self.assertEqual(parent_sentinel.read_text(), "must stay unchanged")
        self.assertEqual(hashlib.sha256(parent_sentinel.read_bytes()).hexdigest(), parent_sentinel_before)
        listener = socket.socket(); listener.bind(("127.0.0.1", 0)); listener.listen(1)
        port = listener.getsockname()[1]
        denied = probe("import socket,sys;s=socket.socket();s.settimeout(1)\ntry:s.connect(('127.0.0.1',int(sys.argv[1])))\nexcept OSError:sys.exit(0)\nelse:sys.exit(1)", str(port))
        self.assertEqual(denied.returncode, 0)
        allow_policy = self.root / "control.sb"
        allow_policy.write_text(launcher._profile(synthetic, config, db_dir).replace("(deny network*)", "(allow network*)"))
        code = "import socket,sys;s=socket.create_connection(('127.0.0.1',int(sys.argv[1])));s.sendall(b'x');s.close()"
        accepted = []
        import threading
        def accept_once():
            conn, _ = listener.accept()
            with conn:
                accepted.append(conn.recv(1))
        thread = threading.Thread(target=accept_once, daemon=True)
        thread.start()
        control = subprocess.run([sandbox, "-f", str(allow_policy), py, "-B", "-S", "-c", code, str(port)],
                                 env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        thread.join(3); listener.close()
        self.assertEqual(control.returncode, 0)
        self.assertEqual(accepted, [b'x'])


if __name__ == "__main__":
    unittest.main()
