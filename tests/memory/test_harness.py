"""ハーネス：AT-13（収集部分）Hermes なしの環境でハーネス全体が通る（依存に Hermes がないこと）と パッケージ情報。"""

import ast
import os
import re
import sys
import tomllib
import unittest
from pathlib import Path

import helpers

REPO = helpers.REPO
SRC = REPO / "src" / "cos_memory"


def imported_top_levels(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module.split(".")[0])
    return names


def _hermes_agent_findings(path: Path, source: str) -> list[str]:
    """Keep external-agent import/copy checks while allowing known identifiers precisely."""
    text = source.lower()
    findings = []
    if re.search(r"(import|from)\s+hermes", text):
        findings.append("external Hermes import")
    if path.parent == SRC / "conversation":
        if re.search(r"hermes[-_]agent|\.hermes/", text):
            findings.append("Hermes Agent implementation reference")
        return findings
    text = re.sub(r"hermes_(db|sources)", "", text)
    text = text.replace("'hermes'", "")  # Existing conversation adapter_kind identifier.
    if path == SRC / "chat" / "segment.py":
        # The chat log's agent discriminator is a data enum, not an Agent dependency.
        text = text.replace('log["agent"] in ("pi", "hermes")',
                            'log["agent"] in ("pi", <allowed-agent-kind>)')
    if path == SRC / "function_select.py":
        # Existing explicit COS agent ID allowance; no imports or implementation are exempted.
        text = text.replace('_known_common_agents = frozenset((*provider_names, "hermes"))',
                            "_known_common_agents = frozenset((*provider_names, <external-agent-id>))")
    # This is a local rules-entry filename, not the external Hermes Agent codebase.
    text = text.replace(".hermes.md", "<local-rules-entry>")
    text = re.sub(r"hermes[ _-]*agent[^\n]*(参考|ではない|依存|コピー)[^\n]*", "", text)
    if "hermes" in text:
        findings.append("unapproved Hermes mention")
    return findings


class DependencyTest(unittest.TestCase):
    def setUp(self):
        self.pyproject = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))

    def test_runtime_dependencies_are_empty(self):
        self.assertEqual(self.pyproject["project"]["dependencies"], [])
        self.assertNotIn("optional-dependencies", self.pyproject["project"])

    def test_python_version_and_build_backend(self):
        self.assertEqual(self.pyproject["project"]["requires-python"], ">=3.11")
        self.assertEqual(self.pyproject["build-system"]["requires"], ["setuptools>=77"])

    def test_schema_is_packaged(self):
        self.assertIn("store/schema.sql", self.pyproject["tool"]["setuptools"]["package-data"]["cos_memory"])
        self.assertTrue((SRC / "store" / "schema.sql").is_file())

    def test_public_console_script_points_to_cos_dispatcher(self):
        self.assertEqual(self.pyproject["project"]["scripts"],
                         {"cos": "cos_command.dispatcher:main"})

    def test_source_imports_only_the_standard_library_and_itself(self):
        allowed = set(sys.stdlib_module_names) | {"cos_memory"}
        for path in sorted(SRC.rglob("*.py")):
            extra = imported_top_levels(path) - allowed
            self.assertEqual(extra, set(), f"{path.relative_to(REPO)}: {extra}")

    def test_no_hermes_agent_dependency_or_copy(self):
        for path in list(SRC.rglob("*.py")) + [REPO / "pyproject.toml", REPO / "check.sh"]:
            text = path.read_text(encoding="utf-8")
            self.assertEqual(_hermes_agent_findings(path, text), [], str(path))

    def test_local_rules_filename_allowance_does_not_hide_agent_references(self):
        path = SRC / "migration_v2.py"
        self.assertEqual(_hermes_agent_findings(path, 'rules = ".hermes.md"'), [])
        for bad_source in (
                'rules = ".hermes.md"; from hermes_agent import Client',
                'rules = ".hermes.md"; agent_path = "~/.hermes/agent.py"',
                'rules = ".hermes.md"; hermes_agent protocol implementation'):
            with self.subTest(bad_source=bad_source):
                self.assertTrue(_hermes_agent_findings(path, bad_source))

    def test_chat_agent_identifier_allowance_does_not_hide_dependencies_or_copies(self):
        path = SRC / "chat" / "segment.py"
        self.assertEqual(_hermes_agent_findings(path, 'if log["agent"] in ("pi", "hermes"): return True'), [])
        for bad_source in (
                "from hermes_agent import Client",
                'agent_path = "~/.hermes/agent.py"',
                "hermes_agent protocol implementation"):
            with self.subTest(bad_source=bad_source):
                self.assertTrue(_hermes_agent_findings(path, bad_source))

    def test_all_sources_compile_on_python_311_syntax(self):
        for path in sorted(SRC.rglob("*.py")):
            ast.parse(path.read_text(encoding="utf-8"), feature_version=(3, 11))

    def test_the_package_runs_without_pythonpath(self):
        """tests/memory/helpers が src を足すだけ：パッケージ自体は標準ライブラリだけで import できる。"""
        import importlib
        for name in ("cos_memory", "cos_memory.cli", "cos_memory.ingest", "cos_memory.replay",
                     "cos_memory.diagnostics", "cos_memory.trigger.reconcile", "cos_memory.trigger.herdr",
                     "cos_memory.adapters.codex", "cos_memory.adapters.claude_code", "cos_memory.normalize.redact",
                     "cos_memory.normalize.events", "cos_memory.store.db", "cos_memory.store.migrate",
                     "cos_memory.store.review_jobs", "cos_memory.review.skill_patch"):
            importlib.import_module(name)


class CheckScriptTest(unittest.TestCase):
    def test_check_script_runs_compileall_and_unittest_with_pythonpath_src(self):
        path = REPO / "check.sh"
        text = path.read_text(encoding="utf-8")
        self.assertTrue(os.access(path, os.X_OK))
        self.assertIn('PYTHONPATH="src', text)
        self.assertIn("python3 -m compileall -q src", text)
        self.assertIn("python3 -m unittest discover -s tests", text)
        self.assertIn("set -euo pipefail", text)


if __name__ == "__main__":
    unittest.main()
