"""Per-host orchestrator settings: the default agent, per-agent model, per-project choice."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
from typing import Mapping
import tomllib

from cos_command import functions as function_choice

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
# Used when no config file exists yet; `setup` writes the same values.
DEFAULT_AGENT = "pi"
DEFAULT_AGENT_SETTINGS = {"pi": {"model": "openai/gpt-6.1-terra", "effort": "medium"}}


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
    """Return the validated config; a missing file means the built-in default."""
    path = config_path() if path is None else Path(path)
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"default": {"agent": DEFAULT_AGENT}, "agents": json.loads(json.dumps(DEFAULT_AGENT_SETTINGS)),
                "projects": {}, "functions": {}, "source": None}
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"could not read {path}: {exc}") from None
    default = raw.get("default", {"agent": DEFAULT_AGENT})  # 表が無いときだけ既定 pi 明示した不正な表は下で拒否
    agents = raw.get("agents", {})
    projects = raw.get("projects", {})
    functions = raw.get("functions", {})
    if not all(isinstance(part, dict) for part in (default, agents, projects, functions)):
        raise ValueError(f"{path}: default, agents, projects, functions must be tables")
    try:
        function_choice.validate(functions)
    except ValueError as exc:
        raise ValueError(f"{path}: {exc}") from None
    _agent_id(default.get("agent"), f"{path} [default]")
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
            "source": str(path)}


def resolve(config: dict, *, agent: str | None = None, project_ids: list[str] = (),
            model: str | None = None, effort: str | None = None) -> dict:
    """Pick the agent: explicit flag, then the first registered project, then the default."""
    if agent is None:
        agent = next((config["projects"][project]["agent"] for project in project_ids
                      if "agent" in config["projects"].get(project, {})), config["default"]["agent"])
    agent = _agent_id(agent, "--agent")
    settings = config["agents"].get(agent, {})
    model = model or settings.get("model")
    effort = effort or settings.get("effort")
    return {"agent": agent, "model": model, "effort": effort if model else None}


def resolve_function(config: dict, function: str, *, agent: str | None = None,
                     project_ids: list[str] = (), review: dict | None = None) -> function_choice.Choice:
    """Resolve one COS function (learn, ct_summary, orchestrator, delegate).

    Order: --agent > [projects.<ID>] (orchestrator/delegate) > [functions.<f>] > [functions.default]
    > legacy [default] agent (orchestrator/delegate) > learn's legacy review > built-in.
    `setup` always writes `[default] agent = "pi"`, so the legacy table never reaches learn/ct_summary
    (it would replace the built-in apple-fm summary); `[functions.default]` is the explicit common agent.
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
              "# [functions.default] は全機能の共通 agent  未指定の既定: learn=pi/openai/gpt-6-luna ct_summary=apple-fm orchestrator・delegate=[default]"]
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
