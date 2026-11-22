from __future__ import annotations

import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import unittest
from pathlib import Path

import helpers
from scripts import mac_triage_trusted_launcher as launcher


class TrustedLauncherTest(helpers.CompanionCase):
    def setUp(self):
        super().setUp()
        if sys.platform != "darwin" or not shutil.which("sandbox-exec"):
            self.skipTest("requires macOS sandbox-exec")
        self.init({"fixture-project": [helpers.PROJECT_A]})
        self.stage_codex("codex_fix_after_error.jsonl")
        self.ok("run")
        self.source = self.home / "companion.sqlite3"
        self.config = self.home / "config.toml"

    def test_wal_backup_triage_and_source_unchanged(self):
        writer = sqlite3.connect(self.source)
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("CREATE TABLE wal_marker (value TEXT)")
        writer.execute("INSERT INTO wal_marker VALUES ('committed synthetic WAL')")
        writer.commit()
        before = writer.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        self.assertGreater(Path(str(self.source) + "-wal").stat().st_size, 32)
        out = self.root / "new-output"
        out.mkdir()
        self.assertIn("suppressed", launcher.run(out))
        snapshot = sqlite3.connect(out / "triage.sqlite3")
        self.assertEqual(snapshot.execute("SELECT value FROM wal_marker").fetchone()[0], "committed synthetic WAL")
        self.assertGreater(snapshot.execute("SELECT COUNT(*) FROM events").fetchone()[0], 0)
        self.assertEqual(writer.execute("SELECT COUNT(*) FROM events").fetchone()[0], before)
        writer.close(); snapshot.close()

    def test_fixed_profile_denies_outside_read_write_and_network(self):
        out = self.root / "out"
        out.mkdir()
        secret = self.root / "secret"
        secret.write_text("synthetic secret")
        profile = self.root / "fixed.sb"
        # Policy inputs for path-boundary probes are internal synthetic files only.
        synthetic = out / "synthetic.sqlite3"
        synthetic.touch()
        config = out / "synthetic.toml"
        config.write_text("synthetic")
        profile.write_text(launcher._profile(synthetic, config, out))
        sandbox = shutil.which("sandbox-exec")
        py = str(Path(sys.executable).resolve())
        env = {"PATH": "/usr/bin:/bin", "HOME": str(out), "TMPDIR": str(out), "PYTHONDONTWRITEBYTECODE": "1"}
        def probe(code, *args):
            return subprocess.run([sandbox, "-f", str(profile), py, "-B", "-S", "-c", code, *args],
                                  env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
        self.assertNotEqual(probe("from pathlib import Path; Path(__import__('sys').argv[1]).read_text()", str(secret)).returncode, 0)
        self.assertNotEqual(probe("from pathlib import Path; Path(__import__('sys').argv[1]).write_text('x')", str(secret)).returncode, 0)
        listener = socket.socket(); listener.bind(("127.0.0.1", 0)); listener.listen(2); listener.settimeout(3)
        port = listener.getsockname()[1]
        received = []
        def accept():
            try:
                conn, _ = listener.accept()
                with conn: received.append(conn.recv(1))
            except OSError: pass
        t = threading.Thread(target=accept); t.start()
        allow = self.root / "allow.sb"
        allow.write_text(launcher._profile(synthetic, config, out).replace("(deny network*)", "(allow network*)"))
        control = subprocess.run([sandbox, "-f", str(allow), py, "-B", "-S", "-c",
                                  "import socket,sys;s=socket.create_connection(('127.0.0.1',int(sys.argv[1])));s.sendall(b'x');s.close()", str(port)],
                                 env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        t.join(4)
        self.assertEqual(control.returncode, 0); self.assertEqual(received, [b"x"])
        denied = probe("import socket,sys;s=socket.socket();s.settimeout(1)\ntry:s.connect(('127.0.0.1',int(sys.argv[1])))\nexcept OSError:sys.exit(0)\nelse:sys.exit(4)", str(port))
        listener.close()
        self.assertEqual(denied.returncode, 0)

    def test_timeout_and_occupied_output_fail_closed(self):
        out = self.root / "timeout-output"; out.mkdir()
        with self.assertRaisesRegex(RuntimeError, "failed closed"):
            launcher.run(out, timeout=0.000001)
        marker = out / "keep"; marker.write_text("synthetic")
        with self.assertRaises(ValueError): launcher.run(out)
        self.assertEqual(marker.read_text(), "synthetic")

    def test_profile_paths_reject_injection_characters(self):
        for value in ('/tmp/line\nbreak', '/tmp/quote"inject', '/tmp/back\\slash', '/tmp/semi;rule'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                launcher._quote(Path(value))

    def test_caller_cannot_select_an_arbitrary_database(self):
        import inspect
        self.assertEqual(tuple(inspect.signature(launcher.run).parameters), ("output", "timeout"))
        arbitrary = self.root / "owner-data.sqlite3"
        arbitrary.write_bytes(b"must remain untouched")
        self.assertEqual(arbitrary.read_bytes(), b"must remain untouched")


if __name__ == "__main__":
    unittest.main()
