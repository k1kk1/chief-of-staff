"""Shared isolated test fixture helpers for COS Memory tests.

All tests run under TemporaryDirectory with HOME, COS_HOME, and COS_WORKSPACE
isolated — real ~/.cos, ~/COS, and user session files are never touched.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))

from cos_memory import cli  # noqa: E402

PROJECT_A = "/synthetic/work/proj-a"
PROJECT_B = "/synthetic/work/proj-b"


class FakeProvider:
    """固定の応答を返し 受け取った prompt を残す実行役。"""

    name = "fake"
    model = effort = last_model = last_usage = None

    def __init__(self, response: str):
        self.response = response
        self.prompts: list[str] = []

    def complete(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return self.response


class MemoryCase(unittest.TestCase):
    """Base test case providing an isolated COS_HOME / COS_WORKSPACE / source tree."""

    default_projects = {"proj-a": [PROJECT_A]}

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.user_home = self.root / "user-home"
        self.user_home.mkdir(mode=0o700)
        self.home = self.root / "cos"
        self.workspace = self.root / "workspace"
        self.home.mkdir(mode=0o700)
        self.workspace.mkdir(mode=0o700)
        self.codex_root = self.root / "codex"
        self.claude_root = self.root / "claude"
        patcher = mock.patch.dict(os.environ, {
            "HOME": str(self.user_home),
            "COS_HOME": str(self.home),
            "COS_WORKSPACE": str(self.workspace),
            "CODEX_HOME": str(self.codex_root),
        })
        patcher.start()
        self.addCleanup(patcher.stop)

    def write_config(self, projects: dict | None = None, *, codex: bool = True, claude: bool = True, extra: str = "") -> Path:
        projects = self.default_projects if projects is None else projects
        lines = ["[general]", 'timezone = "UTC"', ""]
        for pid, paths in projects.items():
            lines += [
                "[[projects]]",
                f"id = {json.dumps(pid)}",
                "paths = [" + ", ".join(json.dumps(p) for p in paths) + "]",
                'scope = "project"',
                "",
            ]
        lines += [
            "[sources.codex]",
            f"enabled = {str(codex).lower()}",
            f"root = {json.dumps(str(self.codex_root))}",
            'globs = ["**/rollout-*.jsonl"]',
            "",
            "[sources.claude_code]",
            f"enabled = {str(claude).lower()}",
            f"root = {json.dumps(str(self.claude_root))}",
            'globs = ["*/*.jsonl", "*/*/subagents/agent-*.jsonl"]',
            "",
        ]
        cfg_path = self.home / "memory.toml"
        cfg_path.write_text("\n".join(lines) + "\n" + extra, encoding="utf-8")
        return cfg_path

    def cli(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main(list(argv))
            except SystemExit as exc:
                code = exc.code if isinstance(exc.code, int) else 1
        return code, out.getvalue(), err.getvalue()

    def ok(self, *argv: str) -> str:
        code, out, err = self.cli(*argv)
        self.assertEqual(code, 0, f"{argv}: {err}")
        return out

    def db(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.home / "cos.sqlite3")
        conn.row_factory = sqlite3.Row
        self.addCleanup(conn.close)
        return conn

    def q(self, sql: str, *args) -> list[sqlite3.Row]:
        return self.db().execute(sql, args).fetchall()

    def scalar(self, sql: str, *args):
        row = self.db().execute(sql, args).fetchone()
        return None if row is None else row[0]

    def stage_claude(self, records: list[dict] | bytes, *, cwd: str = PROJECT_A,
                     session: str = "claude-sess-1") -> Path:
        encoded = "".join(ch if ch.isalnum() else "-" for ch in cwd)
        path = self.claude_root / encoded / f"{session}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(records, bytes):
            path.write_bytes(records)
        else:
            path.write_text("".join(json.dumps(item) + "\n" for item in records), encoding="utf-8")
        return path

    def stage_codex(self, records: list[dict] | bytes, *, session: str = "codex-sess-1") -> Path:
        path = self.codex_root / "2026" / "01" / "01" / f"rollout-2026-01-01T00-00-00-{session}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(records, bytes):
            path.write_bytes(records)
        else:
            path.write_text("".join(json.dumps(item) + "\n" for item in records), encoding="utf-8")
        return path
