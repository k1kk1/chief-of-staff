"""COS-009：導入（uv tool / pipx / pip）した状態で動くための検査。同梱ファイルの漏れと 登録する起動コマンド。"""

import fnmatch
import os
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

import helpers
from cos_memory import claude_hook, schedule, util
from cos_memory.config import resolve_paths

SRC = helpers.REPO / "src"


class PackageDataTest(unittest.TestCase):
    def test_every_non_python_file_under_src_is_package_data(self):
        data = tomllib.loads((helpers.REPO / "pyproject.toml").read_text(encoding="utf-8"))
        patterns = data["tool"]["setuptools"]["package-data"]
        missing = []
        for path in sorted(SRC.rglob("*")):
            if not path.is_file() or path.suffix in (".py", ".pyc") or "__pycache__" in path.parts:
                continue
            rel = path.relative_to(SRC)
            if not (SRC / rel.parts[0] / "__init__.py").is_file():  # 例：導入で作られた *.egg-info
                continue
            package, inner = rel.parts[0], Path(*rel.parts[1:]).as_posix()
            if not any(fnmatch.fnmatch(inner, p) for p in patterns.get(package, [])):
                missing.append(rel.as_posix())
        self.assertEqual(missing, [], "pyproject.toml の package-data に足す")

    def test_scripts_point_to_existing_entry_points(self):
        data = tomllib.loads((helpers.REPO / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(set(data["project"]["scripts"]), {"cos"})
        for target in data["project"]["scripts"].values():
            module, func = target.split(":")
            self.assertTrue(callable(getattr(__import__(module, fromlist=[func]), func)))


class InstalledScriptTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.script = self.tmp / "cos"
        self.script.write_text("#!/bin/sh\n")
        os.chmod(self.script, 0o755)

    def lookup(self, pythonpath):
        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        if pythonpath is not None:
            env["PYTHONPATH"] = pythonpath
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(sys, "executable", str(self.tmp / "python")), \
                mock.patch("sysconfig.get_path", return_value=str(self.tmp)):
            return util.installed_script()

    def test_found_next_to_the_interpreter_without_pythonpath(self):
        self.assertEqual(self.lookup(None), os.path.join(os.path.dirname(sys.executable), "cos") if os.path.isfile(os.path.join(os.path.dirname(sys.executable), "cos")) else str(self.script))

    def test_none_when_running_from_src_by_pythonpath(self):
        self.assertIsNone(self.lookup(str(SRC)))


class RegisteredCommandTest(unittest.TestCase):
    SCRIPT = "/opt/tools/cos/bin/cos"

    def test_hook_command_uses_installed_script_and_stays_own(self):
        with mock.patch.object(claude_hook, "installed_script", return_value=self.SCRIPT), \
                mock.patch.dict(os.environ, {}, clear=True):
            command = claude_hook.hook_command()
        self.assertEqual(command, f"{self.SCRIPT} hook context claude")
        self.assertTrue(claude_hook._is_own({"command": command}))
        self.assertTrue(claude_hook._is_own({"command": "PYTHONPATH=/r/src python3 -m cos_memory hook context claude"}))
        self.assertTrue(claude_hook._is_own({"command": "/old/cos-memory hook context claude"}))

    def test_hook_command_falls_back_to_pythonpath(self):
        with mock.patch.object(claude_hook, "installed_script", return_value=None):
            command = claude_hook.hook_command()
        self.assertIn("PYTHONPATH=", command)
        self.assertIn("-m cos_memory hook context claude", command)

    def test_plist_uses_installed_script_without_pythonpath(self):
        paths = resolve_paths({"COS_MEMORY_HOME": "/tmp/cos-memory-test"})
        with mock.patch.object(schedule, "installed_script", return_value=self.SCRIPT):
            data = schedule.build_plist(paths, ["/usr/bin"], 7, 0, 3)
        self.assertEqual(data["ProgramArguments"], [self.SCRIPT, "schedule", "run", "--limit", "3"])
        self.assertNotIn("PYTHONPATH", data["EnvironmentVariables"])


if __name__ == "__main__":
    unittest.main()
