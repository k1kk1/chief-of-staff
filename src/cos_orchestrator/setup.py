"""Create the per-host config from the agents Orca reports as installed."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

from cos_command import functions as function_choice

from . import config


def installed_agents(orca: str = "orca") -> list[str] | None:
    """Return agent IDs from `orca agent installed` (Orca's default first), or None when Orca cannot tell."""
    try:
        proc = subprocess.run([orca, "agent", "installed", "--json"], text=True, capture_output=True)
        agents = json.loads(proc.stdout)["result"]["agents"]
        agents = sorted(agents, key=lambda agent: agent.get("default") is not True)  # stable
        return [agent["id"] for agent in agents if isinstance(agent.get("id"), str)]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def update_functions(path: Path, changes: dict[str, dict]) -> dict[str, dict]:
    """Rewrite only the given [functions.<name>] tables of an existing config; the rest of the file is kept.

    A new agent drops the old table's model and effort (they belonged to the old agent). The result is read
    back before it replaces the file, so an invalid table leaves the config as it was.
    """
    current = config.load(path)["functions"]
    merged = {}
    for name, entry in changes.items():
        old = current.get(name, {})
        merged[name] = dict(entry) if entry.get("agent", old.get("agent")) != old.get("agent") else {**old, **entry}
    function_choice.validate(merged)
    lines, kept, skip = path.read_text(encoding="utf-8").splitlines(), [], False
    headers = {f"[functions.{name}]" for name in merged}
    placeholders = {f"# [functions.{name}]" for name in merged}
    for line in lines:
        stripped = line.strip()
        if stripped in headers:
            skip = True
            continue
        if skip and (stripped.startswith("[") or stripped.startswith("# [")):
            skip = False
        if skip:
            continue
        if kept and kept[-1].strip() in placeholders and stripped == '# agent = "<agent ID>"':
            kept.pop()
            continue
        kept.append(line)
    while kept and not kept[-1].strip():
        kept.pop()
    for name in merged:
        kept += ["", f"[functions.{name}]"]
        kept += [f"{key} = {json.dumps(merged[name][key], ensure_ascii=False)}"
                 for key in ("agent", "model", "effort") if merged[name].get(key)]
    staged = path.with_name(f".{path.name}.{os.getpid()}")
    staged.write_text("\n".join(kept) + "\n", encoding="utf-8")
    try:
        config.load(staged)
    except ValueError:
        staged.unlink()
        raise
    os.replace(staged, path)
    return merged


def main(argv: list[str] | None = None, *, prog: str = "cos_orchestrator setup") -> int:
    parser = argparse.ArgumentParser(prog=prog,
                                     description="Write ~/.cos/config.toml (default agent, model, effort)")
    parser.add_argument("--agent", help="default agent ID (default: Orca's default in `orca agent installed`)")
    parser.add_argument("--model", help="model for the default agent")
    parser.add_argument("--effort", help="reasoning effort for the default agent (needs a model)")
    parser.add_argument("--common-agent", help="agent for every function that can run it ([functions.default])")
    for name in function_choice.FUNCTIONS:
        flag = name.replace("_", "-")
        for key in ("agent", "model", "effort"):
            parser.add_argument(f"--{flag}-{key}", dest=f"{name}_{key}", help=f"{key} for the {name} function")
    parser.add_argument("--config", type=Path, help="config path (default: $COS_HOME/config.toml)")
    parser.add_argument("--force", action="store_true", help="replace an existing config")
    parser.add_argument("--yes", action="store_true", help="do not ask; use flags and defaults")
    args = parser.parse_args(argv)

    path = args.config or config.config_path()
    if path.exists() and not args.force:
        parser.error(f"{path} already exists; edit it or pass --force")
    installed = installed_agents()
    if installed is None:
        print("orca agent installed: 確認不能（Orca の一覧なしで作成）", file=sys.stderr)
        installed = []
    agent = args.agent
    default = installed[0] if installed else None
    if agent is None and not args.yes and sys.stdin.isatty() and installed:
        print("使えるエージェント（orca agent installed）:")
        for name in installed:
            print(f"  {name}{'  (既定)' if name == default else ''}")
        agent = input(f"既定のエージェント [{default}]: ").strip() or default
    agent = agent or default
    if agent is None:
        parser.error("no agent from `orca agent installed`; pass --agent")
    if installed and agent not in installed:
        print(f"warning: {agent} is not in `orca agent installed`", file=sys.stderr)
    agents = {}  # no model: the agent's own default
    if args.model:
        agents[agent] = {"model": args.model, **({"effort": args.effort} if args.effort else {})}
    elif args.effort:
        parser.error("--effort requires --model")
    functions = {function_choice.COMMON: {"agent": args.common_agent}} if args.common_agent else {}
    for name in function_choice.FUNCTIONS:
        entry = {key: getattr(args, f"{name}_{key}") for key in ("agent", "model", "effort")
                 if getattr(args, f"{name}_{key}")}
        if entry:
            functions[name] = entry
    try:
        function_choice.validate(functions)
        config.resolve({"default": {"agent": agent}, "agents": agents, "projects": {}})
    except ValueError as exc:
        parser.error(str(exc))
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    text = config.render(agent, agents, installed, functions)
    staged = path.with_name(f".{path.name}.{os.getpid()}")
    staged.write_text(text, encoding="utf-8")
    os.replace(staged, path)
    config.load(path)  # read back what was written
    print(f"wrote {path} (default agent: {agent})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
