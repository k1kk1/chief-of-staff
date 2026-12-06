import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import type { AgentMessage } from "@earendil-works/pi-agent-core";
import { readFileSync, realpathSync } from "node:fs";
import { homedir } from "node:os";
import { basename, dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const MEMORY_RULES = "記憶：[COS Memory view] は記憶の参考情報。直前までの会話を優先し、足りないときだけ memory_zoom で原文を開き、他の会話は memory_search / memory_logs で探す。";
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

type McpEntryInfo = {
  memoryHome?: string;
  cosHome?: string;
  cosWorkspace?: string;
  memoryProject?: string;
  memoryScope?: string;
  python?: string;
};

function readMcpEntry(filePath: string): McpEntryInfo | undefined {
  try {
    const mcp = JSON.parse(readFileSync(filePath, "utf8")) as {
      mcpServers?: { [name: string]: { command?: unknown; args?: unknown; env?: { COS_MEMORY_HOME?: unknown; COS_HOME?: unknown; COS_WORKSPACE?: unknown } } };
    };
    const entry = mcp.mcpServers?.["cos-memory"];
    if (!entry) return undefined;
    const info: McpEntryInfo = {};
    const settings = entry.env;
    if (typeof settings?.COS_MEMORY_HOME === "string" && settings.COS_MEMORY_HOME) info.memoryHome = settings.COS_MEMORY_HOME;
    if (typeof settings?.COS_HOME === "string" && settings.COS_HOME) info.cosHome = settings.COS_HOME;
    if (typeof settings?.COS_WORKSPACE === "string" && settings.COS_WORKSPACE) info.cosWorkspace = settings.COS_WORKSPACE;
    if (typeof entry.command === "string" && entry.command) info.python = entry.command;
    if (Array.isArray(entry.args)) {
      const scopeOption = entry.args.indexOf("--scope");
      const scopeCandidate = scopeOption >= 0 ? entry.args[scopeOption + 1] : undefined;
      if (typeof scopeCandidate === "string" && scopeCandidate) info.memoryScope = scopeCandidate;
      const projectOption = entry.args.indexOf("--project");
      const projectCandidate = projectOption >= 0 ? entry.args[projectOption + 1] : undefined;
      if (typeof projectCandidate === "string" && projectCandidate) info.memoryProject = projectCandidate;
    }
    return info;
  } catch {
    return undefined;
  }
}

function hasOtherWorkspaceExtension(cwd: string): boolean {
  let selfPath: string;
  try {
    selfPath = resolveDir(fileURLToPath(import.meta.url));
  } catch {
    return false;
  }
  let settingsRaw: string;
  try {
    settingsRaw = readFileSync(join(cwd, ".pi", "settings.json"), "utf8");
  } catch {
    return false;
  }
  try {
    const settings = JSON.parse(settingsRaw) as { extensions?: unknown };
    if (!Array.isArray(settings.extensions)) return false;
    return settings.extensions.some((entry) => {
      if (typeof entry !== "string" || !entry.endsWith("/cos_memory/chat/cos-memory.ts")) return false;
      return resolveDir(entry) !== selfPath;
    });
  } catch {
    return false;
  }
}

function memoryScope(): MemoryScope {
  const cwd = resolveDir(process.cwd());
  const localInfo = readMcpEntry(join(cwd, ".pi", "mcp.json"));
  const globalInfo = localInfo ? undefined : readMcpEntry(join(homedir(), ".pi", "agent", "mcp.json"));
  const info = localInfo ?? globalInfo ?? {};
  const home = resolveDir(process.env.COS_HOME || info.cosHome || join(homedir(), ".cos"));
  const workspace = resolveDir(process.env.COS_WORKSPACE || info.cosWorkspace || join(homedir(), "COS"));
  const extra = {
    ...(info.memoryHome ? { memory_home: info.memoryHome } : {}),
    ...(info.python ? { python: info.python } : {}),
    cos_home: home,
    cos_workspace: workspace,
  };
  if (cwd === workspace) return { memory_scope: info.memoryScope || "full", entry_role: "global", ...extra };
  if (dirname(cwd) === resolve(workspace, "projects"))
    return {
      memory_scope: info.memoryScope || "project",
      memory_project: info.memoryProject || basename(cwd),
      entry_role: "project",
      ...extra,
    };
  const scopeName = info.memoryScope || "cwd";
  return {
    memory_scope: scopeName,
    ...(scopeName === "project" && info.memoryProject ? { memory_project: info.memoryProject } : {}),
    entry_role: "worker",
    ...extra,
  };
}

/** Replace only a prior ephemeral COS message and place the new one just before the latest user message.
 * Earlier turns are kept: dropping them made the agent forget the live conversation and reread memory. */
export function projectContext(messages: AgentMessage[], view: string): AgentMessage[] {
  const withoutOldView = messages.filter((message) =>
    !(message.role === "user" && typeof message.content === "string" && message.content.startsWith(MEMORY_MARKER)));
  if (!view) return withoutOldView;
  let lastUser = withoutOldView.length;
  for (let i = withoutOldView.length - 1; i >= 0; i--) {
    if (withoutOldView[i].role === "user") { lastUser = i; break; }
  }
  return [...withoutOldView.slice(0, lastUser), { role: "user", content: `${MEMORY_MARKER}\n${view}` },
    ...withoutOldView.slice(lastUser)];
}

function fallbackPolicy(role: EntryRole): EntryPolicy { return { ...DEFAULTS[role] }; }

export default function (pi: ExtensionAPI) {
  if (hasOtherWorkspaceExtension(resolveDir(process.cwd()))) return;
  let mcpRegistered = false;
  let lifecycle: "startup" | "resume" | "compact" | undefined = "startup";
  // Memory text for the current prompt; reused by every LLM request of that run.
  let runContext = "";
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

  const registerMcp = (_ctx: { sessionManager: { getSessionId(): string } }) => {
    if (mcpRegistered) return;
    const args = scope.memory_scope === "project" && scope.memory_project
      ? ["-m", "cos_memory.chat.scope_mcp", "--scope", "project", "--project", scope.memory_project]
      : scope.memory_scope === "full"
        ? ["-m", "cos_memory.chat.scope_mcp", "--scope", "full"]
        : ["-m", "cos_memory.chat.scope_mcp", "--scope", "cwd"];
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
    const event = JSON.stringify({ session_id: session, agent: "pi", mode, cwd: process.cwd(), ...eventScope,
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
    runContext = "";
    mcpRegistered = false;
  });

  pi.on("before_agent_start", async (_event, ctx) => {
    registerMcp(ctx);
    const phase = lifecycle;
    lifecycle = undefined;
    // One entry read per prompt: view/map at startup or resume, otherwise the other-session delta.
    runContext = phase ? await readEntry(ctx, phase === "startup" ? "full" : "refresh", phase)
      : policy.delta ? await readEntry(ctx, "delta") : "";
    return { systemPrompt: `${_event.systemPrompt}\n\n${MEMORY_RULES}` };
  });

  pi.on("context", async (event) => ({ messages: projectContext(event.messages, runContext) }));

  pi.on("session_compact", async (_event, ctx) => {
    lifecycle = undefined;
    runContext = await readEntry(ctx, "refresh", "compact");
  });
  pi.on("session_compact_failed", async (_event, ctx) => {
    lifecycle = undefined;
    runContext = await readEntry(ctx, "refresh", "compact");
  });

  pi.on("agent_settled", async (_event, ctx) => {
    const result = await execPython(["-m", "cos_memory", "chat", "sync"], { timeout: 10_000 });
    if (result.code === 0) registerMcp(ctx);
  });
}
