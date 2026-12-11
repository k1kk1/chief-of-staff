"""Shared stdlib-only parser for COS Memory conversation-entry role policy."""
from __future__ import annotations

import os
from pathlib import Path
import tomllib
from typing import Mapping

DEFAULTS = {
    "global": {"view": True, "map": True, "delta": True, "map_limit": 20},
    "project": {"view": True, "map": True, "delta": True, "map_limit": 20},
    "worker": {"view": True, "map": False, "delta": False, "map_limit": 20},
}


def normalize(raw: object, where: str = "config") -> dict[str, dict[str, bool | int]]:
    """Validate [memory_entry.*] and fill role defaults; an unknown role or key is an error."""
    if not isinstance(raw, dict):
        raise ValueError(f"{where}: memory_entry must be a table")
    unknown = sorted(set(raw) - set(DEFAULTS))
    if unknown:
        raise ValueError(f"{where}: unknown [memory_entry.{unknown[0]}]; expected only {', '.join(DEFAULTS)}")
    policies = {role: dict(settings) for role, settings in DEFAULTS.items()}
    for role in DEFAULTS:
        settings = raw.get(role, {})
        if not isinstance(settings, dict):
            raise ValueError(f"{where} [memory_entry.{role}] must be a table")
        extra = sorted(set(settings) - set(DEFAULTS[role]))
        if extra:
            raise ValueError(f"{where} [memory_entry.{role}] unknown key {extra[0]}; "
                             f"expected only {', '.join(DEFAULTS[role])}")
        for key in ("view", "map", "delta"):
            if key in settings and type(settings[key]) is not bool:
                raise ValueError(f"{where} [memory_entry.{role}] {key} must be true or false")
        if "map_limit" in settings and (
                type(settings["map_limit"]) is not int or not 0 <= settings["map_limit"] <= 20):
            raise ValueError(f"{where} [memory_entry.{role}] map_limit must be an integer from 0 to 20")
        policies[role].update({key: settings[key] for key in DEFAULTS[role] if key in settings})
    return policies


def policy_for(config: Mapping, role: str) -> dict[str, bool | int]:
    """Return the normalized policy for a role from a loaded orchestrator config."""
    return normalize(config.get("memory_entry", {}))[role]


def load_policy(role: str, *, path: Path | None = None,
                env: Mapping[str, str] | None = None) -> dict[str, bool | int]:
    """Load just the shared memory-entry policy; COS Memory never imports its orchestrator."""
    if path is None:
        environ = os.environ if env is None else env
        home = environ.get("COS_HOME")
        if not home:
            home = str(Path(environ.get("HOME", str(Path.home()))) / ".cos")
        path = Path(home) / "config.toml"
    path = Path(path)
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return normalize({})[role]
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"could not read {path}: {exc}") from None
    if not isinstance(raw, dict):
        raise ValueError(f"{path}: expected a TOML table")
    return normalize(raw.get("memory_entry", {}), str(path))[role]
