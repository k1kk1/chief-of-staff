"""Per-host orchestrator settings: the default agent, per-agent model, per-project choice."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import string
from typing import Mapping
import tomllib

from cos_command import functions as function_choice

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
STALE_FIELDS = frozenset({"title", "until"})
MEMORY_ENTRY_DEFAULTS = {
    "global": {"view": True, "map": True, "delta": True, "map_limit": 20},
    "project": {"view": True, "map": True, "delta": True, "map_limit": 20},
    "worker": {"view": True, "map": False, "delta": False, "map_limit": 20},
}
NO_AGENT = "no default agent: run `cos setup` (picks from `orca agent installed`) or pass --agent"


def cos_home(env: Mapping[str, str] | None = None) -> Path:
    environ = os.environ if env is None else env
    override = environ.get("COS_HOME")
    return Path(override) if override else Path(environ.get("HOME", str(Path.home()))) / ".cos"


def config_path(env: Mapping[str, str] | None = None) -> Path:
    return cos_home(env) / "config.toml"


def _agent_id(value, where: str) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError(f"invalid agent ID in {where}")
    return value


def load(path: Path | None = None) -> dict:
    """Return the validated config; a missing file means no agent is chosen yet."""
    path = config_path() if path is None else Path(path)
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"default": {}, "agents": {}, "projects": {}, "functions": {}, "orca": {},
                "memory_entry": {role: dict(settings) for role, settings in MEMORY_ENTRY_DEFAULTS.items()},
                "source": None}
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"could not read {path}: {exc}") from None
    default = raw.get("default", {})
    agents = raw.get("agents", {})
    projects = raw.get("projects", {})
    functions = raw.get("functions", {})
    orca = raw.get("orca", {})
    raw_memory_entry = raw.get("memory_entry", {})
    if not all(isinstance(part, dict) for part in (default, agents, projects, functions, orca, raw_memory_entry)):
        raise ValueError(f"{path}: default, agents, projects, functions, orca, memory_entry must be tables")
    memory_entry = {role: dict(settings) for role, settings in MEMORY_ENTRY_DEFAULTS.items()}
    for role in MEMORY_ENTRY_DEFAULTS:
        settings = raw_memory_entry.get(role, {})
        if not isinstance(settings, dict):
            raise ValueError(f"{path} [memory_entry.{role}] must be a table")
        for key in ("view", "map", "delta"):
            if key in settings and type(settings[key]) is not bool:
                raise ValueError(f"{path} [memory_entry.{role}] {key} must be true or false")
        if "map_limit" in settings and (type(settings["map_limit"]) is not int or not 0 <= settings["map_limit"] <= 20):
            raise ValueError(f"{path} [memory_entry.{role}] map_limit must be an integer from 0 to 20")
        memory_entry[role].update({key: settings[key] for key in MEMORY_ENTRY_DEFAULTS[role] if key in settings})
    if set(orca) - {"stale_tab"}:
        raise ValueError(f"{path} [orca] takes stale_tab only")
    if "stale_tab" in orca:
        _stale_tab(orca["stale_tab"], f"{path} [orca] stale_tab")
    try:
        function_choice.validate(functions)
    except ValueError as exc:
        raise ValueError(f"{path}: {exc}") from None
    if "agent" in default:  # cos_command owns [default] host
        _agent_id(default["agent"], f"{path} [default]")
    for agent, settings in agents.items():
        _agent_id(agent, f"{path} [agents]")
        if not isinstance(settings, dict) or any(
                key not in ("model", "effort") or not isinstance(value, str) or not value
                for key, value in settings.items()):
            raise ValueError(f"{path} [agents.{agent}] takes nonempty model and effort strings only")
    for project, settings in projects.items():
        if not isinstance(settings, dict) or set(settings) - {"agent"}:
            raise ValueError(f"{path} [projects.{project}] takes agent only")
        if "agent" in settings:
            _agent_id(settings["agent"], f"{path} [projects.{project}]")
    return {"default": default, "agents": agents, "projects": projects, "functions": functions,
            "orca": orca, "memory_entry": memory_entry, "source": str(path)}


def _stale_tab(value, where: str) -> str:
    """The rename pattern for a replaced tab: a nonempty string using only {title} and {until}."""
    try:
        fields = {name for _, name, _, _ in string.Formatter().parse(value) if name is not None} \
            if isinstance(value, str) and value.strip() else None
    except ValueError:
        fields = None
    if fields is None or fields - STALE_FIELDS:
        raise ValueError(f"{where} must be a nonempty string using only {{title}} and {{until}}")
    return value


def memory_entry_policy(config: dict, role: str) -> dict[str, bool | int]:
    """Return explicit role-specific view/map/delta policy with defaults for old configs."""
    if role not in MEMORY_ENTRY_DEFAULTS:
        role = "worker"
    configured = config.get("memory_entry", {}).get(role, {})
    return {**MEMORY_ENTRY_DEFAULTS[role], **configured}


def stale_tab(config: dict) -> str | None:
    """[orca] stale_tab, or None: without it an old tab keeps its name (no rename)."""
    return (config.get("orca") or {}).get("stale_tab")


def resolve(config: dict, *, agent: str | None = None, project_ids: list[str] = (),
            model: str | None = None, effort: str | None = None) -> dict:
    """Pick the agent: explicit flag, then the first registered project, then the default."""
    if agent is None:
        agent = next((config["projects"][project]["agent"] for project in project_ids
                      if "agent" in config["projects"].get(project, {})), config["default"].get("agent"))
    if agent is None:
        raise ValueError(NO_AGENT)
    agent = _agent_id(agent, "--agent")
    settings = config["agents"].get(agent, {})
    model = model or settings.get("model")
    effort = effort or settings.get("effort")
    return {"agent": agent, "model": model, "effort": effort if model else None}


def resolve_function(config: dict, function: str, *, agent: str | None = None,
                     project_ids: list[str] = (), review: dict | None = None) -> function_choice.Choice:
    """Resolve one COS function (learn, ct_summary, orchestrator, delegate).

    Order: --agent > [projects.<ID>] (orchestrator/delegate) > [functions.<f>] > [functions.default]
    > legacy [default] agent (orchestrator/delegate) > learn's legacy review; nothing chosen is an error.
    `setup` always writes `[default] agent`, so the legacy table never reaches learn/ct_summary
    (it would replace Memory's own summary choice); `[functions.default]` is the explicit common agent.
    """
    override = {"agent": _agent_id(agent, "--agent")} if agent else None
    common = None
    if function in ("orchestrator", "delegate"):
        project_agent = next((config["projects"][project]["agent"] for project in project_ids
                              if "agent" in config["projects"].get(project, {})), None)
        if override is None and project_agent:
            override = {"agent": project_agent}  # a project is more specific than [functions.<name>]
        common = config["default"].get("agent")
    return function_choice.resolve(function, functions=config.get("functions"), common_agent=common,
                                   agents=config["agents"], review=review, override=override)


def launch_options(choice: dict) -> list[str]:
    """Orca requires --model whenever --effort is given."""
    options = ["--agent", choice["agent"]]
    if choice["model"]:
        options += ["--model", choice["model"]]
        if choice["effort"]:
            options += ["--effort", choice["effort"]]
    return options


def render(agent: str, agents: dict[str, dict], installed: list[str],
           functions: dict[str, dict] | None = None) -> str:
    """Write TOML by hand: the stdlib reads TOML but cannot write it."""
    lines = ["# COS オーケストレーターの端末ごとの設定（python3 -m cos_orchestrator setup が作成）",
             "# 委任・起動のエージェントは --agent > [projects.<ID>] > [default] の順に決まる", "",
             "[default]", f"agent = {json.dumps(agent)}", ""]
    for name in sorted(set(agents) | {agent} | set(installed)):
        settings = agents.get(name, {})
        key = name if re.fullmatch(r"[A-Za-z0-9_-]+", name) else json.dumps(name)
        lines.append(f"[agents.{key}]")
        lines += [f"{key} = {json.dumps(settings[key], ensure_ascii=False)}"
                  for key in ("model", "effort") if settings.get(key)]
        if not settings:
            lines.append("# model = \"<provider model id>\"  # effort には model が必要")
        lines.append("")
    lines += ["# プロジェクトごとの委任先（ID は Task Workspace の project_ids）", "# [projects.<ID>]",
              "# agent = \"<agent ID>\"", "",
              "# 機能ごとの実行役（learn・ct_summary は pi/codex/claude/apple-fm、orchestrator・delegate は pi/codex/claude/hermes）",
              "# [functions.default] は全機能の共通 agent  未指定は orchestrator・delegate=[default]、learn・ct_summary=Memory の設定 model 未指定はエージェント自身の既定", "",
             "# 会話入口（既定: 全体/projectは全機能on、workerはviewだけ）。mapは毎回DBから生成し、ファイル保存しない。",
             "# 各 role の map_limit は0..20（0は地図なし）。省略時20。unknown key は入口処理で無視する。",
             "# [memory_entry.global] / [memory_entry.project] / [memory_entry.worker]",
             "# view = true   # 起動・再開時の直近会話view",
             "# map = true    # 起動・再開・圧縮時の会話一覧",
             "# delta = true  # 各promptの新着分（falseなら同期だけして出力なし）",
             "# map_limit = 20", ""]
    for name in (function_choice.COMMON, *function_choice.FUNCTIONS):
        entry = (functions or {}).get(name)
        if entry:
            lines.append(f"[functions.{name}]")
            lines += [f"{key} = {json.dumps(entry[key], ensure_ascii=False)}"
                      for key in ("agent", "model", "effort") if entry.get(key)]
            lines.append("")
        else:
            lines += [f"# [functions.{name}]", "# agent = \"<agent ID>\"", ""]
    return "\n".join(lines)
