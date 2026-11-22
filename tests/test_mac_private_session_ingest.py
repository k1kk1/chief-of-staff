"""Synthetic-only checks for the private sandbox ingest wrapper; never reads real logs."""
import contextlib
import io
import os
import shutil
import socket
import subprocess
import sys
import threading
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import mac_private_session_ingest as ingest


class MacPrivateSessionIngestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.source = self.root / "synthetic.jsonl"
        fixture = Path(__file__).parent / "fixtures" / "codex_basic.jsonl"
        shutil.copyfile(fixture, self.source)

    def tearDown(self):
        self.tmp.cleanup()

    def test_profile_grants_one_input_denies_network_and_limits_write(self):
        out = self.root / "dedicated"
        out.mkdir()
        profile = ingest._profile(self.source, out)
        self.assertIn(f'(allow file-read* (literal "{self.source.resolve()}"))', profile)
        self.assertNotIn(f'(allow file-read* (subpath "{self.root.resolve()}"))', profile)
        self.assertIn(f'(allow file-write* (subpath "{out.resolve()}"))', profile)
        self.assertNotIn(f'(allow file-read* (subpath "{Path(sys.prefix).resolve()}"))', profile)
        self.assertIn('(deny network*)', profile)
        self.assertNotIn('(allow network*)', profile)

    def test_existing_or_nonempty_output_is_preserved(self):
        out = self.root / "dedicated"
        out.mkdir()
        sentinel = out / "existing.sqlite"
        sentinel.write_bytes(b"preserve")
        with self.assertRaisesRegex(ValueError, "empty dedicated"):
            ingest.ingest_private(self.source, sentinel)
        self.assertEqual(sentinel.read_bytes(), b"preserve")

    def test_non_macos_fails_closed_before_source_access(self):
        with patch.object(ingest.sys, "platform", "linux"), patch.object(ingest.Path, "resolve", side_effect=AssertionError("read")):
            with self.assertRaisesRegex(RuntimeError, "unavailable"):
                ingest.ingest_private(self.source, self.root / "db" / "data.sqlite")

    def test_sandbox_unavailable_fails_closed(self):
        with patch.object(ingest, "_sandbox_exec", side_effect=RuntimeError("unavailable")):
            with self.assertRaisesRegex(RuntimeError, "unavailable"):
                ingest.ingest_private(self.source, self.root / "db" / "data.sqlite")

    def test_rejects_source_and_output_symlinks(self):
        link = self.root / "source-link.jsonl"
        link.symlink_to(self.source)
        with patch.object(ingest, "_sandbox_exec", return_value="sandbox-exec"):
            with self.assertRaisesRegex(ValueError, "input symlinks"):
                ingest.ingest_private(link, self.root / "new" / "db")
        output = self.root / "real-output"
        output.mkdir()
        output_link = self.root / "output-link"
        output_link.symlink_to(output, target_is_directory=True)
        with patch.object(ingest, "_sandbox_exec", return_value="sandbox-exec"):
            with self.assertRaisesRegex(ValueError, "output directory symlinks"):
                ingest.ingest_private(self.source, output_link / "db")

    def test_error_output_suppresses_private_exception_details(self):
        secret = "synthetic-private-error-payload"
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), patch.object(ingest, "ingest_private", side_effect=RuntimeError(secret)), \
             patch.object(sys, "argv", ["private-ingest", str(self.source), str(self.root / "db" / "out")]):
            self.assertEqual(ingest.main(), 1)
        self.assertNotIn(secret, stderr.getvalue())
        self.assertNotIn(str(self.source), stderr.getvalue())

    def test_competing_database_creation_is_not_overwritten_or_deleted(self):
        output = self.root / "dedicated"
        output.mkdir()
        database = output / "isolated.sqlite3"
        sentinel = b"synthetic competing writer"

        def competitor(*args, **kwargs):
            database.write_bytes(sentinel)
            return subprocess.CompletedProcess(args[0], 1, "secret stdout", "secret stderr")

        with patch.object(ingest, "_sandbox_exec", return_value="sandbox-exec"), \
             patch.object(ingest.subprocess, "run", side_effect=competitor):
            with self.assertRaisesRegex(RuntimeError, "details suppressed"):
                ingest.ingest_private(self.source, database)
        self.assertEqual(database.read_bytes(), sentinel)

    @unittest.skipUnless(sys.platform == "darwin", "macOS sandbox integration")
    def test_synthetic_ingest_and_sandbox_controls(self):
        before = self.source.read_bytes()
        output = self.root / "dedicated"
        output.mkdir()
        db = output / "isolated.sqlite3"
        self.assertIn("completed", ingest.ingest_private(self.source, db))
        self.assertTrue(db.is_file())
        self.assertEqual(self.source.read_bytes(), before)
        saved_db = db.read_bytes()
        with self.assertRaisesRegex(ValueError, "empty dedicated"):
            ingest.ingest_private(self.source, db)
        self.assertEqual(db.read_bytes(), saved_db)

        mixed = self.root / "mixed.jsonl"
        mixed.write_text('{"type":"session_meta","payload":{"id":"one"}}\n'
                         '{"type":"session_meta","payload":{"id":"two"}}\n')
        mixed_out = self.root / "mixed-out"
        mixed_out.mkdir()
        with self.assertRaisesRegex(RuntimeError, "exit=1"):
            ingest.ingest_private(mixed, mixed_out / "db")
        self.assertFalse((mixed_out / "db").exists())

        sandbox = ingest._sandbox_exec()
        profile = self.root / "probe.sb"
        outside = self.root / "outside.txt"
        profile.write_text(ingest._profile(self.source, output))
        env = {"PATH": __import__("os").environ.get("PATH", ""), "HOME": str(output),
               "TMPDIR": str(output), "PYTHONDONTWRITEBYTECODE": "1"}
        code = "from pathlib import Path; Path(%r).write_text('x')" % str(outside)
        probe = subprocess.run([sandbox, "-f", str(profile), str(Path(sys.executable).resolve()), "-B", "-c", code],
                               capture_output=True, env=env, timeout=10)
        self.assertNotEqual(probe.returncode, 0)
        self.assertFalse(outside.exists())
        sibling = self.root / "other-private.jsonl"
        sibling.write_text("synthetic sibling must remain unreadable")
        read_profile = self.root / "read-probe.sb"
        read_profile.write_text(ingest._profile(self.source, output))
        read_code = "from pathlib import Path; Path(%r).read_bytes()" % str(sibling.resolve())
        denied_read = subprocess.run([sandbox, "-f", str(read_profile), str(Path(sys.executable).resolve()), "-B", "-c", read_code],
                                     capture_output=True, env=env, timeout=10)
        self.assertNotEqual(denied_read.returncode, 0)

        # A synthetic secret beneath the actual interpreter prefix must not be readable.
        with tempfile.TemporaryDirectory(prefix="sandbox-prefix-secret-", dir=sys.prefix) as secret_dir:
            secret = Path(secret_dir) / "synthetic-secret.txt"
            secret.write_text("synthetic sys.prefix secret")
            secret_code = "from pathlib import Path; Path(%r).read_bytes()" % str(secret)
            denied_prefix = subprocess.run([sandbox, "-f", str(profile), str(Path(sys.executable).resolve()), "-B", "-c", secret_code],
                                           capture_output=True, env=env, timeout=10)
            self.assertNotEqual(denied_prefix.returncode, 0)

        listener = socket.socket()
        listener.bind(("127.0.0.1", 0)); listener.listen(2); listener.settimeout(3)
        port = listener.getsockname()[1]
        accepted = []
        def accept_one():
            try:
                conn, _ = listener.accept()
                with conn: accepted.append(conn.recv(1))
            except OSError:
                pass
        code = "import socket,sys; s=socket.create_connection(('127.0.0.1',int(sys.argv[1])),timeout=2); s.sendall(b'x')"
        host_thread = threading.Thread(target=accept_one, daemon=True); host_thread.start()
        host = subprocess.run([sys.executable, "-B", "-c", code, str(port)], capture_output=True, timeout=4)
        host_thread.join(3)
        self.assertEqual((host.returncode, accepted), (0, [b"x"]))
        allow_profile = self.root / "allow.sb"
        allow_profile.write_text(ingest._profile(self.source, output).replace("(deny network*)", "(allow network*)"))
        allow_thread = threading.Thread(target=accept_one, daemon=True); allow_thread.start()
        allowed = subprocess.run([sandbox, "-f", str(allow_profile), str(Path(sys.executable).resolve()), "-B", "-c", code, str(port)],
                                 capture_output=True, env=env, timeout=8)
        allow_thread.join(3)
        self.assertEqual((allowed.returncode, accepted), (0, [b"x", b"x"]))
        deny_thread = threading.Thread(target=accept_one, daemon=True); deny_thread.start()
        blocked = subprocess.run([sandbox, "-f", str(profile), str(Path(sys.executable).resolve()), "-B", "-S", "-c", code, str(port)],
                                 capture_output=True, env=env, timeout=8)
        deny_thread.join(3)
        listener.close()
        self.assertNotEqual(blocked.returncode, 0)
        self.assertEqual(accepted, [b"x", b"x"])
        self.assertEqual(db.read_bytes(), saved_db)


if __name__ == "__main__":
    unittest.main()
