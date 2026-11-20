"""review provider と orchestrator の text-in/text-out 境界。"""

import unittest
from unittest import mock

from ai_companion import orchestrator
from ai_companion.orchestrator import execute_review
from ai_companion.review.provider import FakeProvider, make_provider


class ProviderTest(unittest.TestCase):
    def setUp(self):
        self.nice_applied = mock.patch.object(orchestrator, "_nice_applied", False)
        self.nice_applied.start()
        self.addCleanup(self.nice_applied.stop)
        self.os_nice = mock.patch.object(orchestrator.os, "nice", return_value=10)
        self.os_nice.start()
        self.addCleanup(self.os_nice.stop)

    def test_none_does_not_create_or_call_a_provider(self):
        self.assertIsNone(make_provider("none"))

    def test_fake_returns_fixed_text_without_external_provider(self):
        provider = make_provider("fake", fake_response="fixed")
        self.assertIsInstance(provider, FakeProvider)
        self.assertEqual(provider.complete("prompt"), "fixed")
        self.assertEqual(provider.prompts, ["prompt"])

    def test_fake_requires_explicit_response_and_rejects_unknown_provider(self):
        with self.assertRaises(ValueError):
            make_provider("fake")
        with self.assertRaises(ValueError):
            make_provider("anthropic")

    def test_orchestrator_validates_before_save_and_returns_raw_text(self):
        provider = FakeProvider('{"ok": true}')
        calls = []

        def validate(text):
            calls.append(("validate", text))
            return {"validated": text}

        def save(value):
            calls.append(("save", value))
            return 1

        result = execute_review(provider, "prompt", validate, save, nice=10)
        self.assertEqual(result.state, "completed")
        self.assertEqual(result.raw_text, '{"ok": true}')
        self.assertEqual([call[0] for call in calls], ["validate", "save"])

    def test_none_leaves_job_pending_without_callbacks(self):
        calls = []
        result = execute_review(None, "prompt", lambda text: calls.append("validate"),
                                lambda value: calls.append("save"), nice=10)
        self.assertEqual(result.state, "pending")
        self.assertEqual(calls, [])

    def test_invalid_output_is_never_saved(self):
        saved = []

        def reject(_text):
            raise ValueError("invalid response")

        with self.assertRaises(ValueError):
            execute_review(FakeProvider("bad"), "prompt", reject, saved.append, nice=10)
        self.assertEqual(saved, [])

    def test_review_applies_configured_nice_only_once_for_multiple_jobs(self):
        provider = FakeProvider("ok")
        for _ in range(2):
            execute_review(provider, "prompt", lambda text: text, lambda value: None, nice=7)
        orchestrator.os.nice.assert_called_once_with(7)


if __name__ == "__main__":
    unittest.main()
