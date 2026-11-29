import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import type { AgentMessage } from "@earendil-works/pi-agent-core";
import { readFileSync, realpathSync } from "node:fs";
import { homedir } from "node:os";
import { basename, dirname, join, resolve } from "node:path";

const MEMORY_RULES = "記憶：<memory> は今の会話の一覧。必要な情報は memory_zoom で原文を開き、他の会話は memory_search / memory_logs で探す。";

const MEMORY_MARKER = "[COS Memory view]";

function memoryScope(): { memory_scope?: string; memory_project?: string; memory_home?: string } {
  const cwd = resolve(process.cwd());
  let memoryHome: string | undefined;
  let cosHome: string | undefined;
  let memoryProject: string | undefined;
  try {
    const mcp = JSON.parse(readFileSync(join(cwd, ".pi", "mcp.json"), "utf8")) as {
      mcpServers?: { [name: string]: { args?: unknown; env?: { COS_MEMORY_HOME?: unknown; COS_HOME?: unknown } } };
    };
    const settings = mcp.mcpServers?.["cos-memory"]?.env;
    const configured = settings?.COS_MEMORY_HOME;
    const configuredCosHome = settings?.COS_HOME;
    const serverArgs = mcp.mcpServers?.["cos-memory"]?.args;
    if (typeof configured === "string" && configured) memoryHome = configured;
    if (typeof configuredCosHome === "string" && configuredCosHome) cosHome = configuredCosHome;
    if (Array.isArray(serverArgs)) {
      const projectOption = serverArgs.indexOf("--project");
      const candidate = projectOption >= 0 ? serverArgs[projectOption + 1] : undefined;
      if (typeof candidate === "string" && candidate) memoryProject = candidate;
    }
  } catch { /* a trusted project without a COS MCP entry uses the normal CLI default */ }
  let home = resolve(process.env.COS_HOME || cosHome || join(homedir(), ".cos"));
  try { home = realpathSync(home); } catch { /* a missing COS_HOME is not a COS work folder */ }
  const extra = memoryHome ? { memory_home: memoryHome } : {};
  if (cwd === home) return { memory_scope: "full", ...extra };
  if (dirname(cwd) === resolve(home, "projects"))
    return { memory_scope: "project", memory_project: memoryProject || basename(cwd), ...extra };
  return extra;
}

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
    const event = JSON.stringify({ session_id: session, agent: "pi", mode: "full", ...memoryScope() });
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
