import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import type { AgentMessage } from "@earendil-works/pi-agent-core";

const MEMORY_RULES = "記憶：<memory> は今の会話の一覧。必要な情報は memory_zoom で原文を開き、他の会話は memory_search / memory_logs で探す。";

const MEMORY_MARKER = "[COS Memory view]";

/** Replace the prior view and project only the active run after its latest user message. */
export function projectContext(messages: AgentMessage[], view: string): AgentMessage[] {
  const withoutOldView = messages.filter((message) =>
    !(message.role === "user" && typeof message.content === "string" && message.content.startsWith(MEMORY_MARKER)));
  let lastUser = -1;
  for (let i = withoutOldView.length - 1; i >= 0; i--) {
    if (withoutOldView[i].role === "user") { lastUser = i; break; }
  }
  const currentRun = lastUser < 0 ? [] : withoutOldView.slice(lastUser);
  return view ? [{ role: "user", content: `${MEMORY_MARKER}\n${view}` }, ...currentRun] : currentRun;
}

export default function (pi: ExtensionAPI) {
  let mcpRegistered = false;
  const registerMcp = (ctx: { sessionManager: { getSessionId(): string } }) => {
    if (mcpRegistered) return;
    const log = `session:pi:${ctx.sessionManager.getSessionId()}`;
    pi.registerMcpServer("cos-memory", {
      command: "python3",
      args: ["-m", "cos_memory", "chat", "mcp", "--log", log],
      cwd: process.cwd(),
    });
    mcpRegistered = true;
  };

  const readView = async (ctx: { sessionManager: { getSessionId(): string } }): Promise<string> => {
    const session = ctx.sessionManager.getSessionId();
    const event = JSON.stringify({ session_id: session, agent: "pi", mode: "full" });
    const result = await pi.exec("python3", ["-m", "cos_memory.chat.entry", "--event", event], {
      cwd: process.cwd(), timeout: 10_000, maxBuffer: 256 * 1024,
    });
    if (result.code !== 0) return "";
    try {
      const parsed = JSON.parse(result.stdout) as { context?: unknown };
      const view = typeof parsed.context === "string" ? parsed.context : "";
      if (view) registerMcp(ctx);
      return view;
    } catch { return ""; }
  };

  pi.on("before_agent_start", (event) => ({
    systemPrompt: `${event.systemPrompt}\n\n${MEMORY_RULES}`,
  }));

  pi.on("context", async (event, ctx) => {
    const view = await readView(ctx);
    return { messages: projectContext(event.messages, view) };
  });

  // The view bounds model input; preserve Pi's normal compaction behavior when it is needed.
  pi.on("session_before_compact", () => ({ cancel: true }));

  // Import is idempotent; settling makes completed turns available to other sessions.
  pi.on("agent_settled", async (_event, ctx) => {
    const result = await pi.exec("python3", ["-m", "cos_memory", "chat", "sync"], { timeout: 10_000 });
    if (result.code === 0) registerMcp(ctx);
  });
}
