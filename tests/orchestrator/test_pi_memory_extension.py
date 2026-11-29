"""Pure synthetic Pi extension tests; no Pi process, user session, or database is started."""
import shutil
import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
EXTENSION = (ROOT / "src/cos_memory/chat/cos-memory.ts").as_uri()


@unittest.skipUnless(shutil.which("node"), "Node.js is required for the Pi extension contract test")
class PiMemoryExtensionTest(unittest.TestCase):
    def test_context_projection_preserves_only_active_run_and_compaction_is_cancelled(self):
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
const pi = {{ on: (name, handler) => handlers.set(name, handler),
  exec: async (_command, args) => args[0] === "-m" && args.some((arg) => arg.endsWith(".entry"))
    ? ({{ code: 0, stdout: JSON.stringify({{context: "<memory>view</memory>"}}) }})
    : ({{ code: 0, stdout: "", stderr: "" }}),
  registerMcpServer: () => {{ registered++; }} }};
extension(pi);
const contextResult = await handlers.get("context")({{messages: [{{role: "user", content: "current"}}]}},
  {{sessionManager: {{getSessionId: () => "pi-session"}}}});
if (contextResult.messages.length !== 2 || registered !== 1) throw new Error("context did not install MCP before request");
const compact = handlers.get("session_before_compact")({{}});
if (compact?.cancel !== true) throw new Error("Pi compaction was not cancelled");
'''
        result = subprocess.run(["node", "--experimental-strip-types", "--input-type=module", "-e", script],
                                cwd=ROOT, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
