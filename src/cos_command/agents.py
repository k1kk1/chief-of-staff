"""Agent CLI registry: native arguments per agent for interactive (`here`) launch."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from .hosts import UnsupportedHost


@dataclass(frozen=True)
class AgentSpec:
    id: str
    interactive: Callable[[str | None, str | None, str], list[str]] | None  # foreground terminal (here)


def _codex_native(model, effort) -> list[str]:
    args = ["-m", model] if model else []
    return args + (["-c", f'model_reasoning_effort="{effort}"'] if effort else [])


def _claude_native(model, effort) -> list[str]:
    return (["--model", model] if model else []) + (["--effort", effort] if effort else [])


def _pi_native(model, effort) -> list[str]:
    return (["--model", model] if model else []) + (["--thinking", effort] if effort else [])


def _hermes_native(model, effort) -> list[str]:
    return (["-m", model] if model else []) + (["--reasoning", effort] if effort else [])


def _positional(prompt: str) -> list[str]:
    # claude/codex help documents no `--` terminator, so a leading dash would be read as an option.
    if prompt.startswith("-"):
        raise UnsupportedHost("prompt starting with '-' cannot be passed safely to this agent CLI")
    return [prompt]


REGISTRY: dict[str, AgentSpec] = {
    "codex": AgentSpec(
        "codex",
        interactive=lambda m, e, p: ["codex", *_codex_native(m, e), *_positional(p)]),
    "claude": AgentSpec(
        "claude",
        interactive=lambda m, e, p: ["claude", *_claude_native(m, e), *_positional(p)]),
    "pi": AgentSpec(
        "pi",
        interactive=lambda m, e, p: ["pi", *_pi_native(m, e), "--", p]),
    "hermes": AgentSpec(
        "hermes",
        interactive=lambda m, e, p: ["hermes", "chat", *_hermes_native(m, e), "-q", p]),
}


def spec(agent: str) -> AgentSpec:
    try:
        return REGISTRY[agent]
    except KeyError:
        raise UnsupportedHost(f"agent {agent!r} is not in the agent registry") from None


def interactive_argv(agent: str, model, effort, prompt: str) -> list[str]:
    found = spec(agent)
    if found.interactive is None:
        raise UnsupportedHost(f"agent {agent!r} has no confirmed interactive launch")
    return found.interactive(model, effort, prompt)
