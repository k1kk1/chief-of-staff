"""Per-host orchestrator settings: the default agent, per-agent model, per-project choice."""
from __future__ import annotations

import os
from pathlib import Path
import re
import string
from typing import Mapping
import tomllib

from cos_command import functions as function_choice
from cos_memory import entry_policy as _memory_entry_policy

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
STALE_FIELDS = frozenset({"title", "until"})
MEMORY_ENTRY_DEFAULTS = _memory_entry_policy.DEFAULTS
NO_AGENT = ("no default agent: set [default] agent in ~/.cos/config.toml "
            "(see docs/orchestrator/cos-orchestrator-setup.md) or pass --agent")


def cos_home(env: Mapping[str, str] | None = None) -> Path:
    environ = os.environ if env is None else env
    override = environ.get("COS_HOME")
    return Path(override) if override else Path(environ.get("HOME", str(Path.home()))) / ".cos"


def cos_workspace(env: Mapping[str, str] | None = None) -> Path:
    environ = os.environ if env is None else env
    override = environ.get("COS_WORKSPACE")
    return Path(override) if override else Path(environ.get("HOME", str(Path.home()))) / "COS"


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
                "memory_entry": _memory_entry_policy.normalize({}), "source": None}
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"could not read {path}: {exc}") from None
    default = raw.get("default", {})
    agents = raw.get("agents", {})
    projects = raw.get("projects", {})
    functions = raw.get("functions", {})
    orca = raw.get("orca", {})
    if not all(isinstance(part, dict) for part in (default, agents, projects, functions, orca)):
        raise ValueError(f"{path}: default, agents, projects, functions, orca must be tables")
    memory_entry = _memory_entry_policy.normalize(raw.get("memory_entry", {}), str(path))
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
    """Public compatibility wrapper over COS Memory's shared role-policy interpretation."""
    return _memory_entry_policy.policy_for(config, role)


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
    """Resolve one COS function (learn, ct_summary, orchestrator).

    Order: --agent > [projects.<ID>] (orchestrator) > [functions.<f>] > [functions.default]
    > [default] agent (orchestrator) > learn's legacy review; nothing chosen is an error.
    """
    override = {"agent": _agent_id(agent, "--agent")} if agent else None
    common = None
    if function == "orchestrator":
        project_agent = next((config["projects"][project]["agent"] for project in project_ids
                              if "agent" in config["projects"].get(project, {})), None)
        if override is None and project_agent:
            override = {"agent": project_agent}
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
