"""Tests for the synthetic-only macOS sandbox trial."""
import sys
import unittest
from unittest.mock import patch

from scripts import mac_sandbox_trial


class MacSandboxTrialTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "darwin", "sandbox-exec is macOS-only")
    def test_synthetic_ingest_and_os_enforced_denials(self):
        result = mac_sandbox_trial.run_trial()
        self.assertIn("live localhost unsandboxed and allow-network controls connected", result)
        self.assertIn("deny-network localhost connection blocked", result)
        self.assertIn("outside write denied", result)
        self.assertIn("isolated DB present", result)

    @unittest.skipIf(sys.platform == "darwin", "non-macOS behavior")
    def test_non_macos_fails_closed(self):
        with self.assertRaisesRegex(RuntimeError, "requires Darwin"):
            mac_sandbox_trial.run_trial()

    @unittest.skipUnless(sys.platform == "darwin", "sandbox-exec is macOS-only")
    def test_missing_sandbox_fails_closed(self):
        with patch.object(mac_sandbox_trial, "_sandbox_exec", side_effect=RuntimeError("unavailable")):
            with self.assertRaisesRegex(RuntimeError, "unavailable"):
                mac_sandbox_trial.run_trial()


if __name__ == "__main__":
    unittest.main()
