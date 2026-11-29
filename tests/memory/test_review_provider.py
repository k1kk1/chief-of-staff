"""review provider と pipeline の text-in/text-out 境界。"""

import unittest
from unittest import mock

from cos_memory.review import pipeline
from cos_memory.review.pipeline import execute_review
from cos_memory.review.provider import FakeProvider, ProviderNoResponse, make_provider


class ProviderTest(unittest.TestCase):
    def setUp(self):
        self.nice_applied = mock.patch.object(pipeline, "_nice_applied", False)
        self.nice_applied.start()
        self.addCleanup(self.nice_applied.stop)
        self.os_nice = mock.patch.object(pipeline.os, "nice", return_value=10)
        self.os_nice.start()
        self.addCleanup(self.os_nice.stop)

    def test_none_does_not_create_or_call_a_provider(self):
        self.assertIsNone(make_provider("none"))

    def test_fake_returns_fixed_text_without_external_provider(self):
        provider = make_provider("fake", fake_response="fixed")
        self.assertIsInstance(provider, FakeProvider)
        self.assertEqual(provider.complete("prompt"), "fixed")
        self.assertEqual(provider.prompts, ["prompt"])

    def test_fake_bounded_capability_enforces_response_ceiling_and_reports_usage(self):
        provider=FakeProvider('safe')
        self.assertEqual(provider.complete_bounded('prompt',max_output_tokens=16),'safe')
        self.assertEqual(provider.last_usage,(len('prompt'.encode()),len('safe'.encode())))
        oversized=FakeProvider('x'*17)
        with self.assertRaises(ProviderNoResponse):
            oversized.complete_bounded('prompt',max_output_tokens=16)
        self.assertEqual(oversized.prompts,[])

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
        pipeline.os.nice.assert_called_once_with(7)


if __name__ == "__main__":
    unittest.main()
