import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import type { AgentMessage } from "@earendil-works/pi-agent-core";
import { readFileSync, realpathSync } from "node:fs";
import { homedir } from "node:os";
import { basename, dirname, join, resolve } from "node:path";

const MEMORY_RULES = "記憶：<memory> は今の会話の一覧。必要な情報は memory_zoom で原文を開き、他の会話は memory_search / memory_logs で探す。";
const MEMORY_MARKER = "[COS Memory view]";

type EntryRole = "global" | "project" | "worker";
type EntryPolicy = { view: boolean; map: boolean; delta: boolean; map_limit: number };
const DEFAULTS: Record<EntryRole, EntryPolicy> = {
  global: { view: true, map: true, delta: true, map_limit: 20 },
  project: { view: true, map: true, delta: true, map_limit: 20 },
  worker: { view: true, map: false, delta: false, map_limit: 20 },
};

type MemoryScope = {
  memory_scope?: string;
  memory_project?: string;
  memory_home?: string;
  cos_home?: string;
  cos_workspace?: string;
  python?: string;
  entry_role: EntryRole;
};

function resolveDir(pathStr: string): string {
  const abs = resolve(pathStr);
  try { return realpathSync(abs); } catch { return abs; }
}

function memoryScope(): MemoryScope {
  const cwd = resolveDir(process.cwd());
  let memoryHome: string | undefined;
  let cosHome: string | undefined;
  let cosWorkspace: string | undefined;
  let memoryProject: string | undefined;
  let python: string | undefined;
  try {
    const mcp = JSON.parse(readFileSync(join(cwd, ".pi", "mcp.json"), "utf8")) as {
      mcpServers?: { [name: string]: { command?: unknown; args?: unknown; env?: { COS_MEMORY_HOME?: unknown; COS_HOME?: unknown; COS_WORKSPACE?: unknown } } };
    };
    const settings = mcp.mcpServers?.["cos-memory"]?.env;
    const configured = settings?.COS_MEMORY_HOME;
    const configuredCosHome = settings?.COS_HOME;
    const configuredWorkspace = settings?.COS_WORKSPACE;
    const serverArgs = mcp.mcpServers?.["cos-memory"]?.args;
    const serverCommand = mcp.mcpServers?.["cos-memory"]?.command;
    if (typeof configured === "string" && configured) memoryHome = configured;
    if (typeof configuredCosHome === "string" && configuredCosHome) cosHome = configuredCosHome;
    if (typeof configuredWorkspace === "string" && configuredWorkspace) cosWorkspace = configuredWorkspace;
    if (typeof serverCommand === "string" && serverCommand) python = serverCommand;
    if (Array.isArray(serverArgs)) {
      const projectOption = serverArgs.indexOf("--project");
      const candidate = projectOption >= 0 ? serverArgs[projectOption + 1] : undefined;
      if (typeof candidate === "string" && candidate) memoryProject = candidate;
    }
  } catch { /* a trusted project without a COS MCP entry uses the normal CLI default */ }
  const home = resolveDir(process.env.COS_HOME || cosHome || join(homedir(), ".cos"));
  const workspace = resolveDir(process.env.COS_WORKSPACE || cosWorkspace || join(homedir(), "COS"));
  const extra = { ...(memoryHome ? { memory_home: memoryHome } : {}), ...(python ? { python } : {}),
    cos_home: home, cos_workspace: workspace };
  if (cwd === workspace) return { memory_scope: "full", entry_role: "global", ...extra };
  if (dirname(cwd) === resolve(workspace, "projects"))
    return { memory_scope: "project", memory_project: memoryProject || basename(cwd), entry_role: "project", ...extra };
  return { entry_role: "worker", ...extra };
}

/** Remove only the prior ephemeral COS message, retaining the active run's user/tool messages. */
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

function fallbackPolicy(role: EntryRole): EntryPolicy { return { ...DEFAULTS[role] }; }

