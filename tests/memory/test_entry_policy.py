"""Shared role-policy parsing uses only the COS Memory package and the standard library."""
import tempfile
import unittest
from pathlib import Path

from cos_memory import entry_policy


class EntryPolicyTest(unittest.TestCase):
    def test_defaults_are_shared_for_all_roles(self):
        self.assertEqual(entry_policy.normalize({}), {
            "global": {"view": True, "map": True, "delta": True, "map_limit": 20},
            "project": {"view": True, "map": True, "delta": True, "map_limit": 20},
            "worker": {"view": True, "map": False, "delta": False, "map_limit": 20},
        })
        for role, policy in entry_policy.normalize({}).items():
            self.assertEqual(entry_policy.policy_for({"memory_entry": {}}, role), policy)

    def test_values_override_defaults_and_unknown_fields_are_ignored(self):
        normalized = entry_policy.normalize({
            "worker": {"view": False, "map": True, "delta": True, "map_limit": 0, "future": "preserved in file"},
        })
        self.assertEqual(normalized["worker"], {"view": False, "map": True, "delta": True, "map_limit": 0})
        self.assertEqual(normalized["global"], entry_policy.DEFAULTS["global"])

    def test_invalid_shapes_and_values_are_rejected(self):
        for raw in (None, [], {"worker": []}, {"worker": {"view": 1}},
                    {"project": {"map_limit": True}}, {"global": {"map_limit": -1}},
                    {"global": {"map_limit": 21}}):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                entry_policy.normalize(raw, "synthetic config")

    def test_load_policy_reads_only_the_shared_section_and_missing_file_uses_defaults(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "config.toml"
            self.assertEqual(entry_policy.load_policy("worker", path=path), entry_policy.DEFAULTS["worker"])
            path.write_text('[unrelated]\nvalue = "ignored here"\n[memory_entry.project]\nmap = false\nmap_limit = 7\n',
                            encoding="utf-8")
            self.assertEqual(entry_policy.load_policy("project", path=path),
                             {"view": True, "map": False, "delta": True, "map_limit": 7})
            self.assertEqual(entry_policy.load_policy("unknown", path=path), entry_policy.DEFAULTS["worker"])

    def test_malformed_toml_or_policy_reports_value_error(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "config.toml"
            path.write_text("[memory_entry.worker\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                entry_policy.load_policy("worker", path=path)
            path.write_text('[memory_entry.worker]\nview = "no"\n', encoding="utf-8")
            with self.assertRaises(ValueError):
                entry_policy.load_policy("worker", path=path)


if __name__ == "__main__":
    unittest.main()
