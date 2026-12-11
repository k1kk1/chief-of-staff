"""Tests for Memory entry hooks, MCP/scope verification, Codex trust guidance, and Pi extension."""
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
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from cos_command import start as cos_start
from cos_memory.chat import entry
from cos_memory.chat.entry import claude_settings, get_context, hook_mode, hook_output, log_id
from cos_orchestrator import start as orch_start

ROOT = Path(__file__).resolve().parents[2]
EXTENSION = (ROOT / "src" / "cos_memory" / "chat" / "cos-memory.ts").as_uri()


GLOBAL = {"entry_role": "global", "memory_scope": "full"}


class MemoryEntryUnitTest(unittest.TestCase):
    def setUp(self):
        self._home = TemporaryDirectory()
        self.addCleanup(self._home.cleanup)
        home = Path(self._home.name)
        self._env = patch.dict(os.environ, {
            "HOME": str(home),
            "COS_HOME": str(home / ".cos"),
            "COS_WORKSPACE": str(home / "COS"),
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
            precompact = hook_output({"agent": "claude_code", "session_id": "s", "hook_event_name": "PreCompact", **GLOBAL},
                                     run=self._run, mcp_call=lambda *_a: [], state_home=Path(tmp))
            self.assertIn("memory_view", precompact)

    def test_antigravity_hook_payload_maps_to_full_and_first_invocation_delta(self):
        base = {"agent": "antigravity", "conversationId": "c-1", "memory_scope": "full",
                "workspacePaths": ["/w"], "lastUserInput": "hi"}
        start_event = entry.antigravity_event({**base, "hookEventName": "SessionStart"})
        self.assertEqual((start_event["session_id"], hook_mode(start_event)), ("c-1", "full"))
        self.assertEqual(start_event["memory_scope"], "full")
        self.assertEqual(log_id(start_event["agent"], start_event["session_id"]), "session:antigravity:c-1")
        first = entry.antigravity_event({**base, "hookEventName": "PreInvocation", "invocationNum": 0})
        self.assertEqual(hook_mode(first), "delta")
        self.assertIsNone(entry.antigravity_event({**base, "hookEventName": "PreInvocation", "invocationNum": 2}))
        with self.assertRaises(ValueError):
            entry.antigravity_event({**base, "hookEventName": "Stop"})
        with self.assertRaises(ValueError):
            entry.antigravity_event({"agent": "antigravity", "hookEventName": "SessionStart"})
        self.assertEqual(entry._hook_result(start_event, "VIEW"),
                         {"injectSteps": [{"systemMessage": {"systemMessage": "VIEW"}}]})
        self.assertEqual(entry._hook_result(first, ""), {})
        # Later model calls of the same turn return at once, without syncing.
        out = io.StringIO()
        with contextlib.redirect_stdout(out), patch.object(entry, "hook_output") as called:
            code = entry.main(["--hook", "--agent", "antigravity", "--event",
                               json.dumps({**base, "hookEventName": "PreInvocation", "invocationNum": 1})])
        self.assertEqual((code, out.getvalue().strip()), (0, "{}"))
        called.assert_not_called()

    def test_argument_errors_exit_1_so_hosts_do_not_block(self):
        # Claude Code and Codex treat hook exit code 2 (argparse's default) as "blocked by hook".
        for argv in (["--hook", "--memory-scope", "bogus"], ["--hook", "--unknown-flag"]):
            err = io.StringIO()
            with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as raised:
                entry.main(argv)
            self.assertEqual(raised.exception.code, 1, argv)
            self.assertIn("error:", err.getvalue())

    def _hook_stderr(self) -> tuple[int, str, str]:
        event = json.dumps({"agent": "codex", "session_id": "s-1", "hook_event_name": "SessionStart",
                            "source": "startup", "cwd": "/w"})
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = entry.main(["--hook", "--agent", "codex", "--entry-role", "global", "--memory-scope", "full",
                               "--event", event])
        return code, out.getvalue(), err.getvalue().strip()

    def test_failed_sync_exits_1_with_a_fixed_reason_and_no_values(self):
        # The real `chat sync` stops on a memory.toml or DB the current schema rejects; the hook names the kind
        # of failure in fixed words (and verified version numbers), never the child's text with keys or values.
        cos_home = Path(os.environ["COS_HOME"])
        cos_home.mkdir(mode=0o700)
        (cos_home / "memory.toml").write_text('[legacy]\nsecret = "VALUE-XYZ"\n', encoding="utf-8")
        self.assertEqual(self._hook_stderr(), (1, "", "cos memory entry: CalledProcessError: "
                         "COS Memory の設定（memory.toml）が現行の仕様で読めない。`cos status` で確かめる"))

        root = Path(self._home.name) / "src"
        root.mkdir()
        (cos_home / "memory.toml").write_text(f'[[projects]]\nid = "alpha"\npaths = ["{root}"]\n', encoding="utf-8")
        conn = sqlite3.connect(cos_home / "cos.sqlite3")
        conn.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
        conn.execute("INSERT INTO meta VALUES ('schema_version', '14')")
        conn.commit()
        conn.close()
        before = (cos_home / "cos.sqlite3").read_bytes()
        code, out, err = self._hook_stderr()
        self.assertEqual((code, out), (1, ""))
        self.assertRegex(err, r"^cos memory entry: CalledProcessError: COS Memory の DB の版がこの cos と違う"
                              r"（DB 14・cos \d+）。DB は変えていない$")
        self.assertNotIn(str(cos_home), err)
        self.assertEqual((cos_home / "cos.sqlite3").read_bytes(), before)

    def test_broken_entry_policy_or_event_fails_instead_of_using_defaults(self):
        cos_home = Path(os.environ["COS_HOME"])
        cos_home.mkdir(mode=0o700)
        (cos_home / "config.toml").write_text('[memory_entry.global]\nhints = true\n', encoding="utf-8")
        with self.assertRaises(ValueError):
            entry.entry_policy({"entry_role": "global"})
        self.assertEqual(self._hook_stderr(), (1, "", "cos memory entry: ValueError"))
        with self.assertRaises(ValueError):  # `session` is not another name for session_id
            entry._validate({"agent": "codex", "session": "s-1"})

    def test_unknown_child_failures_show_only_the_exception_type(self):
        for failed in (subprocess.CalledProcessError(1, ["x"], stderr="想定外のエラー: KeyError\nsecret text"),
                       subprocess.CalledProcessError(2, ["x"], stderr="指定が見つからない: secret"),
                       subprocess.CalledProcessError(1, ["x"], stderr=None)):
            with self.subTest(stderr=failed.stderr):
                self.assertEqual(entry._known_failure(failed), "")
        self.assertEqual(entry._known_failure(RuntimeError("memory MCP request failed")), "")

    def test_sync_precedes_view_and_settings_generation(self):
        calls = []

        def run(argv, **kwargs):
            calls.append(argv)
            return subprocess.CompletedProcess(argv, 0, stdout="<memory>view</memory>" if "view" in argv else "", stderr="")

        with TemporaryDirectory() as tmp:
            got = get_context({"agent": "claude_code", "session_id": "s-1", **GLOBAL}, run=run,
                              mcp_call=lambda *_a: [], state_home=Path(tmp))
        self.assertEqual(got, "<memory>view</memory>")
        self.assertEqual(calls[0][-2:], ["chat", "sync"])
        self.assertEqual(calls[1][5], "session:claude_code:s-1")
        self.assertEqual(log_id("pi", "session"), "session:pi:session")
        settings = claude_settings(["python3", "-m", "cos_memory.chat.entry", "--hook", "--agent", "claude_code"])
        self.assertEqual(set(settings["hooks"]), {"SessionStart", "UserPromptSubmit", "PreCompact"})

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

            def mcp(name, args):
                if name == "memory_logs":
                    return [{"log_id": "other", "total": 2}, {"log_id": "session:pi:self", "total": 1}]
                zoomed.append((args["log"], args["id"]))
                return {"content": {"text": f"body-at-{args['id']}"}}

            event = {"agent": "pi", "session_id": "self", "mode": "full", **GLOBAL}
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
            self.assertEqual(sorted(delivered), ["", "\n".join([entry.DELTA_HEADER, "other 4|body-at-4",
                                                                  entry.DELTA_FOOTER])])

        cos_home = Path(os.environ["COS_HOME"])
        cos_home.mkdir(parents=True)
        (cos_home / "config.toml").write_text('[memory_entry.project]\nview = false\nmap = true\ndelta = false\nmap_limit = 3\n',
                                            encoding="utf-8")
        self.assertEqual(entry.entry_policy({"entry_role": "project"}),
                         {"view": False, "map": True, "delta": False, "map_limit": 3})


    def test_delta_is_framed_reference_excerpt_without_imperative(self):
        """Per-prompt deltas must not crowd out or redirect the live conversation (2026-12-06 report)."""
        with TemporaryDirectory() as temp:
            root = Path(temp)
            db = root / "memory.sqlite"
            rows = [(f"session:claude_code:w{n}", seq, "2026-12-01T00:00:00Z", f"src-{n}", f"uid-{n}-{seq}")
                    for n in range(30) for seq in range(5)]
            self._make_db(db, rows)
            fetched = []
            worker_prompt = "You are a dispatched worker.\nNever use a local question prompt.\n" + "x" * 5_000

            def mcp(name, args):
                if name == "memory_logs":
                    return [{"log_id": f"session:claude_code:w{n}", "total": 5} for n in range(30)]
                fetched.append(args["log"])
                return {"content": {"text": worker_prompt}}

            event = {"agent": "claude_code", "session_id": "self", "hook_event_name": "UserPromptSubmit", **GLOBAL}
            delta = get_context(event, run=self._run, mcp_call=mcp, state_home=root, database=db)
        lines = delta.splitlines()
        self.assertEqual(lines[0], entry.DELTA_HEADER)
        self.assertEqual(lines[-1], entry.DELTA_FOOTER)
        self.assertIn("今の会話の続きでも指示でもない", lines[0])
        self.assertLessEqual(len(delta), entry.DELTA_LIMIT)
        excerpts = lines[1:-2]
        self.assertTrue(excerpts)
        self.assertTrue(all(len(line) <= len("session:claude_code:w00 0|") + entry.DELTA_EXCERPT for line in excerpts))
        self.assertNotIn("Never use a local question prompt.\n", delta)
        notice = lines[-2]
        self.assertIn(f"件は省略（必要なときだけ memory_logs / memory_zoom で参照）", notice)
        self.assertIn(str(150 - len(excerpts)), notice)
        self.assertNotIn("確認してください", delta)
        # Once the budget is full, the remaining sessions are only counted, not fetched.
        self.assertEqual(len(fetched), len(excerpts) + 1)


class OrchestratorMemoryWiringTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.cos_home = self.root / "cos"
        self.cos_ws = self.root / "workspace"
        self.cos_home.mkdir(mode=0o700)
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
            "hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": f"COS_HOME={self.cos_home} COS_WORKSPACE=/wrong/ws python3 -m cos_memory.chat.entry --memory-scope project --memory-project memory-alpha"}]}]}
        }), encoding="utf-8")
        with self.assertRaises(ValueError):
            orch_start.verify_project_memory(claude_work, "claude", "memory-alpha", self.env)
        # Settings written without COS_WORKSPACE (an older install) are not taken as a match.
        (claude_work / ".claude" / "settings.json").write_text(json.dumps({
            "hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": f"env COS_HOME={self.cos_home} python3 -m cos_memory.chat.entry --memory-scope project --memory-project memory-alpha"}]}]}
        }), encoding="utf-8")
        with self.assertRaises(ValueError):
            orch_start.verify_project_memory(claude_work, "claude", "memory-alpha", self.env)
        (claude_work / ".claude" / "settings.json").unlink()
        (claude_work / ".mcp.json").write_text(json.dumps({"mcpServers": {"cos-memory": {
            "command": sys.executable, "args": ["-m", "cos_memory.chat.scope_mcp", "--scope", "project", "--project", "memory-alpha"],
            "env": {"COS_HOME": str(self.cos_home)}}}}), encoding="utf-8")
        with self.assertRaises(ValueError):
            orch_start.verify_project_memory(claude_work, "claude", "memory-alpha", self.env)

    def test_antigravity_plugin_is_cos_owned_and_scope_verified(self):
        from cos_memory import hook_install
        workdir = self.cos_ws / "projects" / "alpha"
        status = orch_start.managed_memory_config(
            workdir, "antigravity", project="alpha", memory_project="memory-alpha", install=True, env=self.env)
        self.assertTrue(status.enabled)
        plugin = workdir / ".agents" / "plugins" / "cos-memory"
        self.assertEqual(json.loads((plugin / "plugin.json").read_text(encoding="utf-8")), {"name": "cos-memory"})
        before = {name: (plugin / name).read_bytes() for name in ("plugin.json", "mcp_config.json", "hooks.json")}
        again = orch_start.managed_memory_config(
            workdir, "antigravity", project="alpha", memory_project="memory-alpha", install=True, env=self.env)
        self.assertTrue(again.enabled)
        self.assertEqual(before, {name: (plugin / name).read_bytes() for name in before})
        # Another project ID in the existing plugin fails closed before anything is rewritten.
        with self.assertRaises(ValueError):
            orch_start.verify_project_memory(workdir, "antigravity", "memory-beta", self.env)
        # A plugin file COS did not write is never overwritten.
        (plugin / "hooks.json").write_text('{"mine": {}}', encoding="utf-8")
        with self.assertRaises(hook_install.InstallError):
            orch_start.managed_memory_config(
                workdir, "antigravity", project="alpha", memory_project="memory-alpha", install=True, env=self.env)
        self.assertEqual((plugin / "hooks.json").read_text(encoding="utf-8"), '{"mine": {}}')
        self.assertEqual((plugin / "mcp_config.json").read_bytes(), before["mcp_config.json"])

    def test_codex_trust_pending_starts_without_memory_in_prompt_until_trusted(self):
        (self.cos_home / "config.toml").write_text('[default]\nagent = "codex"\n', encoding="utf-8")
        workdir = self.cos_ws / "projects" / "alpha"
        run = Mock(return_value=subprocess.CompletedProcess([], 0))
        out, err = io.StringIO(), io.StringIO()
        probe = Mock(return_value=False)
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cos_start.main(["--project", "alpha"], env=self.env, run=run, trust_probe=probe)
        self.assertEqual(code, 0, err.getvalue())
        probe.assert_called_once()
        self.assertEqual(probe.call_args.args[0], workdir)
        # Only the agent is run: no Memory sync, and no conversation text or list in the prompt.
        self.assertEqual(run.call_count, 1)
        self.assertEqual(run.call_args.args[0][0], "codex")
        prompt_pending = run.call_args.args[0][-1]
        self.assertNotIn("fallback", prompt_pending)
        self.assertNotIn("[COS Memory", prompt_pending)
        self.assertIn("COS Memory 入口: 未確定。Codex の作業フォルダ信頼・hook/MCP 承認は読み取り専用の確認で", prompt_pending)
        self.assertIn("hook は実行していない", prompt_pending)
        self.assertNotIn("cos start", prompt_pending)
        self.assertNotIn("memory.toml", prompt_pending)
        self.assertIn("/hooks", err.getvalue())
        self.assertIn("再度 `cos start` を実行する", err.getvalue())
        self.assertTrue((workdir / ".codex" / "hooks.json").is_file())
        self.assertTrue((workdir / ".codex" / "config.toml").is_file())

        # Trusted: managed entry only, no snapshot and no approval guidance.
        run.reset_mock()
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = cos_start.main(["--project", "alpha"], env=self.env, run=run,
                                  trust_probe=lambda _w, _cmd: True)
        self.assertEqual(code, 0, err.getvalue())
        prompt_trusted = run.call_args.args[0][-1]
        self.assertIn("Codex の project hook", prompt_trusted)
        self.assertIn("COS Memory 入口: この作業フォルダの project 設定", prompt_trusted)
        self.assertNotIn("未確定", prompt_trusted)
        self.assertNotIn("/hooks", err.getvalue())
        self.assertNotIn("memory_view", prompt_trusted)  # how to use Memory is in the product rules

        # --print never probes; trust stays unconfirmed.
        probe = Mock(side_effect=AssertionError("--print must not probe"))
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cos_start.main(["--project", "alpha", "--print"], env=self.env, run=run, trust_probe=probe)
        self.assertEqual(code, 0, err.getvalue())
        self.assertIn("Codex の作業フォルダ信頼・hook/MCP 承認は--print のため確認していない", json.loads(out.getvalue())["prompt"])
        self.assertIn("--print では Codex の信頼状態を確認していない", err.getvalue())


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
// Earlier turns stay; the memory message sits just before the latest user message.
const history = projectContext([
  {{ role: "user", content: "first" }},
  {{ role: "assistant", content: "answer" }},
  {{ role: "user", content: "[COS Memory view]\\nold" }},
  {{ role: "user", content: "second" }},
  {{ role: "toolResult", content: "tool" }},
], "delta");
if (JSON.stringify(history.map((m) => m.content)) !==
    JSON.stringify(["first", "answer", "[COS Memory view]\\ndelta", "second", "tool"])) {{
  throw new Error("history must be preserved: " + JSON.stringify(history));
}}
if (projectContext([{{ role: "user", content: "a" }}, {{ role: "assistant", content: "b" }}], "").length !== 2) {{
  throw new Error("empty view must keep history");
}}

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
// Next prompt: one delta read per prompt, reused by every LLM request of the run, history kept.
await handlers.get("before_agent_start")({{ systemPrompt: "base" }}, ctx);
const turn = [{{ role: "user", content: "hi" }}, {{ role: "assistant", content: "hello" }}, {{ role: "user", content: "next" }}];
const first = await handlers.get("context")({{ messages: turn }}, ctx);
const second = await handlers.get("context")({{ messages: [...turn, {{ role: "toolResult", content: "t" }}] }}, ctx);
if (events.length !== 2 || events[1].mode !== "delta") throw new Error("delta must be read once per prompt: " + JSON.stringify(events));
if (first.messages.length !== 4 || first.messages[0].content !== "hi" || second.messages.length !== 5) {{
  throw new Error("context must keep earlier turns: " + JSON.stringify(first.messages));
}}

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
                "env": {"COS_HOME": str(cos_home), "COS_WORKSPACE": str(cos_ws)},
            }}}), encoding="utf-8")
            result = subprocess.run(
                ["node", "--experimental-strip-types", "--input-type=module", "-e", script],
                cwd=project,
                env={**os.environ, "HOME": str(root), "COS_HOME": str(cos_home), "COS_WORKSPACE": str(cos_ws)},
                text=True,
                capture_output=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_pi_extension_fails_when_the_entry_policy_cannot_be_read(self):
        script = f'''
import extension from "{EXTENSION}";
const handlers = new Map();
extension({{
  on: (name, handler) => handlers.set(name, handler),
  exec: async (_command, args) => ({{ code: args.includes("--policy") ? 1 : 0, stdout: "" }}),
  registerMcpServer: () => {{}},
}});
let failed = false;
try {{ await handlers.get("session_start")({{ reason: "startup" }}, {{}}); }} catch {{ failed = true; }}
if (!failed) throw new Error("an unreadable policy must not fall back to defaults");
'''
        with TemporaryDirectory() as temp:
            result = subprocess.run(
                ["node", "--experimental-strip-types", "--input-type=module", "-e", script],
                cwd=temp, env={**os.environ, "HOME": temp}, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_pi_extension_uses_mcp_command_then_cos_python_then_python3(self):
        script = f'''
import extension from "{EXTENSION}";
const handlers = new Map();
const execs = [];
const servers = [];
extension({{
  on: (name, handler) => handlers.set(name, handler),
  exec: async (command, args) => {{
    execs.push([command, ...args]);
    return {{ code: 0, stdout: args.includes("--policy")
      ? JSON.stringify({{view:true,map:false,delta:false,map_limit:20}}) : JSON.stringify({{context: ""}}) }};
  }},
  registerMcpServer: (_name, server) => servers.push(server),
}});
const ctx = {{ sessionManager: {{ getSessionId: () => "pi-s" }} }};
await handlers.get("session_start")({{ reason: "startup" }}, ctx);
await handlers.get("before_agent_start")({{ systemPrompt: "base" }}, ctx);
const expected = process.env.EXPECTED_PYTHON;
const runs = execs.map((argv) => argv[argv.indexOf("-m") - 1]);
if (runs.length < 2 || runs.some((python) => python !== expected) || servers[0].command !== expected ||
    execs.some((argv) => argv.join(" ").includes('"python"'))) {{
  throw new Error(JSON.stringify({{ expected, execs, command: servers[0].command }}));
}}
'''
        cases = (("/venv/bin/python", "/env/python", "/venv/bin/python"),
                 (None, "/env/python", "/env/python"),
                 (None, None, "python3"))
        for command, cos_python, expected in cases:
            with self.subTest(command=command, cos_python=cos_python), TemporaryDirectory() as directory:
                root = Path(directory).resolve()
                project = root / "COS" / "projects" / "alpha"
                (project / ".pi").mkdir(parents=True)
                server = {"args": ["-m", "cos_memory.chat.scope_mcp", "--scope", "project", "--project", "alpha"]}
                if command:
                    server["command"] = command
                (project / ".pi" / "mcp.json").write_text(json.dumps({"mcpServers": {"cos-memory": server}}), encoding="utf-8")
                env = {k: v for k, v in os.environ.items() if k != "COS_PYTHON"}
                env.update({"HOME": str(root), "COS_HOME": str(root / ".cos"), "COS_WORKSPACE": str(root / "COS"),
                            "EXPECTED_PYTHON": expected, **({"COS_PYTHON": cos_python} if cos_python else {})})
                result = subprocess.run(
                    ["node", "--experimental-strip-types", "--input-type=module", "-e", script],
                    cwd=project, env=env, text=True, capture_output=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_pi_extension_global_worker_uses_cwd_scope_skips_delta_and_yields_to_workspace_copy(self):
        script = f'''
import extension from "{EXTENSION}";
const handlers = new Map();
const events = [];
const execs = [];
const servers = [];
extension({{
  on: (name, handler) => handlers.set(name, handler),
  exec: async (command, args) => {{
    execs.push([command, ...args]);
    if (args.includes("--policy")) {{
      return {{ code: 0, stdout: JSON.stringify({{ view: true, map: false, delta: false, map_limit: 20 }}) }};
    }}
    if (args.includes("--event")) {{
      events.push(JSON.parse(args[args.indexOf("--event") + 1]));
      return {{ code: 0, stdout: JSON.stringify({{ context: "WORKER-VIEW" }}) }};
    }}
    return {{ code: 0, stdout: "", stderr: "" }};
  }},
  registerMcpServer: (_name, server) => servers.push(server),
}});
const ctx = {{ sessionManager: {{ getSessionId: () => "pi-worker" }} }};
await handlers.get("session_start")({{ reason: "startup" }}, ctx);
await handlers.get("before_agent_start")({{ systemPrompt: "base" }}, ctx);
await handlers.get("before_agent_start")({{ systemPrompt: "base" }}, ctx);
if (events.length !== 1) throw new Error("delta=false must skip second prompt readEntry: " + JSON.stringify(events));
if (events[0].entry_role !== "worker" || events[0].memory_scope !== "cwd" || !events[0].cwd) {{
  throw new Error("worker event mismatch: " + JSON.stringify(events[0]));
}}
if (servers[0].command !== "/global/python" ||
    JSON.stringify(servers[0].args) !== JSON.stringify(["-m", "cos_memory.chat.scope_mcp", "--scope", "cwd"])) {{
  throw new Error("global MCP config mismatch: " + JSON.stringify(servers[0]));
}}
'''
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            (root / ".pi" / "agent").mkdir(parents=True)
            (root / ".pi" / "agent" / "mcp.json").write_text(json.dumps({"mcpServers": {"cos-memory": {
                "type": "stdio",
                "command": "/global/python",
                "args": ["-m", "cos_memory.chat.scope_mcp", "--scope", "cwd"],
                "env": {"COS_HOME": str(root / ".cos")},
            }}}), encoding="utf-8")
            worktree = root / "worktree"
            worktree.mkdir()
            env = {**os.environ, "HOME": str(root), "COS_HOME": str(root / ".cos"), "COS_WORKSPACE": str(root / "COS")}
            result = subprocess.run(
                ["node", "--experimental-strip-types", "--input-type=module", "-e", script],
                cwd=worktree, env=env, text=True, capture_output=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)

            # When cwd/.pi/settings.json has a different cos-memory.ts path, global extension yields cleanly.
            ws = root / "ws-with-other-copy"
            (ws / ".pi").mkdir(parents=True)
            (ws / ".pi" / "settings.json").write_text(json.dumps({
                "extensions": ["/other/install/cos_memory/chat/cos-memory.ts"],
            }), encoding="utf-8")
            yield_script = f'''
import extension from "{EXTENSION}";
const registered = [];
extension({{ on: (n) => registered.push(n), exec: async () => ({{ code: 0, stdout: "" }}), registerMcpServer: () => {{}} }});
if (registered.length !== 0) throw new Error("stale global extension should yield");
'''
            yield_res = subprocess.run(
                ["node", "--experimental-strip-types", "--input-type=module", "-e", yield_script],
                cwd=ws, env=env, text=True, capture_output=True,
            )
            self.assertEqual(yield_res.returncode, 0, yield_res.stderr)


class WorkerCwdEntryTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "home"
        self.cos_home = self.root / "cos"
        self.cos_home.mkdir(mode=0o700)
        self.home.mkdir(mode=0o700)
        self.alpha = self.root / "repos" / "alpha"
        self.alpha_wt = self.root / "worktrees" / "alpha-wt"
        self.unregistered = self.root / "unregistered"
        self.alpha.mkdir(parents=True)
        self.alpha_wt.parent.mkdir(parents=True)
        self.unregistered.mkdir()
        subprocess.run(["git", "init", "-q", str(self.alpha)], check=True)
        subprocess.run(["git", "-C", str(self.alpha), "config", "user.email", "test@example.com"], check=True)
        subprocess.run(["git", "-C", str(self.alpha), "config", "user.name", "Test"], check=True)
        (self.alpha / "README.md").write_text("alpha\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.alpha), "add", "README.md"], check=True)
        subprocess.run(["git", "-C", str(self.alpha), "commit", "-q", "-m", "init"], check=True)
        subprocess.run(["git", "-C", str(self.alpha), "worktree", "add", "-q", "-b", "wt", str(self.alpha_wt)], check=True)
        (self.cos_home / "memory.toml").write_text(
            f'[[projects]]\nid = "alpha"\npaths = ["{self.alpha}"]\nscope = "project"\n\n[access]\nmode = "full"\n',
            encoding="utf-8",
        )
        self._env = patch.dict(os.environ, {
            "HOME": str(self.home),
            "COS_HOME": str(self.cos_home),
            "COS_WORKSPACE": str(self.root / "COS"),
        })
        self._env.start()
        self.addCleanup(self._env.stop)

    def test_cwd_scope_resolves_worktree_and_fails_closed_without_sync(self):
        calls = []

        def run(argv, **kwargs):
            calls.append(argv)
            return subprocess.CompletedProcess(argv, 0, stdout="<memory>VIEW</memory>" if "view" in argv else "", stderr="")

        seen_scopes = []

        with patch("cos_memory.chat.entry._mcp_call", side_effect=lambda *a, **kw: (seen_scopes.append(kw), [])[1]):
            # Worker UserPromptSubmit with default delta=off never runs chat sync.
            res_prompt = hook_output({
                "agent": "claude_code",
                "session_id": "s1",
                "hook_event_name": "UserPromptSubmit",
                "entry_role": "worker",
                "memory_scope": "cwd",
                "global_hook": True,
                "cwd": str(self.alpha_wt),
            }, run=run)
            self.assertEqual(res_prompt, {})
            self.assertEqual(calls, [])

            # SessionStart in registered worktree resolves project=alpha and injects view.
            res_start = hook_output({
                "agent": "claude_code",
                "session_id": "s1",
                "hook_event_name": "SessionStart",
                "source": "startup",
                "entry_role": "worker",
                "memory_scope": "cwd",
                "global_hook": True,
                "cwd": str(self.alpha_wt),
            }, run=run)
            self.assertEqual(res_start, {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "<memory>VIEW</memory>"}})
            self.assertEqual(calls[0][3:5], ["chat", "sync"])
            self.assertEqual(calls[1][3:5], ["chat", "view"])

            # Unregistered cwd fails closed with ZERO syncs even on SessionStart and PreCompact.
            calls.clear()
            for ev in (
                {"hook_event_name": "SessionStart", "source": "startup"},
                {"hook_event_name": "PreCompact"},
            ):
                out = hook_output({
                    "agent": "claude_code",
                    "session_id": "s2",
                    "entry_role": "worker",
                    "memory_scope": "cwd",
                    "global_hook": True,
                    "cwd": str(self.unregistered),
                    **ev,
                }, run=run)
                self.assertEqual(out, "" if ev["hook_event_name"] == "PreCompact" else {})
            self.assertEqual(calls, [])

            # Explicit delta=on for worker runs sync and queries resolved project scope only.
            (self.cos_home / "config.toml").write_text("[memory_entry.worker]\nview = true\nmap = false\ndelta = true\n",
                                                     encoding="utf-8")
            db_path = self.root / "delta.sqlite"
            MemoryEntryUnitTest._make_db(db_path, [("other", 0, "2026-01-01T00:00:00Z", "src", "uid-1")])
            with patch("cos_memory.chat.entry._mcp_call", side_effect=lambda *a, **kw: (seen_scopes.append(kw), [{"log_id": "other", "total": 1}] if a[0] == "memory_logs" else {"content": {"text": "d"}})[1]):
                delta = get_context({
                    "agent": "claude_code",
                    "session_id": "s3",
                    "hook_event_name": "UserPromptSubmit",
                    "entry_role": "worker",
                    "memory_scope": "cwd",
                    "cwd": str(self.alpha_wt),
                }, run=run, state_home=self.root / "state", database=db_path)
            self.assertIn("other 0|d", delta)
            self.assertEqual(seen_scopes[-1]["memory_scope"], "project")
            self.assertEqual(seen_scopes[-1]["memory_project"], "alpha")

    def test_global_hook_suppresses_only_cos_workspace_entries_not_home_or_unrelated_configs(self):
        calls = []

        def run(argv, **kwargs):
            calls.append(argv)
            return subprocess.CompletedProcess(argv, 0, stdout="<memory>VIEW</memory>", stderr="")

        # Unrelated .mcp.json in registered worktree does NOT suppress global hook.
        (self.alpha_wt / ".mcp.json").write_text(json.dumps({"mcpServers": {"other": {"command": "x", "args": []}}}))
        res = hook_output({
            "agent": "claude_code",
            "session_id": "s1",
            "hook_event_name": "SessionStart",
            "source": "startup",
            "entry_role": "worker",
            "memory_scope": "cwd",
            "global_hook": True,
            "cwd": str(self.alpha_wt),
        }, run=run)
        self.assertIn("hookSpecificOutput", res)
        self.assertTrue(calls)

        # $HOME global settings do NOT cause self-suppression when cwd == $HOME.
        (self.home / ".claude").mkdir()
        (self.home / ".claude" / "settings.json").write_text(json.dumps({
            "hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "cos_memory.chat.entry # cos-memory-managed-hook-v1"}]}]},
        }))
        self.assertFalse(entry.has_workspace_entry(str(self.home), "claude_code", home=self.home))

        # Workspace COS settings across all 3 agents suppress global hook (with 0 syncs and empty PreCompact).
        cases = (
            ("claude_code", ".mcp.json", json.dumps({"mcpServers": {"cos-memory": {"args": ["-m", "cos_memory.chat.scope_mcp", "--scope", "project", "--project", "alpha"]}}})),
            ("claude_code", ".claude/settings.local.json", json.dumps({"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "python3 -m cos_memory.chat.entry"}]}]}})),
            ("codex", ".codex/hooks.json", json.dumps({"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "python3 -m cos_memory.chat.entry # cos-memory-managed-hook-v1"}]}]}})),
            ("codex", ".codex/config.toml", '[mcp_servers."cos-memory"]\ncommand = "python3"\nargs = ["-m", "cos_memory.chat.scope_mcp", "--scope", "project", "--project", "alpha"]\n'),
            ("pi", ".pi/mcp.json", json.dumps({"mcpServers": {"cos-memory": {"args": ["-m", "cos_memory.chat.scope_mcp", "--scope", "project", "--project", "alpha"]}}})),
            ("pi", ".pi/settings.json", json.dumps({"extensions": ["/app/cos_memory/chat/cos-memory.ts"]})),
        )
        for idx, (agent, rel, content) in enumerate(cases):
            ws = self.root / f"ws-{idx}"
            target = ws / rel
            target.parent.mkdir(parents=True)
            target.write_text(content, encoding="utf-8")
            with self.subTest(agent=agent, rel=rel):
                calls.clear()
                self.assertEqual(hook_output({
                    "agent": agent,
                    "session_id": f"ws-{idx}",
                    "hook_event_name": "SessionStart",
                    "source": "startup",
                    "entry_role": "worker",
                    "memory_scope": "cwd",
                    "global_hook": True,
                    "cwd": str(ws),
                }, run=run), {})
                self.assertEqual(hook_output({
                    "agent": agent,
                    "session_id": f"ws-{idx}",
                    "hook_event_name": "PreCompact",
                    "entry_role": "worker",
                    "memory_scope": "cwd",
                    "global_hook": True,
                    "cwd": str(ws),
                }, run=run), "")
                self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
