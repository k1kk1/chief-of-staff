"""Orchestrator settings in config.toml: the default agent, per-agent model, per-project choice."""
from __future__ import annotations

import os
from pathlib import Path
import re
from typing import Mapping
import tomllib

from cos_command import functions as function_choice
from cos_memory import entry_policy as _memory_entry_policy
from cos_memory.config import resolve_paths

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
TABLES = ("default", "agents", "projects", "functions", "memory_entry")
MEMORY_ENTRY_DEFAULTS = _memory_entry_policy.DEFAULTS
NO_AGENT = ("no default agent: set [default] agent in ~/.cos/config.toml "
            "(see docs/orchestrator/cos-orchestrator-setup.md) or pass --agent")


def cos_home(env: Mapping[str, str] | None = None) -> Path:
    return resolve_paths(None if env is None else dict(env)).home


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
        return {"default": {}, "agents": {}, "projects": {}, "functions": {},
                "memory_entry": _memory_entry_policy.normalize({}), "source": None}
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"could not read {path}: {exc}") from None
    for table in raw:
        if table not in TABLES:
            raise ValueError(f"{path}: unknown table [{table}]; expected only {', '.join(TABLES)}")
    default = raw.get("default", {})
    agents = raw.get("agents", {})
    projects = raw.get("projects", {})
    functions = raw.get("functions", {})
    if not all(isinstance(part, dict) for part in (default, agents, projects, functions)):
        raise ValueError(f"{path}: default, agents, projects, functions must be tables")
    memory_entry = _memory_entry_policy.normalize(raw.get("memory_entry", {}), str(path))
    if set(default) - {"agent"}:
        raise ValueError(f"{path} [default] takes agent only")
    try:
        function_choice.validate(functions)
    except ValueError as exc:
        raise ValueError(f"{path}: {exc}") from None
    if "agent" in default:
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
            "memory_entry": memory_entry, "source": str(path)}


def memory_entry_policy(config: dict, role: str) -> dict[str, bool | int]:
    """The entry policy of one role, as COS Memory itself reads it."""
    return _memory_entry_policy.policy_for(config, role)


def resolve_function(config: dict, function: str, *, agent: str | None = None,
                     project_ids: list[str] = ()) -> function_choice.Choice:
    """Resolve one COS function (learn, ct_summary, orchestrator).

    Order: --agent > [projects.<ID>] (orchestrator) > [functions.<f>] > [functions.default]
    > [default] agent (orchestrator); nothing chosen is an error.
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
                                   agents=config["agents"], override=override)
