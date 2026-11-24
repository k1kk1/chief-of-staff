import subprocess
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "offline_vm_lifecycle.swift"


class OfflineVMLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.binary = Path(cls.tmp.name) / "lifecycle"
        subprocess.run(["swiftc", "-parse-as-library", str(SCRIPT), "-o", str(cls.binary)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_events(self, *events):
        result = subprocess.run([str(self.binary), *events], check=True, text=True, capture_output=True)
        return result.stdout.splitlines()

    def test_timeout_does_not_stop_pending_start_but_late_success_requests_once(self):
        lines = self.run_events("deadline", "start-success", "stop-success:1", "stopped:1")
        self.assertIn("outcome=start-timeout-unconfirmed-supervising", lines[1])
        self.assertIn("stopRequested=false", lines[1])
        self.assertIn("stopRequested=true", lines[2])
        self.assertIn("stopRequested=true", lines[2])
        self.assertIn("outcome=stopped-confirmed", lines[-1])

    def test_callbacks_and_state_can_arrive_in_reverse_order(self):
        lines = self.run_events("running", "stopped:1", "stop-success:1")
        self.assertNotIn("outcome=stopped-confirmed", lines[2])
        self.assertIn("outcome=stopped-confirmed", lines[3])

    def test_failure_and_missing_confirmation_never_claim_stopped(self):
        self.assertIn("outcome=stop-failed-unconfirmed", self.run_events("running", "stop-error:1")[-1])
        self.assertIn("outcome=start-failed-unconfirmed-supervising", self.run_events("start-error")[-1])
        self.assertIn("outcome=start-failed-unconfirmed-supervising", self.run_events("start-error", "stopped:0")[-1])

    def test_stopped_then_late_start_success_invalidates_old_stop_evidence(self):
        lines = self.run_events("stopped:0", "start-success", "stop-success:1", "stopped:1")
        self.assertIn("stopRequested=true", lines[2])
        self.assertIn("stoppedGeneration=none", lines[2])
        self.assertNotIn("outcome=stopped-confirmed", lines[3])
        self.assertIn("outcome=stopped-confirmed", lines[4])

    def test_running_again_invalidates_stop_success_and_old_stopped_evidence(self):
        lines = self.run_events("running", "stop-success:1", "running", "stopped:1")
        self.assertIn("generation=2", lines[3])
        self.assertIn("stopRequested=true", lines[3])
        self.assertNotIn("outcome=stopped-confirmed", lines[4])
        self.assertIn("stoppedGeneration=none", lines[4])

    def test_stopped_then_late_running_requests_a_fresh_stop_after_stop_error(self):
        lines = self.run_events("stopped:0", "running", "stop-error:1", "stopped:1", "running")
        self.assertIn("stopRequested=true", lines[2])
        self.assertIn("outcome=stop-failed-unconfirmed", lines[3])
        self.assertIn("stopRequested=true", lines[5])
        self.assertIn("outcome=unconfirmed-supervising", lines[5])

    def test_stale_and_duplicate_callbacks_cannot_confirm_new_generation(self):
        lines = self.run_events(
            "stopped:0", "running", "stopped:1", "running",
            "stop-success:1", "stop-error:1", "stopped:1",
            "stop-success:2", "stopped:2",
        )
        self.assertIn("generation=2", lines[6])
        self.assertNotIn("stopped-confirmed", lines[6])
        self.assertNotIn("stopped-confirmed", lines[7])
        self.assertNotIn("stopped-confirmed", lines[8])
        self.assertIn("outcome=stopped-confirmed", lines[9])

    def test_stopped_notification_during_pending_start_does_not_request_stop(self):
        line = self.run_events("stopped:0")[-1]
        self.assertIn("stopRequested=false", line)
        self.assertNotIn("stopped-confirmed", line)


if __name__ == "__main__":
    unittest.main()
