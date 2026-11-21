"""AIDD-013: template view persistence and reload."""
import json
import re
import tempfile
import unittest
from pathlib import Path

from ai_companion.compress.template import aggregate_tool_results
from ai_companion.store import db, migrate
from ai_companion.store.templates import load_templates, save_templates, save_tool_results

ROOT = Path(__file__).resolve().parents[1]


def _corpus_payloads(case_id):
    from scripts.fixtures.evaluate_triage import _events
    corpus = json.loads((ROOT / "scripts/fixtures/eval_corpus.json").read_text(encoding="utf-8"))
    case = next(c for c in corpus["cases"] if c["id"] == case_id)
    return [e["payload"] for e in _events(ROOT / case["fixture"]) if e["kind"] == "tool_result"]


class TemplateStoreTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.conn = db.connect(Path(tmp.name) / "db.sqlite")
        self.addCleanup(self.conn.close)
        migrate.ensure_schema(self.conn)

    def test_corpus_skip_view_round_trips_and_is_idempotent(self):
        expected = aggregate_tool_results(_corpus_payloads("repeated_harmless_output"))
        self.assertEqual(sum(t["occurrences"] for t in expected), 41)
        save_templates(self.conn, expected)
        self.assertEqual(load_templates(self.conn), sorted(expected, key=lambda t: t["template_id"]))
        save_templates(self.conn, expected)
        save_tool_results(self.conn, _corpus_payloads("repeated_harmless_output"))
        loaded = load_templates(self.conn)
        self.assertEqual(len(loaded), len(expected))
        self.assertEqual(sum(t["occurrences"] for t in loaded), 41)
        for t in loaded:
            self.assertNotRegex(t["example_safe"], r"/home|/tmp|\d{4}-\d{2}-\d{2}|0x[0-9a-f]{8}")

    def test_protected_variants_round_trip_and_changed_count_updates(self):
        payloads = [{"body": "ERROR E100 failed", "error_signature": "ERROR E100"}]
        save_tool_results(self.conn, payloads)
        first = load_templates(self.conn)
        self.assertTrue(any(v.startswith("error_code:E100") for v in first[0]["protected_variants"]))
        save_tool_results(self.conn, payloads * 3)
        again = load_templates(self.conn)
        self.assertEqual(len(again), 1)
        self.assertEqual(again[0]["occurrences"], 3)
        self.assertEqual(again[0]["protected_variants"], first[0]["protected_variants"])
