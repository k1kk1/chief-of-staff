"""Synthetic-only end-to-end tests for the macOS sandbox ingest wrapper."""
import sys
import unittest
from unittest.mock import patch

from scripts import mac_single_sandbox_ingest as sandbox_ingest


class MacSingleSandboxIngestTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "darwin", "sandbox-exec is macOS-only")
    def test_synthetic_ingest_and_os_boundary_controls(self):
        result = sandbox_ingest.run_trial()
        self.assertIn("synthetic single ingest succeeded", result)
        self.assertIn("mixed-session input rejected", result)
        self.assertIn("existing DB preserved", result)
        self.assertIn("outside read/write denied", result)
        self.assertIn("localhost host and allow-network controls succeeded", result)
        self.assertIn("deny-network blocked", result)

    @unittest.skipIf(sys.platform == "darwin", "non-macOS behavior")
    def test_non_macos_fails_closed(self):
        with self.assertRaisesRegex(RuntimeError, "requires Darwin"):
            sandbox_ingest.run_trial()

    @unittest.skipUnless(sys.platform == "darwin", "sandbox-exec is macOS-only")
    def test_missing_sandbox_fails_closed(self):
        with patch.object(sandbox_ingest, "_sandbox_exec", side_effect=RuntimeError("unavailable")):
            with self.assertRaisesRegex(RuntimeError, "unavailable"):
                sandbox_ingest.run_trial()

    @unittest.skipUnless(sys.platform == "darwin", "sandbox-exec is macOS-only")
    def test_fixture_tampering_fails_closed(self):
        with patch.object(sandbox_ingest.hashlib, "sha256") as digest:
            digest.return_value.hexdigest.return_value = "wrong"
            with self.assertRaisesRegex(RuntimeError, "hash mismatch"):
                sandbox_ingest.run_trial()


if __name__ == "__main__":
    unittest.main()
