"""Tests for Memory entry hooks, MCP/scope verification, Codex trust fallback, and Pi extension."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from cos_command import start as cos_start
from cos_memory.chat import entry
from cos_memory.chat.entry import claude_settings, get_context, hook_mode, hook_output, log_id, mcp_config
from cos_orchestrator import projects, start as orch_start

ROOT = Path(__file__).resolve().parents[2]
EXTENSION = (ROOT / "src" / "cos_memory" / "chat" / "cos-memory.ts").as_uri()


class MemoryEntryUnitTest(unittest.TestCase):
    def setUp(self):
        self._home = TemporaryDirectory()
        self.addCleanup(self._home.cleanup)
        home = Path(self._home.name)
        self._env = patch.dict(os.environ, {
            "HOME": str(home),
            "COS_HOME": str(home / ".cos"),
            "COS_WORKSPACE": str(home / "COS"),
            "COS_MEMORY_HOME": str(home / ".cos"),
        })
        self._env.start()
        self.addCleanup(self._env.stop)

    @staticmethod
    def _make_db(path: Path, rows):
        conn = sqlite3.connect(path)
        conn.execute("CREATE TABLE messages(log_id TEXT,seq INTEGER,occurred_at TEXT,source_id TEXT,source_uid TEXT)")
        conn.executemany("INSERT INTO messages VALUES(?,?,?,?,?)", rows)
        conn.commit()
        conn.close()

    @staticmethod
    def _run(_argv, **_kwargs):
        return subprocess.CompletedProcess([], 0, "", "")

    def test_hook_modes_and_wire_shapes(self):
        self.assertEqual(hook_mode({"hook_event_name": "SessionStart", "source": "startup"}), "full")
        self.assertEqual(hook_mode({"hook_event_name": "SessionStart", "source": "resume"}), "refresh")
        self.assertEqual(hook_mode({"hook_event_name": "UserPromptSubmit"}), "delta")
        self.assertEqual(hook_mode({"hook_event_name": "PreCompact"}), "refresh")
        for event_name in ("SessionStart", "UserPromptSubmit"):
            output = entry._hook_result({"hook_event_name": event_name}, "synthetic")
            self.assertEqual(output, {"hookSpecificOutput": {"hookEventName": event_name, "additionalContext": "synthetic"}})

        with TemporaryDirectory() as tmp:
            precompact = hook_output({"agent": "claude_code", "session_id": "s", "hook_event_name": "PreCompact"},
                                     run=self._run, mcp_call=lambda *_a: [], state_home=Path(tmp))
            self.assertIn("memory_view", precompact)

    def test_sync_precedes_view_and_settings_generation(self):
        calls = []

        def run(argv, **kwargs):
            calls.append(argv)
            return subprocess.CompletedProcess(argv, 0, stdout="<memory>view</memory>" if "view" in argv else "", stderr="")

        with TemporaryDirectory() as tmp:
            got = get_context({"agent": "claude_code", "session_id": "s-1"}, run=run,
                              mcp_call=lambda *_a: [], state_home=Path(tmp))
        self.assertEqual(got, "<memory>view</memory>")
        self.assertEqual(calls[0][-2:], ["chat", "sync"])
        self.assertEqual(calls[1][5], "session:claude_code:s-1")
        self.assertEqual(log_id("pi", "session"), "session:pi:session")
        settings = claude_settings(["python3", "-m", "cos_memory.chat.entry", "--hook", "--agent", "claude_code"])
        self.assertEqual(set(settings["hooks"]), {"SessionStart", "UserPromptSubmit", "PreCompact"})
        self.assertEqual(mcp_config("session:claude_code:s")["mcpServers"]["cos-memory"]["args"],
                         ["-m", "cos_memory", "chat", "mcp", "--log", "session:claude_code:s"])

    def test_delta_cursor_resequence_concurrency_and_entry_policy(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            db = root / "memory.sqlite"
            rows = [
                ("other", 0, "2025-02-02T00:00:00Z", "source-a", "uid-a"),
                ("other", 1, "2025-02-03T00:00:00Z", "source-a", "uid-b"),
                ("session:pi:self", 0, "2025-02-02T00:00:00Z", "own-source", "own-uid"),
            ]
            self._make_db(db, rows)
            zoomed = []

            def mcp(_own, name, args):
                if name == "memory_logs":
                    return [{"log_id": "other", "total": 2}, {"log_id": "session:pi:self", "total": 1}]
                zoomed.append((args["log"], args["id"]))
                return {"content": {"text": f"body-at-{args['id']}"}}

            event = {"agent": "pi", "session_id": "self", "mode": "full"}
            get_context(event, run=self._run, mcp_call=mcp, state_home=root, database=db)
            event["mode"] = "delta"
            conn = sqlite3.connect(db)
            conn.execute("INSERT INTO messages VALUES(?,?,?,?,?)", ("other", 2, "2025-02-01T00:00:00Z", "source-a", "uid-late"))
            conn.execute("UPDATE messages SET seq=3 WHERE source_uid='uid-b'")
            conn.execute("UPDATE messages SET seq=2 WHERE source_uid='uid-a'")
            conn.execute("UPDATE messages SET seq=0 WHERE source_uid='uid-late'")
            conn.commit()
            conn.close()
            delta = get_context(event, run=self._run, mcp_call=mcp, state_home=root, database=db)
            self.assertEqual(zoomed, [("other", 0)])
            self.assertIn("body-at-0", delta)
            self.assertEqual(get_context(event, run=self._run, mcp_call=mcp, state_home=root, database=db), "")

            # Atomic cursor permissions and concurrency serialization.
            cursor_file = entry.cursor_path("self", home=root)
            self.assertEqual(cursor_file.stat().st_mode & 0o777, 0o600)
            conn = sqlite3.connect(db)
            conn.execute("INSERT INTO messages VALUES(?,?,?,?,?)", ("other", 4, "2025-02-04T00:00:00Z", "source-a", "uid-d"))
            conn.commit()
            conn.close()
            delivered = []
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(
                    lambda _: get_context(event, run=self._run, mcp_call=mcp, state_home=root, database=db,
                                          deliver=delivered.append),
                    range(2),
                ))
            self.assertEqual(sum(bool(r) for r in results), 1)
            self.assertEqual(sorted(delivered), ["", "other 4|body-at-4"])

        cos_home = Path(os.environ["COS_HOME"])
        cos_home.mkdir(parents=True)
        (cos_home / "config.toml").write_text('[memory_entry.project]\nview = false\nmap = true\ndelta = false\nmap_limit = 3\n',
                                            encoding="utf-8")
        self.assertEqual(entry.entry_policy({"entry_role": "project"}),
                         {"view": False, "map": True, "delta": False, "map_limit": 3})


class OrchestratorMemoryWiringTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.cos_home = self.root / "cos"
        self.cos_ws = self.root / "workspace"
        self.cos_home.mkdir()
        (self.cos_ws / "projects" / "alpha").mkdir(parents=True)
        (self.cos_home / "config.toml").write_text('[default]\nagent = "pi"\n', encoding="utf-8")
        self.repo = self.root / "repo"
        self.repo.mkdir()
        (self.cos_ws / "projects" / "alpha" / "project.md").write_text(
            f"# Alpha\n- ルート: {self.repo}\n", encoding="utf-8")
        (self.cos_home / "memory.toml").write_text(
            f'[[projects]]\nid = "memory-alpha"\npaths = ["{self.repo}"]\nscope = "project"\n',
            encoding="utf-8",
        )
        self.env = {"HOME": str(self.root), "COS_HOME": str(self.cos_home), "COS_WORKSPACE": str(self.cos_ws)}

    def test_managed_memory_config_installs_scoped_mcp_with_cos_home_and_workspace_and_verifies(self):
        workdir = self.cos_ws / "projects" / "alpha"
        for agent, mcp_rel in (("pi", ".pi/mcp.json"), ("claude", ".mcp.json")):
            with self.subTest(agent=agent):
                proj_work = workdir if agent == "pi" else self.cos_ws / "projects" / "alpha-claude"
                proj_work.mkdir(parents=True, exist_ok=True)
                status = orch_start.managed_memory_config(
                    proj_work, agent, project="alpha", memory_project="memory-alpha", install=True, env=self.env)
                self.assertTrue(status.enabled)
                mcp = json.loads((proj_work / mcp_rel).read_text(encoding="utf-8"))["mcpServers"]["cos-memory"]
                self.assertEqual(mcp["args"], ["-m", "cos_memory.chat.scope_mcp", "--scope", "project", "--project", "memory-alpha"])
                self.assertEqual(mcp["env"], {
                    "COS_MEMORY_HOME": str(self.cos_home),
                    "COS_HOME": str(self.cos_home),
                    "COS_WORKSPACE": str(self.cos_ws),
                })

        # Scope mismatch fails closed without overwriting.
        (workdir / ".pi" / "mcp.json").write_text(json.dumps({
            "mcpServers": {"cos-memory": {"command": "python3", "args": ["-m", "cos_memory.chat.scope_mcp", "--scope", "full"], "env": {}}}
        }), encoding="utf-8")
        with self.assertRaises(ValueError):
            orch_start.verify_project_memory(workdir, "pi", "memory-alpha", self.env)

        # Claude .claude/settings.local.json is also verified (including COS_WORKSPACE hook token).
        claude_work = self.cos_ws / "projects" / "alpha-claude"
        local_settings = claude_work / ".claude" / "settings.local.json"
        local_settings.parent.mkdir(parents=True, exist_ok=True)
        local_settings.write_text(json.dumps({
            "mcpServers": {"cos-memory": {"command": "python3", "args": ["-m", "cos_memory.chat.scope_mcp", "--scope", "full"], "env": {}}}
        }), encoding="utf-8")
        with self.assertRaises(ValueError):
            orch_start.verify_project_memory(claude_work, "claude", "memory-alpha", self.env)
        local_settings.unlink()
        (claude_work / ".claude" / "settings.json").write_text(json.dumps({
            "hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": f"COS_HOME={self.cos_home} COS_MEMORY_HOME={self.cos_home} COS_WORKSPACE=/wrong/ws python3 -m cos_memory.chat.entry --memory-scope project --memory-project memory-alpha"}]}]}
        }), encoding="utf-8")
        with self.assertRaises(ValueError):
            orch_start.verify_project_memory(claude_work, "claude", "memory-alpha", self.env)

    def test_codex_trust_pending_falls_back_to_prompt_snapshot_until_trusted(self):
        (self.cos_home / "config.toml").write_text('[default]\nagent = "codex"\n', encoding="utf-8")
        workdir = self.cos_ws / "projects" / "alpha"
        fake_adapter = Mock()
        fake_adapter.start.return_value = Mock(status="known", session="s1", handle=None, kind="chat", stdout="", stderr="")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                patch("cos_orchestrator.start.memory_startup_fallback", return_value="FALLBACK-SNAPSHOT") as fallback:
            code = cos_start.main(
                ["--project", "alpha"], env=self.env, adapter_for=lambda _h: fake_adapter,
                sessions=lambda: {}, orca_folder=lambda _p: None,
                trust_probe=lambda _w, _cmd: False,
            )
        self.assertEqual(code, 0, err.getvalue())
        fallback.assert_called_once()
        prompt_pending = fake_adapter.start.call_args.args[0].prompt
        self.assertIn("FALLBACK-SNAPSHOT", prompt_pending)
        self.assertIn("Codex の作業フォルダ信頼・hook/MCP 承認が未確認のため project 設定からの記憶入口は未確定", prompt_pending)
        self.assertIn("このセッション内から `cos start` を再実行せず", prompt_pending)
        self.assertNotIn("memory.toml", prompt_pending)
        self.assertIn("/hooks", err.getvalue())
        self.assertIn("再度 `cos start` を実行する", err.getvalue())
        self.assertTrue((workdir / ".codex" / "hooks.json").is_file())
        self.assertTrue((workdir / ".codex" / "config.toml").is_file())

        fake_adapter.reset_mock()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), \
                patch("cos_orchestrator.start.memory_startup_fallback") as fallback:
            code = cos_start.main(
                ["--project", "alpha", "--new"], env=self.env, adapter_for=lambda _h: fake_adapter,
                sessions=lambda: {}, orca_folder=lambda _p: None,
                trust_probe=lambda _w, _cmd: True,
            )
        self.assertEqual(code, 0)
        fallback.assert_not_called()
        prompt_trusted = fake_adapter.start.call_args.args[0].prompt
        self.assertIn("Codex の project hook", prompt_trusted)
        self.assertIn("MCP が未接続の場合は利用者に作業フォルダの信頼と `cos-memory` MCP 承認を案内する", prompt_trusted)
        self.assertNotIn("承認してください", prompt_trusted)
        for tool_name in ("memory_view", "memory_logs", "memory_search", "memory_zoom", "memory_date", "memory_origin"):
            self.assertIn(tool_name, prompt_trusted)

    def test_antigravity_uses_memory_startup_fallback_without_touching_gemini_home(self):
        workdir = self.cos_ws / "projects" / "alpha"
        gemini_home = self.root / ".gemini"
        fake_adapter = Mock()
        fake_adapter.launch_argv.return_value = ["orca", "agent", "launch", "--agent", "antigravity"]
        fake_adapter.start.return_value = Mock(status="known", session="s1", handle=None, kind="chat", stdout="", stderr="")

        # 1. --print runs read-only with print_mode=True snapshot before any launches.
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = cos_start.main(
                ["--project", "alpha", "--agent", "antigravity", "--print"], env=self.env,
                adapter_for=lambda _h: fake_adapter, sessions=lambda: {}, orca_folder=lambda _p: None,
            )
        self.assertEqual(code, 0)
        payload = json.loads(out.getvalue())
        self.assertIn("COS Memory hook/prompt fallback", payload["prompt"])
        self.assertFalse(gemini_home.exists())

        # 2. [functions.default] = "antigravity" + project scope
        (self.cos_home / "config.toml").write_text('[functions.default]\nagent = "antigravity"\n', encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), \
                patch("cos_orchestrator.start.memory_startup_fallback", return_value="AGY-PROJECT-SNAPSHOT") as fallback:
            code = cos_start.main(
                ["--project", "alpha"], env=self.env, adapter_for=lambda _h: fake_adapter,
                sessions=lambda: {}, orca_folder=lambda _p: None,
            )
        self.assertEqual(code, 0)
        fallback.assert_called_once()
        self.assertEqual(fallback.call_args.args, ("project", "memory-alpha"))
        self.assertEqual(fallback.call_args.kwargs.get("print_mode"), False)
        req = fake_adapter.start.call_args.args[0]
        self.assertEqual(req.agent, "antigravity")
        self.assertIn("AGY-PROJECT-SNAPSHOT", req.prompt)
        self.assertFalse(gemini_home.exists())
        self.assertFalse((workdir / ".agents").exists())

        # 3. [functions.orchestrator] = "antigravity" + global scope
        fake_adapter.reset_mock()
        (self.cos_home / "config.toml").write_text('[functions.orchestrator]\nagent = "antigravity"\n', encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), \
                patch("cos_orchestrator.start.memory_startup_fallback", return_value="AGY-FULL-SNAPSHOT") as fallback:
            code = cos_start.main(
                ["--global"], env=self.env, adapter_for=lambda _h: fake_adapter,
                sessions=lambda: {}, orca_folder=lambda _p: None,
            )
        self.assertEqual(code, 0)
        fallback.assert_called_once()
        self.assertEqual(fallback.call_args.args, ("full", None))
        self.assertIn("AGY-FULL-SNAPSHOT", fake_adapter.start.call_args.args[0].prompt)
        self.assertFalse(gemini_home.exists())

        # 4. Unmapped project in memory.toml must NOT inject full fallback.
        fake_adapter.reset_mock()
        (self.cos_home / "memory.toml").write_text('[[projects]]\nid = "other"\npaths = ["/tmp/other"]\nscope = "project"\n', encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), \
                patch("cos_orchestrator.start.memory_startup_fallback") as fallback:
            code = cos_start.main(
                ["--project", "alpha", "--agent", "antigravity", "--new"], env=self.env,
                adapter_for=lambda _h: fake_adapter, sessions=lambda: {}, orca_folder=lambda _p: None,
            )
        self.assertEqual(code, 0)
        fallback.assert_not_called()


@unittest.skipUnless(shutil.which("node"), "Node.js is required for the Pi extension contract test")
class PiMemoryExtensionTest(unittest.TestCase):
    def test_pi_extension_detects_cos_workspace_projects_and_worker_delta_off(self):
        script = f'''
import extension, {{ projectContext }} from "{EXTENSION}";
const projected = projectContext([
  {{ role: "user", content: "[COS Memory view]\\nold" }},
  {{ role: "user", content: "now" }},
  {{ role: "toolResult", content: "tool" }},
], "new");
if (projected.length !== 3 || !projected[0].content.includes("new")) throw new Error("projection mismatch");

const handlers = new Map();
const events = [];
const mcpArgsList = [];
const pi = {{
  on: (name, handler) => handlers.set(name, handler),
  exec: async (_command, args) => {{
    if (args.includes("--policy")) return {{ code: 0, stdout: JSON.stringify({{view:true,map:true,delta:true,map_limit:20}}) }};
    if (args.includes("--event")) {{
      events.push(JSON.parse(args[args.indexOf("--event") + 1]));
      return {{ code: 0, stdout: JSON.stringify({{context: "<memory>view</memory>"}}) }};
    }}
    return {{ code: 0, stdout: "", stderr: "" }};
  }},
  registerMcpServer: (_name, server) => mcpArgsList.push(server.args),
}};
extension(pi);
const ctx = {{ sessionManager: {{ getSessionId: () => "pi-s" }} }};
await handlers.get("session_start")({{ reason: "startup" }}, ctx);
await handlers.get("before_agent_start")({{ systemPrompt: "base" }}, ctx);
await handlers.get("context")({{ messages: [{{ role: "user", content: "hi" }}] }}, ctx);
if (events[0].entry_role !== "project" || events[0].memory_scope !== "project" ||
    events[0].memory_project !== "memory-alpha" || !events[0].cos_workspace.endsWith("/COS")) {{
  throw new Error("COS_WORKSPACE project scope detection failed: " + JSON.stringify(events[0]));
}}
if (!mcpArgsList[0].includes("memory-alpha")) throw new Error("MCP scope mismatch");

// Even when readEntry returns an empty initial view, before_agent_start must still register MCP.
const handlersEmpty = new Map();
const mcpEmpty = [];
const piEmpty = {{
  on: (name, handler) => handlersEmpty.set(name, handler),
  exec: async (_command, args) => {{
    if (args.includes("--policy")) return {{ code: 0, stdout: JSON.stringify({{view:true,map:true,delta:true,map_limit:20}}) }};
    if (args.includes("--event")) return {{ code: 0, stdout: JSON.stringify({{context: ""}}) }};
    return {{ code: 0, stdout: "", stderr: "" }};
  }},
  registerMcpServer: (_name, server) => mcpEmpty.push(server.args),
}};
extension(piEmpty);
await handlersEmpty.get("session_start")({{ reason: "startup" }}, ctx);
await handlersEmpty.get("before_agent_start")({{ systemPrompt: "base" }}, ctx);
if (mcpEmpty.length !== 1 || !mcpEmpty[0].includes("memory-alpha")) {{
  throw new Error("MCP must register even when initial context is empty: " + JSON.stringify(mcpEmpty));
}}
'''
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            cos_home = root / ".cos"
            cos_ws = root / "COS"
            project = cos_ws / "projects" / "alpha"
            (project / ".pi").mkdir(parents=True)
            (project / ".pi" / "mcp.json").write_text(json.dumps({"mcpServers": {"cos-memory": {
                "args": ["-m", "cos_memory.chat.scope_mcp", "--scope", "project", "--project", "memory-alpha"],
                "env": {"COS_HOME": str(cos_home), "COS_WORKSPACE": str(cos_ws), "COS_MEMORY_HOME": str(cos_home)},
            }}}), encoding="utf-8")
            result = subprocess.run(
                ["node", "--experimental-strip-types", "--input-type=module", "-e", script],
                cwd=project,
                env={**os.environ, "HOME": str(root), "COS_HOME": str(cos_home), "COS_WORKSPACE": str(cos_ws)},
                text=True,
                capture_output=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
