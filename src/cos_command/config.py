"""Host configuration and resolution for the COS command entry point."""
from __future__ import annotations

from pathlib import Path
import tomllib

from . import functions as function_choice

HOSTS_BY_USE = {
    "start": frozenset({"orca", "herdr", "here"}),
    "delegate": frozenset({"orca", "herdr", "background"}),
}


def load(path: Path) -> dict:
    """Load host settings without altering the legacy cos_orchestrator config schema."""
    path = Path(path)
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raw = {}
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"could not read {path}: {exc}") from None

    # [orca] (stale_tab) is checked by cos_orchestrator.config
    if not isinstance(raw, dict) or set(raw) - {"default", "start", "delegate", "projects", "agents", "functions",
                                                "orca", "memory_entry"}:
        raise ValueError(f"{path}: expected only default, start, delegate, projects, agents, functions, "
                         "orca, and memory_entry tables")
    result = {"default": "orca", "start": None, "delegate": None, "projects": {}, "functions": {}, "source": str(path)}
    for section in ("default", "start", "delegate"):
        table = raw.get(section, {})
        if not isinstance(table, dict) or set(table) - {"host", "agent"}:
            raise ValueError(f"{path} [{section}] takes host and legacy agent only")
        if "host" in table:
            _host(table["host"], f"{path} [{section}]")
            result[section] = table["host"]
    agents = raw.get("agents", {})
    if not isinstance(agents, dict):
        raise ValueError(f"{path} [agents] must be a table")
    for agent, settings in agents.items():
        # model/effort stay owned by cos_orchestrator.config; accept the legacy shape only.
        if not isinstance(settings, dict) or set(settings) - {"model", "effort"}:
            raise ValueError(f"{path} [agents.{agent}] takes model and effort only")
    try:
        result["functions"] = function_choice.validate(raw.get("functions", {}))
    except ValueError as exc:
        raise ValueError(f"{path}: {exc}") from None
    projects = raw.get("projects", {})
    if not isinstance(projects, dict):
        raise ValueError(f"{path} [projects] must be a table")
    for project, settings in projects.items():
        if not isinstance(settings, dict) or set(settings) - {"host", "agent"}:
            raise ValueError(f"{path} [projects.{project}] takes host and legacy agent only")
        if "host" in settings:
            _host(settings["host"], f"{path} [projects.{project}]")
            result["projects"][project] = settings["host"]
    return result


def _host(value, where: str) -> str:
    if not isinstance(value, str) or value not in {"orca", "herdr", "here", "background"}:
        raise ValueError(f"{where}: unknown host {value!r}")
    return value


def resolve(config: dict, *, use: str, host: str | None = None,
            project_ids: list[str] = ()) -> str:
    """Resolve CLI > first matching project > use-specific > default > orca."""
    if use not in HOSTS_BY_USE:
        raise ValueError(f"unsupported use {use!r}")
    candidate = host
    if candidate is None:
        candidate = next((config["projects"][project] for project in project_ids
                          if project in config["projects"]), None)
    if candidate is None:
        candidate = config.get(use) or config.get("default") or "orca"
    candidate = _host(candidate, "--host")
    if candidate not in HOSTS_BY_USE[use]:
        raise ValueError(f"host {candidate!r} does not support {use}")
    return candidate
