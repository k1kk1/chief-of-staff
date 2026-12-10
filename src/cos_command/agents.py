"""Agent CLI registry: native arguments per agent for the interactive launch in the current terminal."""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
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


def _antigravity_native(model, effort) -> list[str]:
    return (["--model", model] if model else []) + (["--effort", effort] if effort else [])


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
    # `agy --prompt-interactive <value>` always takes the next argument as the prompt, even with a leading dash.
    "antigravity": AgentSpec(
        "antigravity",
        interactive=lambda m, e, p: ["agy", *_antigravity_native(m, e), "--prompt-interactive", p]),
}


def spec(agent: str) -> AgentSpec:
    try:
        return REGISTRY[agent]
    except KeyError:
        raise UnsupportedAgent(f"{agent} は cos start 非対応（対応: {', '.join(REGISTRY)}）") from None


def interactive_argv(agent: str, model, effort, prompt: str) -> list[str]:
    found = spec(agent)
    if found.interactive is None:
        raise UnsupportedAgent(f"agent {agent!r} has no confirmed interactive launch")
    return found.interactive(model, effort, prompt)


# --- sessions with a conversation ID (`cos start`, `cos task start|resume`) ---------------------------------------

# How each agent is kept from reading the excluded workspace rules (rules.py). Codex and Antigravity stop their
# upward search at the Git root (or read only the working folder), so they need nothing.
RULE_METHODS = {"claude": "claudeMdExcludes", "pi": "pi-extension", "codex": "not_needed", "antigravity": "not_needed"}
# Conversation IDs: claude and pi take one chosen before the launch; codex is matched afterwards from its own
# session log; Antigravity is not supported yet (the session always starts a new conversation).
ASSIGNED_IDS = frozenset({"claude", "pi"})
RESUMABLE = frozenset({"claude", "pi", "codex"})


@dataclass
class SessionLaunch:
    argv: list[str]
    env: dict[str, str] = field(default_factory=dict)
    method: str = "none"


def session_argv(agent: str, model, effort, prompt: str, *, exclude: list[str] = (), pi_extension: Path | None = None,
                 conversation: str | None = None, resume: bool = False) -> SessionLaunch:
    """argv (and added environment) for one orchestrator (nothing excluded) or task session.

    conversation is the ID chosen for a new claude/pi conversation, or with resume the recorded ID to continue
    (claude --resume, pi --session-id in the same folder, codex resume). The excluded rules are passed again on
    resume: a resumed Claude conversation would otherwise read them back.
    """
    spec(agent)
    if resume and (agent not in RESUMABLE or not conversation):
        raise UnsupportedAgent(f"{agent} の会話の再開には対応していない")
    method = RULE_METHODS[agent] if exclude else "none"
    if agent == "claude":
        ids = (["--resume", conversation] if resume else ["--session-id", conversation]) if conversation else []
        # Both spellings when the workspace is reached through a symlink: Claude may report either.
        paths = list(dict.fromkeys(variant for path in exclude for variant in (path, os.path.realpath(path))))
        rules = ["--settings", json.dumps({"claudeMdExcludes": paths}, ensure_ascii=False)] if exclude else []
        return SessionLaunch(["claude", *_claude_native(model, effort), *ids, *rules, *_positional(prompt)], {}, method)
    if agent == "pi":
        ids = ["--session-id", conversation] if conversation else []
        rules = ["-e", str(pi_extension)] if exclude else []
        env = {"COS_RULES_EXCLUDE": json.dumps(exclude, ensure_ascii=False)} if exclude else {}
        return SessionLaunch(["pi", *_pi_native(model, effort), *ids, *rules, "--", prompt], env, method)
    if agent == "codex":
        head = ["codex", "resume", *_codex_native(model, effort), conversation] if resume else ["codex", *_codex_native(model, effort)]
        return SessionLaunch([*head, *_positional(prompt)], {}, method)
    return SessionLaunch(interactive_argv(agent, model, effort, prompt), {}, method)
