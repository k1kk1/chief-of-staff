"""Agent CLI registry: native arguments per agent for each launch style.

Each style stays None until the argument shape was confirmed with the CLI's read-only help
(claude/codex/pi/hermes `--help`, `herdr --skill`, 2026-11-28); an unconfirmed style is refused before launch.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from .hosts import UnsupportedHost


@dataclass(frozen=True)
class AgentSpec:
    id: str
    interactive: Callable[[str | None, str | None, str], list[str]] | None  # foreground terminal (here)
    oneshot: Callable[[str | None, str | None, str], list[str]] | None  # print-and-exit (background)
    herdr_kind: str | None  # `herdr agent start --kind`; None when the kind name is unconfirmed
    herdr_args: Callable[[str | None, str | None], list[str]] | None = None  # native args after `--`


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
        interactive=lambda m, e, p: ["codex", *_codex_native(m, e), *_positional(p)],
        oneshot=lambda m, e, p: ["codex", "exec", *_codex_native(m, e), *_positional(p)],
        herdr_kind="codex", herdr_args=_codex_native),
    "claude": AgentSpec(
        "claude",
        interactive=lambda m, e, p: ["claude", *_claude_native(m, e), *_positional(p)],
        oneshot=lambda m, e, p: ["claude", "-p", *_claude_native(m, e), *_positional(p)],
        herdr_kind=None),
    "pi": AgentSpec(
        "pi",
        interactive=lambda m, e, p: ["pi", *_pi_native(m, e), "--", p],
        oneshot=lambda m, e, p: ["pi", "-p", *_pi_native(m, e), "--", p],
        herdr_kind=None),
    "hermes": AgentSpec(
        "hermes",
        interactive=lambda m, e, p: ["hermes", "chat", *_hermes_native(m, e), "-q", p],
        oneshot=lambda m, e, p: ["hermes", *_hermes_native(m, e), "-z", p],
        herdr_kind=None),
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


def oneshot_argv(agent: str, model, effort, prompt: str) -> list[str]:
    found = spec(agent)
    if found.oneshot is None:
        raise UnsupportedHost(f"agent {agent!r} has no confirmed one-shot launch")
    return found.oneshot(model, effort, prompt)


def herdr_start_args(agent: str, model, effort) -> tuple[str, list[str]]:
    found = spec(agent)
    if found.herdr_kind is None:
        raise UnsupportedHost(f"herdr kind for agent {agent!r} is unconfirmed; run `herdr agent` and register it")
    return found.herdr_kind, found.herdr_args(model, effort) if found.herdr_args else []