export default function (pi: ExtensionAPI) {
  let mcpRegistered = false;
  let lifecycle: "startup" | "resume" | "compact" | undefined = "startup";
  let preparedContext = "";
  let policy = fallbackPolicy("worker");
  let role: EntryRole = "worker";
  let scope: MemoryScope = { entry_role: role };

  // The interpreter that has cos_memory installed: .pi/mcp.json command > COS_PYTHON > python3.
  const pythonCommand = () => scope.python || process.env.COS_PYTHON || "python3";

  const execPython = (args: string[], options: { cwd?: string; timeout?: number; maxBuffer?: number }) => {
    const python = pythonCommand();
    const env = [
      ...(scope.cos_home ? [`COS_HOME=${scope.cos_home}`] : []),
      ...(scope.cos_workspace ? [`COS_WORKSPACE=${scope.cos_workspace}`] : []),
      ...(scope.memory_home ? [`COS_MEMORY_HOME=${scope.memory_home}`] : []),
    ];
    return env.length
      ? pi.exec("env", [...env, python, ...args], options)
      : pi.exec(python, args, options);
  };

  const registerMcp = (ctx: { sessionManager: { getSessionId(): string } }) => {
    if (mcpRegistered) return;
    const log = `session:pi:${ctx.sessionManager.getSessionId()}`;
    const args = scope.memory_scope === "project" && scope.memory_project
      ? ["-m", "cos_memory.chat.scope_mcp", "--scope", "project", "--project", scope.memory_project]
      : scope.memory_scope === "full"
        ? ["-m", "cos_memory.chat.scope_mcp", "--scope", "full"]
        : ["-m", "cos_memory", "chat", "mcp", "--log", log];
    pi.registerMcpServer("cos-memory", {
      command: pythonCommand(), args, cwd: process.cwd(),
      env: { ...(scope.cos_home ? { COS_HOME: scope.cos_home } : {}),
        ...(scope.cos_workspace ? { COS_WORKSPACE: scope.cos_workspace } : {}),
        ...(scope.memory_home ? { COS_MEMORY_HOME: scope.memory_home } : {}) },
    });
    mcpRegistered = true;
  };

  const readPolicy = async (): Promise<EntryPolicy> => {
    const result = await execPython(["-m", "cos_memory.chat.entry", "--policy", "--entry-role", role], {
      cwd: process.cwd(), timeout: 5_000, maxBuffer: 16 * 1024,
    });
    if (result.code !== 0) return fallbackPolicy(role);
    try {
      const value = JSON.parse(result.stdout) as Partial<EntryPolicy>;
      return {
        view: typeof value.view === "boolean" ? value.view : DEFAULTS[role].view,
        map: typeof value.map === "boolean" ? value.map : DEFAULTS[role].map,
        delta: typeof value.delta === "boolean" ? value.delta : DEFAULTS[role].delta,
        map_limit: typeof value.map_limit === "number" ? Math.max(0, Math.min(20, Math.trunc(value.map_limit))) : DEFAULTS[role].map_limit,
      };
    } catch { return fallbackPolicy(role); }
  };

  const readEntry = async (ctx: { sessionManager: { getSessionId(): string } }, mode: "full" | "delta" | "refresh",
                          phase?: "startup" | "resume" | "compact"): Promise<string> => {
    const session = ctx.sessionManager.getSessionId();
    const { python: _python, ...eventScope } = scope;
    const event = JSON.stringify({ session_id: session, agent: "pi", mode, ...eventScope,
      ...(phase ? { entry_phase: phase } : {}) });
    const result = await execPython(["-m", "cos_memory.chat.entry", "--event", event], {
      cwd: process.cwd(), timeout: 10_000, maxBuffer: 256 * 1024,
    });
    if (result.code !== 0) return "";
    try {
      const parsed = JSON.parse(result.stdout) as { context?: unknown };
      const view = typeof parsed.context === "string" ? parsed.context : "";
      return view;
    } catch { return ""; }
  };

  pi.on("session_start", async (event) => {
    scope = memoryScope();
    role = scope.entry_role;
    policy = await readPolicy();
    lifecycle = event.reason === "resume" || event.reason === "fork" ? "resume" : "startup";
    preparedContext = "";
    mcpRegistered = false;
  });

  pi.on("before_agent_start", async (_event, ctx) => {
    registerMcp(ctx);
    if (!lifecycle) return { systemPrompt: `${_event.systemPrompt}\n\n${MEMORY_RULES}` };
    const phase = lifecycle;
    lifecycle = undefined;
    const mode = phase === "startup" ? "full" : "refresh";
    preparedContext = await readEntry(ctx, mode, phase);
    return { systemPrompt: `${_event.systemPrompt}\n\n${MEMORY_RULES}` };
  });

  pi.on("context", async (event, ctx) => {
    if (preparedContext) {
      const content = preparedContext;
      preparedContext = "";
      return { messages: projectContext(event.messages, content) };
    }
    if (!policy.delta) return { messages: event.messages };
    const delta = await readEntry(ctx, "delta");
    return { messages: projectContext(event.messages, delta) };
  });

  pi.on("session_compact", async (_event, ctx) => {
    lifecycle = undefined;
    preparedContext = await readEntry(ctx, "refresh", "compact");
  });
  pi.on("session_compact_failed", async (_event, ctx) => {
    lifecycle = undefined;
    preparedContext = await readEntry(ctx, "refresh", "compact");
  });

  pi.on("agent_settled", async (_event, ctx) => {
    const result = await execPython(["-m", "cos_memory", "chat", "sync"], { timeout: 10_000 });
    if (result.code === 0) registerMcp(ctx);
  });
}
