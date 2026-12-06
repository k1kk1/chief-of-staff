"""Tests for Worker COS Memory entry: `--scope cwd` (fail-closed) and `cos hook` across claude/codex/pi."""
from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

import helpers
from cos_command import dispatcher
from cos_memory.chat import mcp, scope_mcp, store
from cos_memory.chat.view import _ensure_leaves, ensure_schema as ensure_view_schema
from cos_memory.store import db


def _mcp_calls(argv: list[str], calls: list[tuple[str, dict]], *, cwd: str | None = None) -> tuple[int, list[dict]]:
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        *[
            {"jsonrpc": "2.0", "id": idx + 2, "method": "tools/call", "params": {"name": name, "arguments": args}}
            for idx, (name, args) in enumerate(calls)
        ],
    ]
    stdin_text = "".join(json.dumps(item) + "\n" for item in requests)
    out = io.StringIO()
    err = io.StringIO()
    prev_cwd = os.getcwd()
    try:
        if cwd is not None:
            os.chdir(cwd)
        with mock.patch("sys.stdin", io.StringIO(stdin_text)), \
                mock.patch("sys.stdout", out), \
                contextlib.redirect_stderr(err):
            code = scope_mcp.main(argv)
    finally:
        if cwd is not None:
            os.chdir(prev_cwd)
    replies = [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]
    return code, replies


def _tool_result(reply: dict) -> object:
    return json.loads(reply["result"]["content"][0]["text"])


