"""Pure synthetic Pi extension tests; no Pi process, user session, or database is started."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
EXTENSION = (ROOT / "src/cos_memory/chat/cos-memory.ts").as_uri()


@unittest.skipUnless(shutil.which("node"), "Node.js is required for the Pi extension contract test")
class PiMemoryExtensionTest(unittest.TestCase):
    def test_worker_disables_per_turn_delta_and_preserves_message_and_tool_history(self):
        script = f'''
import extension from "{EXTENSION}";
const handlers = new Map();
const entryEvents = [];
const pi = {{ on: (name, handler) => handlers.set(name, handler),
  exec: async (_command, args) => {{
    if (args.includes("--policy")) return {{ code: 0, stdout: JSON.stringify({{view:true,map:false,delta:false,map_limit:20}}) }};
    if (args.includes("--event")) {{
      entryEvents.push(JSON.parse(args[args.indexOf("--event") + 1]));
      return {{ code: 0, stdout: JSON.stringify({{context: "startup view"}}) }};
    }}
    return {{ code: 0, stdout: "", stderr: "" }};
  }}, registerMcpServer: () => {{}} }};
extension(pi);
const ctx = {{sessionManager: {{getSessionId: () => "worker-session"}}}};
await handlers.get("session_start")({{reason: "startup"}}, ctx);
await handlers.get("before_agent_start")({{systemPrompt: "base"}}, ctx);
const first = [{{role: "user", content: "first turn"}}, {{role: "toolResult", content: "tool output"}}];
const initial = await handlers.get("context")({{messages: first}}, ctx);
if (!initial.messages.some((m) => typeof m.content === "string" && m.content.includes("startup view")))
  throw new Error("worker did not receive the startup view");
const later = [{{role: "user", content: "next turn"}}, {{role: "toolResult", content: "next tool"}}];
const unchanged = await handlers.get("context")({{messages: later}}, ctx);
if (unchanged.messages !== later || unchanged.messages[1].content !== "next tool" || entryEvents.length !== 1)
  throw new Error("worker performed a per-turn delta or changed its messages/tools");
'''
        with tempfile.TemporaryDirectory() as directory:
            isolated = {**os.environ, "HOME": directory, "COS_HOME": str(Path(directory) / ".cos"),
                        "COS_MEMORY_HOME": str(Path(directory) / ".memory")}
            result = subprocess.run(["node", "--experimental-strip-types", "--input-type=module", "-e", script],
                                    cwd=directory, env=isolated, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_context_projection_and_lifecycle_keep_transcript_immutable_and_compact_natively(self):
        script = f'''
import extension, {{ projectContext }} from "{EXTENSION}";
const old = {{ role: "user", content: "[COS Memory view]\\nold view" }};
const history = [
  old,
  {{ role: "user", content: "old prompt" }},
  {{ role: "assistant", content: "old answer" }},
  {{ role: "user", content: "current prompt" }},
  {{ role: "toolResult", content: "current tool result" }},
  {{ role: "assistant", content: "current answer" }},
];
const projected = projectContext(history, "new view");
if (projected.length !== 4 || !projected[0].content.startsWith("[COS Memory view]") ||
    projected[1].content !== "current prompt" || projected[2].content !== "current tool result" ||
    projected[3].content !== "current answer") throw new Error("incorrect active-run projection");
if (history.length !== 6 || history[0] !== old || old.content !== "[COS Memory view]\\nold view")
  throw new Error("stored transcript was mutated");
const handlers = new Map();
let registered = 0;
let mcpArgs;
let entryEvent;
const pi = {{ on: (name, handler) => handlers.set(name, handler),
  exec: async (_command, args) => {{
    if (args.includes("--policy")) return {{ code: 0, stdout: JSON.stringify({{view:true,map:true,delta:true,map_limit:20}}) }};
    if (args.includes("-m") && args.some((arg) => arg.endsWith(".entry"))) {{
      entryEvent = JSON.parse(args[args.indexOf("--event") + 1]);
      return {{ code: 0, stdout: JSON.stringify({{context: "<memory>view</memory>"}}) }};
    }}
    return {{ code: 0, stdout: "", stderr: "" }};
  }},
  registerMcpServer: (_name, server) => {{ registered++; mcpArgs = server.args; }} }};
extension(pi);
const ctx = {{sessionManager: {{getSessionId: () => "pi-session"}}}};
await handlers.get("session_start")({{reason: "startup"}}, ctx);
await handlers.get("before_agent_start")({{systemPrompt: "base"}}, ctx);
const contextResult = await handlers.get("context")({{messages: [{{role: "user", content: "current"}}]}}, ctx);
if (contextResult.messages.length !== 2 || registered !== 1) throw new Error("startup view did not install MCP before request");
if (!mcpArgs.some((arg) => arg.endsWith("scope_mcp")) || !mcpArgs.includes("memory-alpha"))
  throw new Error(`project MCP scope was widened: ${{JSON.stringify(mcpArgs)}}`);
if (entryEvent.memory_scope !== "project" || entryEvent.memory_project !== "memory-alpha" ||
    entryEvent.memory_home !== "/synthetic/memory" || entryEvent.entry_phase !== "startup")
  throw new Error(`project startup scope was not forwarded: ${{JSON.stringify(entryEvent)}}`);
await handlers.get("session_start")({{reason: "resume"}}, ctx);
await handlers.get("before_agent_start")({{systemPrompt: "base"}}, ctx);
if (entryEvent.entry_phase !== "resume" || entryEvent.mode !== "refresh")
  throw new Error("resume lifecycle did not refresh memory");
await handlers.get("session_compact")({{}}, ctx);
const compactContext = await handlers.get("context")({{messages: [{{role: "user", content: "after compact"}}]}}, ctx);
if (entryEvent.entry_phase !== "compact" || entryEvent.mode !== "refresh" ||
    !compactContext.messages.some((m) => typeof m.content === "string" && m.content.includes("<memory>")))
  throw new Error("compact lifecycle did not refresh memory before the next context request");
'''
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory) / "cos" / "projects" / "alpha"
            (project / ".pi").mkdir(parents=True)
            (project / ".pi" / "mcp.json").write_text(json.dumps({"mcpServers": {"cos-memory": {
                "args": ["-m", "cos_memory.chat.scope_mcp", "--scope", "project", "--project", "memory-alpha"],
                "env": {"COS_MEMORY_HOME": "/synthetic/memory", "COS_HOME": "/synthetic/cos"}}}}))
            result = subprocess.run(["node", "--experimental-strip-types", "--input-type=module", "-e", script],
                                    cwd=project, env={**os.environ, "COS_HOME": str(project.parent.parent)},
                                    text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
