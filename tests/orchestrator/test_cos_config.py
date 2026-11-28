import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cos_command import config


class CosHostConfigTests(unittest.TestCase):
    def test_host_precedence_with_legacy_agent_settings_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text('''[default]\nhost = "orca"\nagent = "pi"\n[start]\nhost = "here"\n[delegate]\nhost = "herdr"\n[projects.alpha]\nhost = "herdr"\nagent = "codex"\n''', encoding="utf-8")
            loaded = config.load(path)
            self.assertEqual(loaded["default"], "orca")
            self.assertEqual(config.resolve(loaded, use="start", project_ids=["alpha"]), "herdr")
            self.assertEqual(config.resolve(loaded, use="start"), "here")
            self.assertEqual(config.resolve(loaded, use="delegate"), "herdr")
            self.assertEqual(config.resolve(loaded, use="delegate", project_ids=["alpha"]), "herdr")
            self.assertEqual(config.resolve(loaded, use="start", host="orca", project_ids=["alpha"]), "orca")
            self.assertEqual(config.resolve(loaded, use="start", host="here"), "here")

    def test_defaults_to_orca_and_missing_file_is_read_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            loaded = config.load(Path(tmp) / "missing.toml")
            self.assertEqual(config.resolve(loaded, use="start"), "orca")
            self.assertEqual(config.resolve(loaded, use="delegate"), "orca")

    def test_usage_support_matrix_and_unknown_values_rejected(self):
        for use, allowed in config.HOSTS_BY_USE.items():
            for host in ("orca", "herdr", "here", "background"):
                with self.subTest(use=use, host=host):
                    if host in allowed:
                        with patch("cos_command.config._host", wraps=config._host) as mocked:
                            self.assertEqual(config.resolve({"projects": {}}, use=use, host=host), host)
                            mocked.assert_called_once_with(host, "--host")
                    else:
                        with self.assertRaises(ValueError):
                            config.resolve({"projects": {}}, use=use, host=host)
        for bad in ("mystery", ""):
            with self.subTest(host=bad), self.assertRaises(ValueError):
                config.resolve({"projects": {}}, use="start", host=bad)
        with self.assertRaises(ValueError):
            config.resolve({"projects": {}}, use="restart")

    def test_legacy_agents_model_effort_tables_are_accepted(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text('[default]\nagent = "pi"\n[agents.pi]\nmodel = "m"\neffort = "high"\n[agents.codex]\nmodel = "x"\n', encoding="utf-8")
            loaded = config.load(path)
            self.assertEqual(config.resolve(loaded, use="start"), "orca")
            for text in ('[agents]\npi = "m"\n', '[agents.pi]\nhost = "orca"\n'):
                path.write_text(text, encoding="utf-8")
                with self.assertRaises(ValueError):
                    config.load(path)

    def test_repo_example_config_loads(self):
        example = Path(__file__).resolve().parents[2] / ".cos" / "config.example.toml"
        self.assertEqual(config.load(example)["default"], "orca")

    def test_config_unknown_host_and_schema_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            for text in ('[default]\nhost = "mystery"\n', '[unexpected]\nhost = "orca"\n'):
                path.write_text(text, encoding="utf-8")
                with self.assertRaises(ValueError):
                    config.load(path)


if __name__ == "__main__":
    unittest.main()
