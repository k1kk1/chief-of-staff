// cos task start|resume passes this file to pi with `-e` and the paths in COS_RULES_EXCLUDE (a JSON array).
// Before every agent run it removes those files from pi's own context-file list, so the workspace rules written
// for the orchestrator are not part of the system prompt; everything else pi found keeps its order and heading.
import { realpathSync } from "node:fs";

function real(path: string): string {
  try { return realpathSync(path); } catch { return path; }
}

function excludedPaths(): Set<string> {
  let parsed: unknown;
  try { parsed = JSON.parse(process.env.COS_RULES_EXCLUDE || "[]"); } catch { return new Set(); }
  if (!Array.isArray(parsed)) return new Set();
  const paths = new Set<string>();
  for (const item of parsed) {
    if (typeof item !== "string" || !item) continue;
    paths.add(item);
    paths.add(real(item));
  }
  return paths;
}

export default function (pi: any) {
  const excluded = excludedPaths();
  if (excluded.size === 0) return;
  pi.on("before_agent_start", async (event: any) => {
    const files = event?.systemPromptOptions?.contextFiles;
    if (!Array.isArray(files)) return;
    for (let i = files.length - 1; i >= 0; i--) {
      const path = files[i]?.path;
      if (typeof path === "string" && (excluded.has(path) || excluded.has(real(path)))) files.splice(i, 1);
    }
  });
}
