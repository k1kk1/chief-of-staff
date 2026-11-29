import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

const MEMORY_RULES = "記憶：<memory> は今の会話の一覧。必要な情報は memory_zoom で原文を開き、他の会話は memory_search / memory_logs で探す。";

type ContextMessage = { role?: string; content?: unknown; [key: string]: unknown };

/** Replace only an earlier memory message; preserve the rest of the active transcript. */
export function prependView(messages: ContextMessage[], view: string): ContextMessage[] {
  const preserved = messages.filter((message) => message.customType !== "cos-memory-view");
  return view ? [{ role: "user", customType: "cos-memory-view", content: view }, ...preserved] : preserved;
}

export default function (pi: ExtensionAPI) {
  const readView = async (ctx: { sessionManager: { getSessionId(): string } }): Promise<string> => {
    const session = ctx.sessionManager.getSessionId();
    const event = JSON.stringify({ session_id: session, agent: "pi", mode: "full" });
    const result = await pi.exec("python3", ["-m", "cos_memory.chat.entry", "--event", event], {
      cwd: process.cwd(), timeout: 10_000, maxBuffer: 256 * 1024,
    });
    if (result.code !== 0) return "";
    try {
      const parsed = JSON.parse(result.stdout) as { context?: unknown };
      return typeof parsed.context === "string" ? parsed.context : "";
    } catch { return ""; }
  };

  pi.on("before_agent_start", (event) => ({
    systemPrompt: `${event.systemPrompt}\n\n${MEMORY_RULES}`,
  }));

  pi.on("context", async (event, ctx) => {
    const view = await readView(ctx);
    return { messages: prependView(event.messages as ContextMessage[], view) };
  });

  // Import is idempotent; settling makes completed turns available to other sessions.
  pi.on("agent_settled", async () => {
    await pi.exec("python3", ["-m", "cos_memory", "chat", "sync"], { timeout: 10_000 });
  });

  pi.on("session_start", (_event, ctx) => {
    const log = `session:pi:${ctx.sessionManager.getSessionId()}`;
    pi.registerMcpServer("cos-memory", {
      command: "python3",
      args: ["-m", "cos_memory", "chat", "mcp", "--log", log],
      cwd: process.cwd(),
    });
  });
}
