"""Project/access CLI: TOML preservation and full-access identity boundaries."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import helpers
from cos_memory import project_access
from cos_memory.config import ConfigError, load_config


class ProjectAccessFileTest(unittest.TestCase):
    def test_add_and_access_keep_comments_unknown_keys_and_other_projects(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text('# header\n[general]\ntimezone="UTC"\ncustom="keep"\n'
                            '[[projects]]\nid="one"\npaths=["/one"]\n# attached comment\n'
                            '[extra]\nvalue=7\n', encoding="utf-8")
            project_access.add(path, "two", ["/two"])
            with path.open("a", encoding="utf-8") as stream:
                stream.write("\n[access]\nmode = \"registered\" # retain this comment\n")
            project_access.set_access(path, "full")
            text = path.read_text(encoding="utf-8")
            self.assertIn("# header", text)
            self.assertIn('custom="keep"', text)
            self.assertIn("[extra]\nvalue=7", text)
            self.assertIn('mode = "full" # retain this comment', text)
            cfg = load_config(path, require_projects=False)
            self.assertEqual(cfg.project_ids(), ("one", "two"))
            self.assertEqual(cfg.access, "full")

    def test_add_rejects_duplicate_paths_within_one_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text('[general]\ntimezone="UTC"\n', encoding="utf-8")
            before = path.read_text(encoding="utf-8")
            with self.assertRaises(ConfigError):
                project_access.add(path, "p", ["/same", "/same/"])
            self.assertEqual(path.read_text(encoding="utf-8"), before)

    def test_remove_is_conservative_about_comments(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text('[[projects]]\nid="one"\npaths=["/one"]\n# keep\n', encoding="utf-8")
            before = path.read_text(encoding="utf-8")
            with self.assertRaises(ConfigError):
                project_access.remove(path, "one")
            self.assertEqual(path.read_text(encoding="utf-8"), before)

    def test_remove_preserves_unrelated_sections(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text('[[projects]]\nid="one"\npaths=["/one"]\n'
                            '[[projects]]\nid="two"\npaths=["/two"]\n'
                            '[custom]\nkeep=1\n', encoding="utf-8")
            project_access.remove(path, "one")
            cfg = load_config(path, require_projects=False)
            self.assertEqual(cfg.project_ids(), ("two",))
            self.assertIn("[custom]\nkeep=1", path.read_text(encoding="utf-8"))


class FullAccessIdentityTest(unittest.TestCase):
    def test_git_root_stabilizes_subdirectories_and_hashes_distinct_roots(self):
        import tomllib
        from cos_memory.config import parse_config
        cfg = parse_config(tomllib.loads('[access]\nmode="full"\n'), require_projects=False)
        def git_result(root):
            return mock.Mock(returncode=0, stdout=root + "\n")
        with mock.patch("cos_memory.config.subprocess.run", side_effect=[git_result("/repo"), git_result("/repo"), git_result("/other")]):
            a = cfg.resolve_project("/repo/a")[0]
            b = cfg.resolve_project("/repo/sub/b")[0]
            c = cfg.resolve_project("/other")[0]
        self.assertEqual(a.id, b.id)
        self.assertNotEqual(a.id, c.id)
        self.assertEqual(a.paths, ("/repo",))

    def test_non_git_marker_root_unifies_parent_and_child_but_not_same_name_elsewhere(self):
        import tomllib
        from cos_memory.config import parse_config
        cfg = parse_config(tomllib.loads('[access]\nmode="full"\n'), require_projects=False)
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root_a = base / "first" / "same"
            root_b = base / "second" / "same"
            (root_a / "nested").mkdir(parents=True)
            (root_b / "nested").mkdir(parents=True)
            (root_a / "pyproject.toml").write_text("[project]\nname='a'\n")
            (root_b / "pyproject.toml").write_text("[project]\nname='b'\n")
            with mock.patch("cos_memory.config.subprocess.run", return_value=mock.Mock(returncode=1, stdout="")):
                parent = cfg.resolve_project(str(root_a))[0]
                child = cfg.resolve_project(str(root_a / "nested"))[0]
                other = cfg.resolve_project(str(root_b / "nested"))[0]
            self.assertEqual(parent.id, child.id)
            self.assertNotEqual(parent.id, other.id)
            self.assertEqual(parent.paths, (str(root_a.resolve()),))

    def test_non_git_without_marker_uses_normalized_cwd_per_directory(self):
        import tomllib
        from cos_memory.config import parse_config
        cfg = parse_config(tomllib.loads('[access]\nmode="full"\n'), require_projects=False)
        with tempfile.TemporaryDirectory() as tmp, mock.patch(
                "cos_memory.config.subprocess.run", return_value=mock.Mock(returncode=1, stdout="")):
            parent = Path(tmp) / "parent"
            (parent / "child").mkdir(parents=True)
            a = cfg.resolve_project(str(parent / "child"))[0]
            b = cfg.resolve_project(str(parent / "child") + "/")[0]
            c = cfg.resolve_project(str(parent))[0]
        self.assertEqual(a.id, b.id)
        self.assertNotEqual(a.id, c.id)
        from cos_memory.util import normalize_cwd
        self.assertEqual(a.paths, (normalize_cwd(str(parent / "child")),))

    def test_log_project_only_in_full_access(self):
        import tomllib
        from cos_memory.config import parse_config
        full = parse_config(tomllib.loads('[access]\nmode="full"\n'), require_projects=False)
        reg = parse_config(tomllib.loads(''), require_projects=False)
        self.assertEqual(full.log_project("codex", "n1").id, full.log_project("codex", "n1").id)
        self.assertNotEqual(full.log_project("codex", "n1").id, full.log_project("codex", "n2").id)
        self.assertIsNone(reg.log_project("codex", "n1"))

    def test_registered_path_takes_precedence_without_git_detection(self):
        import tomllib
        from cos_memory.config import parse_config
        cfg = parse_config(tomllib.loads('[[projects]]\nid="registered"\npaths=["/repo"]\n[access]\nmode="full"'), require_projects=False)
        with mock.patch("cos_memory.config.subprocess.run") as run:
            project, _ = cfg.resolve_project("/repo/subdir")
        self.assertEqual(project.id, "registered")
        run.assert_not_called()

    def test_default_access_is_registered(self):
        import tomllib
        from cos_memory.config import parse_config
        cfg = parse_config(tomllib.loads('[[projects]]\nid="p"\npaths=["/p"]'))
        self.assertEqual(cfg.access, "registered")
        self.assertIsNone(cfg.resolve_project("/other"))


if __name__ == "__main__":
    unittest.main()
