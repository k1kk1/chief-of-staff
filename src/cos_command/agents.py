"""Agent CLI registry: native arguments per agent for the interactive launch in the current terminal."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable


class UnsupportedAgent(ValueError):
    """The agent cannot be started by `cos start`; nothing was started."""


@dataclass(frozen=True)
class AgentSpec:
    id: str
    interactive: Callable[[str | None, str | None, str], list[str]] | None  # foreground terminal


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
        raise UnsupportedAgent("prompt starting with '-' cannot be passed safely to this agent CLI")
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


# Delegate-only agents run as Orca workers, never as the orchestrator in this terminal.
DELEGATE_ONLY = frozenset({"antigravity"})


def spec(agent: str) -> AgentSpec:
    if agent in DELEGATE_ONLY:
        raise UnsupportedAgent(f"{agent} は cos start 非対応（委任先専用）")
    try:
        return REGISTRY[agent]
    except KeyError:
        raise UnsupportedAgent(f"{agent} は cos start 非対応（対応: {', '.join(REGISTRY)}）") from None


def interactive_argv(agent: str, model, effort, prompt: str) -> list[str]:
    found = spec(agent)
    if found.interactive is None:
        raise UnsupportedAgent(f"agent {agent!r} has no confirmed interactive launch")
    return found.interactive(model, effort, prompt)
