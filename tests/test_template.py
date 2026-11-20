"""AT-16: contracts for deterministic tool-result template aggregation."""

import json
import tempfile
import unittest
from pathlib import Path

from ai_companion.compress.template import aggregate_tool_results
from ai_companion.store import db, migrate


class TemplateTest(unittest.TestCase):
    def test_repeated_lines_normalize_values_and_count_occurrences(self):
        templates = aggregate_tool_results([
            {"body": "GET /tmp/build-1 2026-11-21 0xabcdef12\nGET /tmp/build-2 2026-11-22 0x1234abcd"},
        ])
        self.assertEqual(len(templates), 1)
        self.assertEqual(templates[0]["signature"], "GET <*> <*> <*>")
        self.assertEqual(templates[0]["occurrences"], 2)
        self.assertEqual(templates[0]["example_safe"], "GET <*> <*> <*>")
        self.assertEqual(templates[0]["protected_variants"], [])
        self.assertTrue(templates[0]["template_id"].startswith("template:"))

    def test_similarity_threshold_boundary_is_inclusive(self):
        templates = aggregate_tool_results([
            {"body": "build step alpha beta\nbuild step gamma delta"},
        ])
        self.assertEqual(len(templates), 1)
        self.assertEqual(templates[0]["occurrences"], 2)
        self.assertEqual(templates[0]["signature"], "build step <*> <*>")

    def test_similarity_below_threshold_creates_new_template(self):
        templates = aggregate_tool_results([
            {"body": "build step a b c d\nbuild step x y z w"},
        ])
        self.assertEqual(len(templates), 2)
        self.assertEqual([row["occurrences"] for row in templates], [1, 1])

    def test_exception_names_error_codes_and_error_signatures_are_protected(self):
        templates = aggregate_tool_results([
            {"body": "failed ValueError E100 on 42", "error_signature": "failed E100"},
            {"body": "failed TypeError E100 on 43", "error_signature": "failed E100"},
            {"body": "failed ValueError E200 on 44", "error_signature": "failed E200"},
            {"body": "failed ValueError E100 on 45", "error_signature": "failed E999"},
        ])
        self.assertEqual(len(templates), 4)
        self.assertTrue(all(row["occurrences"] == 1 for row in templates))
        self.assertEqual(templates[0]["protected_variants"], [
            "error_code:E100", "error_signature:failed E100", "exception:ValueError",
        ])
        signatures = {row["signature"] for row in templates}
        self.assertTrue(any(value.startswith("failed ValueError E100 on <*> <protected:")
                            for value in signatures))

    def test_empty_input_and_empty_bodies_return_no_templates(self):
        self.assertEqual(aggregate_tool_results([]), [])
        self.assertEqual(aggregate_tool_results([{"body": "  \n\t\n"}, {"body": None}]), [])

    def test_event_jsonl_records_are_not_accepted_as_payloads(self):
        with self.assertRaises(ValueError):
            aggregate_tool_results([{"kind": "tool_result", "payload": {"body": "line"}}])

    def test_same_body_with_distinct_error_signatures_can_be_saved(self):
        templates = aggregate_tool_results([
            {"body": "failed on 42", "error_signature": "E100"},
            {"body": "failed on 42", "error_signature": "E200"},
        ])
        self.assertEqual(len(templates), 2)
        self.assertEqual(len({row["signature"] for row in templates}), 2)

        with tempfile.TemporaryDirectory() as directory:
            conn = db.connect(Path(directory) / "templates.sqlite3")
            self.addCleanup(conn.close)
            migrate.ensure_schema(conn)
            with db.write_transaction(conn):
                for row in templates:
                    conn.execute(
                        "INSERT INTO log_templates "
                        "(template_id, signature, example_safe, occurrences, protected_variants) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (row["template_id"], row["signature"], row["example_safe"],
                         row["occurrences"], json.dumps(row["protected_variants"])),
                    )
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM log_templates").fetchone()[0], 2)


if __name__ == "__main__":
    unittest.main()
