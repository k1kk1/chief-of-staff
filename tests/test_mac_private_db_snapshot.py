from __future__ import annotations

import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import mac_private_db_snapshot as snapshot


@unittest.skipUnless(sys.platform == "darwin", "macOS Seatbelt required; this check must run on Mac")
class PrivateSnapshotTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / "root"
        self.root.mkdir(mode=0o700)
        os.chmod(self.root, 0o700)
        self.source = self.base / "source.sqlite3"
        self.db = sqlite3.connect(self.source)
        self.assertEqual(self.db.execute("PRAGMA journal_mode=WAL").fetchone()[0].lower(), "wal")
        self.db.execute("CREATE TABLE records (value TEXT)")
        self.db.execute("INSERT INTO records VALUES ('synthetic-wal-value')")
        self.db.commit()
        self.assertTrue(Path(str(self.source) + "-wal").exists())

    def tearDown(self):
        self.db.close()

    def test_real_sandbox_wal_snapshot_source_unchanged_and_private_modes(self):
        values = self.db.execute("SELECT value FROM records").fetchall()
        source_files = snapshot._source_files(self.source)
        before = {path: snapshot._fingerprint(path) for path in source_files}
        result = snapshot.create_snapshot(self.source, self.root)
        target = sqlite3.connect(f"file:{result}?mode=ro", uri=True)
        try:
            self.assertEqual(target.execute("SELECT value FROM records").fetchall(), values)
            self.assertEqual(target.execute("PRAGMA integrity_check").fetchone(), ("ok",))
        finally:
            target.close()
        self.assertEqual(result.stat().st_mode & 0o777, 0o600)
        self.assertEqual(result.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual({path: snapshot._fingerprint(path) for path in snapshot._source_files(self.source)}, before)

    def test_sandbox_denies_outside_read_write_and_network_with_allow_controls(self):
        source = self.base / "source.sqlite3"
        private = self.root / "sandbox-output"
        private.mkdir(mode=0o700)
        outside = self.base / "must-not-read"
        outside.write_text("synthetic", encoding="ascii")
        denied_write = self.base / "must-not-create"
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        port = listener.getsockname()[1]
        try:
            # Positive control proves loopback works without Seatbelt.
            control = subprocess.Popen([sys.executable, "-c",
                "import socket,sys; s=socket.create_connection(('127.0.0.1',int(sys.argv[1])),2); s.close()",
                str(port)])
            conn, _ = listener.accept()
            conn.close()
            self.assertEqual(control.wait(timeout=5), 0)
            profile = private / "policy.sb"
            profile.write_text(snapshot._profile(source.resolve(), private), encoding="ascii")
            script = ("import socket,sys\n"
                      "r=w=n=False\n"
                      "try: open(sys.argv[1]).read(); r=True\nexcept OSError: pass\n"
                      "try: open(sys.argv[2],'w').write('bad'); w=True\nexcept OSError: pass\n"
                      "try: socket.create_connection(('127.0.0.1',int(sys.argv[3])),1); n=True\nexcept OSError: pass\n"
                      "open(sys.argv[4],'w').write('allowed')\n"
                      "print('DENIED' if not (r or w or n) else 'ALLOWED')\n")
            run = subprocess.run([snapshot._sandbox(), "-f", str(profile), str(Path(sys.executable).resolve()), "-B", "-S",
                                  "-c", script, str(outside), str(denied_write), str(port), str(private / "allowed")],
                                 capture_output=True, text=True, timeout=15)
            self.assertEqual(run.returncode, 0, "sandbox denial control failed")
            self.assertEqual(run.stdout.strip(), "DENIED")
            self.assertTrue((private / "allowed").is_file())
            self.assertFalse(denied_write.exists())
        finally:
            listener.close()

    def test_existing_path_and_symlinks_refused(self):
        link = self.base / "source-link"
        link.symlink_to(self.source)
        with self.assertRaises(ValueError):
            snapshot.create_snapshot(link, self.root)
        for suffix in ("-wal", "-shm", "-journal"):
            path = Path(str(self.source) + suffix)
            # Keep a real WAL for other tests; test a distinct synthetic source per suffix.
            candidate = self.base / ("candidate" + suffix + ".sqlite3")
            conn = sqlite3.connect(candidate)
            try:
                conn.execute("CREATE TABLE t(x)")
            finally:
                conn.close()
            Path(str(candidate) + suffix).symlink_to(self.source)
            with self.assertRaises(ValueError):
                snapshot._source_files(candidate)
        occupied = self.root / "occupied"
        occupied.mkdir(mode=0o700)
        existing_target = occupied / "snapshot.sqlite3"
        existing_target.write_text("keep", encoding="ascii")
        with self.assertRaises(FileExistsError):
            snapshot._snapshot(self.source, existing_target)
        self.assertEqual(existing_target.read_text(encoding="ascii"), "keep")

    def test_invalid_db_and_failure_partial_artifact_preserved(self):
        invalid = self.base / "invalid.sqlite3"
        invalid.write_bytes(b"synthetic invalid database")
        directory = self.root / "partial"
        directory.mkdir(mode=0o700)
        target = directory / "snapshot.sqlite3"
        with self.assertRaises(sqlite3.DatabaseError):
            snapshot._snapshot(invalid, target)
        self.assertTrue(target.exists())
        contents = target.read_bytes()
        with self.assertRaises(FileExistsError):
            snapshot._snapshot(self.source, target)
        self.assertEqual(target.read_bytes(), contents)

    def test_profile_rejects_path_injection(self):
        with self.assertRaises(ValueError):
            snapshot._quoted(Path("/tmp/bad\n(allow network*)"))

    def test_unsupported_os_fails_closed(self):
        # Separate platform guard from the real-Mac tests above.
        with patch.object(snapshot.sys, "platform", "linux"):
            with self.assertRaises(RuntimeError):
                snapshot._sandbox()
