"""Launch choice for the orchestrator and delegate functions (AIDD-092): per-function config, flags on top."""
from __future__ import annotations

from . import config


def launch_choice(cfg: dict, function: str, *, agent: str | None = None, project_ids: list[str] = (),
                  model: str | None = None, effort: str | None = None) -> dict:
    """Same shape as `config.resolve`; `--model`/`--effort` beat the configured ones."""
    picked = config.resolve_function(cfg, function, agent=agent, project_ids=project_ids)
    model = model or picked.model
    return {"agent": picked.agent, "model": model, "effort": (effort or picked.effort) if model else None}