class ScopeMCPCwdTest(helpers.MemoryCase):
    def setUp(self) -> None:
        super().setUp()
        self.alpha = self.root / "repos" / "alpha"
        self.alpha_sub = self.alpha / "sub"
        self.alpha_nested_pkg = self.alpha_sub / "pkg"
        self.alpha_other = self.alpha / "other"
        self.alpha_wt = self.root / "worktrees" / "alpha-wt"
        self.beta = self.root / "repos" / "beta"
        self.unregistered = self.root / "unregistered"
        for directory in (self.alpha_nested_pkg, self.alpha_other, self.beta, self.unregistered):
            directory.mkdir(parents=True)
        self.alpha_wt.parent.mkdir(parents=True)

        subprocess.run(["git", "init", "-q", str(self.alpha)], check=True)
        subprocess.run(["git", "-C", str(self.alpha), "config", "user.email", "test@example.com"], check=True)
        subprocess.run(["git", "-C", str(self.alpha), "config", "user.name", "Test"], check=True)
        (self.alpha / "README.md").write_text("alpha\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.alpha), "add", "README.md"], check=True)
        subprocess.run(["git", "-C", str(self.alpha), "commit", "-q", "-m", "init"], check=True)
        subprocess.run(["git", "-C", str(self.alpha), "worktree", "add", "-q", "-b", "wt", str(self.alpha_wt)], check=True)

        subprocess.run(["git", "init", "-q", str(self.beta)], check=True)

        self.write_config(
            {"alpha": [str(self.alpha)], "nested": [str(self.alpha_sub)], "beta": [str(self.beta)]},
            extra='[access]\nmode = "full"\n',
        )
        self.ok("chat", "sync")
        conn = self.db()
        store.ensure_schema(conn)
        ensure_view_schema(conn)
        conn.execute("CREATE TABLE IF NOT EXISTS chat_knowledge_origins("
                     "knowledge_id TEXT, version INTEGER, log_id TEXT, start_seq INTEGER, end_seq INTEGER)")
        now = "2026-01-01T00:00:00+00:00"
        for lid, pid, text in (
            ("session:claude_code:a1", "alpha", "alpha secret finding"),
            ("session:claude_code:n1", "nested", "nested secret finding"),
            ("session:claude_code:b1", "beta", "beta secret finding"),
        ):
            conn.execute(
                "INSERT INTO logs(log_id,agent,project,title,cwd,created_at,updated_at,total) VALUES(?,?,?,?,?,?,?,1)",
                (lid, "claude_code", pid, pid, str(self.alpha), now, now),
            )
            body = store.put_body(conn, text)
            conn.execute(
                "INSERT INTO messages VALUES(?,?,?,?,?,?,?,?,?)",
                (lid, 0, "talk", now, "src", "0", f"uid-{lid}", body, len(text)),
            )
            _ensure_leaves(conn, lid)
        conn.execute("INSERT INTO chat_knowledge_origins VALUES('k-alpha', 1, 'session:claude_code:a1', 0, 0)")
        conn.execute("INSERT INTO chat_knowledge_origins VALUES('k-beta', 1, 'session:claude_code:b1', 0, 0)")
        conn.commit()

    def test_empty_scope_and_empty_own_log_never_leak(self):
        conn = self.db()
        empty_server = mcp.MemoryMCP(None, own_log="", scope="empty", project=None)
        self.assertEqual(empty_server.call("memory_logs", {}), [])
        self.assertEqual(empty_server.call("memory_search", {"query": "secret"}), [])
        self.assertEqual(empty_server.call("memory_search", {"query": "secret", "log": "session:claude_code:a1"}),
                         {"error": "範囲外"})
        self.assertEqual(empty_server.call("memory_view", {"log": "session:claude_code:a1"}), {"error": "範囲外"})
        self.assertEqual(empty_server.call("memory_zoom", {"log": "session:claude_code:a1", "id": 0, "n": 1}),
                         {"error": "範囲外"})
        self.assertEqual(empty_server.call("memory_date", {"log": "session:claude_code:a1", "id": 0}),
                         {"error": "範囲外"})
        self.assertEqual(empty_server.call("memory_origin", {"knowledge_id": "k-alpha"}), {"error": "範囲外"})

        conn.execute("INSERT INTO logs(log_id,agent,project,title,cwd,created_at,updated_at,total) "
                     "VALUES('', 'pi', 'beta', 'blank', NULL, 'now', 'now', 1)")
        blank_body = store.put_body(conn, "blank-secret")
        conn.execute("INSERT INTO messages VALUES('', 0, 'talk', 'now', 'src', '0', 'uid-blank', ?, 12)", (blank_body,))
        conn.commit()
        proj_server = mcp.MemoryMCP(conn, own_log="", scope="project", project="alpha")
        self.assertEqual([item["log_id"] for item in proj_server.call("memory_logs", {})], ["session:claude_code:a1"])
        self.assertEqual([item["log_id"] for item in proj_server.call("memory_search", {"query": "secret"})],
                         ["session:claude_code:a1"])

    def test_cwd_scope_resolves_longest_path_and_git_worktree_and_isolates_projects(self):
        calls = [
            ("memory_logs", {}),
            ("memory_search", {"query": "secret"}),
            ("memory_view", {"log": "session:claude_code:b1"}),
            ("memory_zoom", {"log": "session:claude_code:b1", "id": 0, "n": 1}),
            ("memory_date", {"log": "session:claude_code:b1", "id": 0}),
            ("memory_origin", {"knowledge_id": "k-beta"}),
            ("memory_origin", {"knowledge_id": "k-alpha"}),
        ]
        # Nested path selects longest registered path (`nested`), excluding parent `alpha`.
        code, replies = _mcp_calls(["--scope", "cwd", "--cwd", str(self.alpha_nested_pkg)], calls[:2])
        self.assertEqual(code, 0)
        self.assertEqual([r["log_id"] for r in _tool_result(replies[1])], ["session:claude_code:n1"])
        self.assertEqual([r["log_id"] for r in _tool_result(replies[2])], ["session:claude_code:n1"])

        # When alpha and nested share the same git common-dir, an external worktree fails closed.
        code, wt_ambig = _mcp_calls(["--scope", "cwd"], calls[:2], cwd=str(self.alpha_wt))
        self.assertEqual(code, 0)
        self.assertEqual(_tool_result(wt_ambig[1]), [])
        self.assertEqual(_tool_result(wt_ambig[2]), [])

        # When alpha uniquely owns the git common-dir, both alpha/other and alpha-wt resolve alpha and isolate beta.
        self.write_config(
            {"alpha": [str(self.alpha)], "beta": [str(self.beta)]},
            extra='[access]\nmode = "full"\n',
        )
        for label, target in (("alpha-other", self.alpha_other), ("alpha-wt", self.alpha_wt)):
            with self.subTest(label=label):
                code, replies = _mcp_calls(["--scope", "cwd"], calls, cwd=str(target))
                self.assertEqual(code, 0)
                self.assertEqual([r["log_id"] for r in _tool_result(replies[1])], ["session:claude_code:a1"])
                self.assertEqual([r["log_id"] for r in _tool_result(replies[2])], ["session:claude_code:a1"])
                for idx in (3, 4, 5, 6):
                    self.assertEqual(_tool_result(replies[idx]), {"error": "範囲外"})
                self.assertEqual(_tool_result(replies[7])[0]["log_id"], "session:claude_code:a1")

    def test_cwd_scope_fails_closed_on_unregistered_ambiguous_or_missing_config_without_db_or_lock(self):
        calls = [
            ("memory_logs", {}),
            ("memory_search", {"query": "secret"}),
            ("memory_view", {"log": "session:claude_code:a1"}),
            ("memory_origin", {"knowledge_id": "k-alpha"}),
        ]
        # Even with access.mode = "full" AND WriterLock held AND no DB file, unregistered cwd returns empty.
        (self.home / "cos.sqlite3").unlink()
        with db.WriterLock(self.home / "lock"):
            code, replies = _mcp_calls(["--scope", "cwd"], calls, cwd=str(self.unregistered))
        self.assertEqual(code, 0)
        self.assertFalse((self.home / "cos.sqlite3").exists())
        self.assertEqual(_tool_result(replies[1]), [])
        self.assertEqual(_tool_result(replies[2]), [])
        self.assertEqual(_tool_result(replies[3]), {"error": "範囲外"})
        self.assertEqual(_tool_result(replies[4]), {"error": "範囲外"})

        # Ambiguous git common-dir across two registered projects also fails closed.
        second_wt = self.root / "worktrees" / "alpha-wt-2"
        subprocess.run(["git", "-C", str(self.alpha), "worktree", "add", "-q", "-b", "wt2", str(second_wt)], check=True)
        self.write_config(
            {"alpha": [str(self.alpha)], "alpha-dup": [str(second_wt)], "beta": [str(self.beta)]},
            extra='[access]\nmode = "full"\n',
        )
        third_wt = self.root / "worktrees" / "alpha-wt-3"
        subprocess.run(["git", "-C", str(self.alpha), "worktree", "add", "-q", "-b", "wt3", str(third_wt)], check=True)
        code, replies = _mcp_calls(["--scope", "cwd"], calls[:3], cwd=str(third_wt))
        self.assertEqual(code, 0)
        self.assertEqual(_tool_result(replies[1]), [])
        self.assertEqual(_tool_result(replies[2]), [])
        self.assertEqual(_tool_result(replies[3]), {"error": "範囲外"})

        # Missing memory.toml also fails closed.
        (self.home / "memory.toml").unlink()
        code, replies = _mcp_calls(["--scope", "cwd"], calls[:2], cwd=str(self.alpha))
        self.assertEqual(code, 0)
        self.assertEqual(_tool_result(replies[1]), [])
        self.assertEqual(_tool_result(replies[2]), [])


class HookCliAllAgentsTest(helpers.MemoryCase):
    def setUp(self) -> None:
        super().setUp()
        self.project_dir = self.root / "project"
        self.project_dir.mkdir()
        # Pre-populate realistic user global settings that must survive install + uninstall.
        (self.user_home / ".claude.json").write_text(json.dumps({
            "userID": "keep-user",
            "mcpServers": {"user-mcp": {"type": "stdio", "command": "keep", "args": []}},
        }), encoding="utf-8")
        (self.user_home / ".claude").mkdir()
        (self.user_home / ".claude" / "settings.json").write_text(json.dumps({
            "model": "keep",
            "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo stop"}]}]},
        }), encoding="utf-8")
        (self.user_home / ".codex").mkdir()
        (self.user_home / ".codex" / "config.toml").write_text(
            'model = "keep"\n[mcp_servers.user-mcp]\ncommand = "keep"\nargs = []\n',
            encoding="utf-8",
        )
        (self.user_home / ".codex" / "hooks.json").write_text(json.dumps({
            "hooks": {"OtherEvent": [{"hooks": [{"type": "command", "command": "echo keep"}]}]},
        }), encoding="utf-8")
        (self.user_home / ".pi" / "agent").mkdir(parents=True)
        (self.user_home / ".pi" / "agent" / "settings.json").write_text(json.dumps({
            "theme": "dark",
            "extensions": ["/user/ext.ts"],
        }), encoding="utf-8")
        (self.user_home / ".pi" / "agent" / "mcp.json").write_text(json.dumps({
            "mcpServers": {"user-mcp": {"command": "keep", "args": []}},
        }), encoding="utf-8")

    def _run_dispatch(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = dispatcher.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_global_install_status_broken_path_and_uninstall_for_all_agents(self):
        for agent in ("claude", "codex", "pi"):
            with self.subTest(agent=agent):
                code, out, err = self._run_dispatch("hook", "install", agent)
                self.assertEqual(code, 0, err)
                self.assertIn(f"hook install: agent={agent}", out)
                self.assertIn("scope=cwd", out)

                code, status_out, err = self._run_dispatch("hook", "status", agent)
                self.assertEqual(code, 0, err)
                self.assertIn(f"hook status: agent={agent} installed=yes mcp=yes scope=cwd", status_out)
                self.assertNotIn("broken=", status_out)

                if agent == "claude":
                    claude_mcp = json.loads((self.user_home / ".claude.json").read_text())["mcpServers"]["cos-memory"]
                    self.assertEqual(claude_mcp["args"], ["-m", "cos_memory.chat.scope_mcp", "--scope", "cwd"])
                    claude_hooks = json.loads((self.user_home / ".claude/settings.json").read_text())["hooks"]
                    cmd = claude_hooks["SessionStart"][0]["hooks"][0]["command"]
                    self.assertIn("--entry-role worker", cmd)
                    self.assertIn("--memory-scope cwd", cmd)
                    self.assertIn("--global-hook", cmd)
                elif agent == "codex":
                    hooks = json.loads((self.user_home / ".codex/hooks.json").read_text())["hooks"]
                    cmd = hooks["UserPromptSubmit"][0]["hooks"][0]["command"]
                    self.assertIn("--entry-role worker", cmd)
                    self.assertIn("--memory-scope cwd", cmd)
                    self.assertIn("--global-hook", cmd)
                else:
                    pi_mcp = json.loads((self.user_home / ".pi/agent/mcp.json").read_text())["mcpServers"]["cos-memory"]
                    self.assertEqual(pi_mcp["args"], ["-m", "cos_memory.chat.scope_mcp", "--scope", "cwd"])

                # Simulate broken executable path in MCP config -> status detects broken=mcp.
                if agent == "claude":
                    p = self.user_home / ".claude.json"
                    d = json.loads(p.read_text())
                    d["mcpServers"]["cos-memory"]["command"] = "/nonexistent/cos-python"
                    p.write_text(json.dumps(d))
                elif agent == "codex":
                    p = self.user_home / ".codex/config.toml"
                    p.write_text(p.read_text().replace(sys.executable, "/nonexistent/cos-python"))
                else:
                    p = self.user_home / ".pi/agent/mcp.json"
                    d = json.loads(p.read_text())
                    d["mcpServers"]["cos-memory"]["command"] = "/nonexistent/cos-python"
                    p.write_text(json.dumps(d))

                code, broken_out, _ = self._run_dispatch("hook", "status", agent)
                self.assertEqual(code, 0)
                self.assertIn("broken=mcp", broken_out)
                self.assertIn("実行パス切れ: /nonexistent/cos-python", broken_out)

                # Uninstall removes only COS entries and preserves all user settings.
                code, uninst_out, err = self._run_dispatch("hook", "uninstall", agent)
                self.assertEqual(code, 0, err)
                self.assertIn("removed=yes hook=yes mcp=yes", uninst_out)
                code, after_out, _ = self._run_dispatch("hook", "status", agent)
                self.assertEqual(code, 0)
                self.assertEqual(after_out.strip(), f"hook status: agent={agent} installed=no mcp=no")

        # Confirm user settings remain intact after uninstalling all 3.
        claude_cfg = json.loads((self.user_home / ".claude.json").read_text())
        self.assertEqual(claude_cfg["userID"], "keep-user")
        self.assertEqual(list(claude_cfg["mcpServers"]), ["user-mcp"])
        claude_settings = json.loads((self.user_home / ".claude/settings.json").read_text())
        self.assertEqual(claude_settings, {"model": "keep", "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo stop"}]}]}})
        codex_toml = (self.user_home / ".codex/config.toml").read_text()
        self.assertIn('model = "keep"', codex_toml)
        self.assertIn("[mcp_servers.user-mcp]", codex_toml)
        self.assertNotIn("cos-memory", codex_toml)
        pi_settings = json.loads((self.user_home / ".pi/agent/settings.json").read_text())
        self.assertEqual(pi_settings, {"theme": "dark", "extensions": ["/user/ext.ts"]})
        pi_mcp = json.loads((self.user_home / ".pi/agent/mcp.json").read_text())
        self.assertEqual(list(pi_mcp["mcpServers"]), ["user-mcp"])

    def test_project_dir_install_omits_global_hook_and_prevalidates_collisions(self):
        for agent in ("claude", "codex", "pi"):
            with self.subTest(agent=agent):
                proj = self.project_dir / agent
                proj.mkdir()
                code, out, err = self._run_dispatch("hook", "install", agent, "--project-dir", str(proj))
                self.assertEqual(code, 0, err)
                self.assertIn("scope=cwd", out)
                code, st_out, _ = self._run_dispatch("hook", "status", agent, "--project-dir", str(proj))
                self.assertEqual(code, 0)
                self.assertIn("installed=yes mcp=yes scope=cwd", st_out)
                if agent == "claude":
                    cmd = json.loads((proj / ".claude/settings.local.json").read_text())["hooks"]["SessionStart"][0]["hooks"][0]["command"]
                    self.assertNotIn("--global-hook", cmd)
                elif agent == "codex":
                    cmd = json.loads((proj / ".codex/hooks.json").read_text())["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"]
                    self.assertNotIn("--global-hook", cmd)
                code, un_out, _ = self._run_dispatch("hook", "uninstall", agent, "--project-dir", str(proj))
                self.assertEqual(code, 0)
                self.assertIn("removed=yes hook=yes mcp=yes", un_out)

        # Collision on MCP server leaves hook file uncreated/untouched.
        coll = self.project_dir / "collision"
        coll.mkdir()
        (coll / ".mcp.json").write_text(json.dumps({"mcpServers": {"cos-memory": {"command": "user", "args": []}}}))
        code, _, err = self._run_dispatch("hook", "install", "claude", "--project-dir", str(coll))
        self.assertEqual(code, 2)
        self.assertIn("already in use", err)
        self.assertFalse((coll / ".claude/settings.local.json").exists())


if __name__ == "__main__":
    unittest.main()
