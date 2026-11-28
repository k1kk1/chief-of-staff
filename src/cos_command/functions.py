"""Pure resolution of which LLM runner each COS function uses (AIDD-092 first stage).

No file, environment, or model access here: callers pass already-parsed tables.
"""
from __future__ import annotations

from dataclasses import dataclass

FUNCTIONS = ("learn", "ct_summary", "orchestrator", "delegate")

_MEMORY_AGENTS = frozenset({"pi", "codex", "claude", "apple-fm"})
_ORCH_AGENTS = frozenset({"pi", "codex", "claude", "hermes"})
AGENTS_BY_FUNCTION = {
    "learn": _MEMORY_AGENTS,
    "ct_summary": _MEMORY_AGENTS,
    "orchestrator": _ORCH_AGENTS,
    "delegate": _ORCH_AGENTS,
}

DEFAULT_AGENT = {"learn": "pi", "ct_summary": "apple-fm", "orchestrator": "pi", "delegate": "pi"}
# Built-in model per (function, agent); mirrors cos_memory.providers.DEFAULT_MODELS.
DEFAULT_MODEL = {("learn", "pi"): "openai/gpt-6-luna", ("ct_summary", "apple-fm"): "fm/system"}
_ENTRY_KEYS = frozenset({"agent", "model", "effort"})
COMMON = "default"  # [functions.default]: explicit common agent for every function that can run it
_ALL_AGENTS = _MEMORY_AGENTS | _ORCH_AGENTS


@dataclass(frozen=True)
class Choice:
    function: str
    agent: str
    model: str | None
    effort: str | None
    source: str  # override / functions / default / review / builtin


def validate(functions: dict | None) -> dict:
    """Check a `[functions.<name>]` table; return it normalised (unknown names/keys/agents rejected)."""
    functions = {} if functions is None else functions
    if not isinstance(functions, dict):
        raise ValueError("[functions] must be a table")
    for name, entry in functions.items():
        if name == COMMON:
            if not isinstance(entry, dict) or set(entry) != {"agent"}:
                raise ValueError("[functions.default] takes agent only")
            if entry["agent"] not in _ALL_AGENTS:
                raise ValueError(f"[functions.default] agent {entry['agent']!r} is not supported")
            continue
        if name not in FUNCTIONS:
            raise ValueError(f"[functions.{name}]: unknown function (expected {', '.join(FUNCTIONS)}, {COMMON})")
        if not isinstance(entry, dict) or set(entry) - _ENTRY_KEYS:
            raise ValueError(f"[functions.{name}] takes agent, model and effort only")
        for key, value in entry.items():
            if not isinstance(value, str) or not value:
                raise ValueError(f"[functions.{name}] {key} must be a non-empty string")
        agent = entry.get("agent")
        if agent is not None and agent not in AGENTS_BY_FUNCTION[name]:
            raise ValueError(f"[functions.{name}] agent {agent!r} is not supported for {name}")
    return functions


def resolve(function: str, *, functions: dict | None = None, common_agent: str | None = None,
            agents: dict | None = None, review: dict | None = None,
            override: dict | None = None) -> Choice:
    """Resolve agent/model/effort for one function.

    Precedence (agent): override > [functions.<f>] > [functions.default] > `common_agent` argument
    (legacy [default], passed by the caller) > legacy Memory [review] (learn only) > built-in.
    A common agent the function cannot run is skipped.
    Model/effort come from the same layer that chose the agent; an entry that names only
    effort or model keeps the agent chosen by lower layers. `agents` ([agents.<id>] legacy
    tables) fill model/effort for orchestrator and delegate only.
    """
    if function not in FUNCTIONS:
        raise ValueError(f"unsupported function {function!r}")
    allowed = AGENTS_BY_FUNCTION[function]
    # orchestrator/delegate keep accepting any valid Orca agent ID from --agent, [projects.<ID>] and legacy [default].
    open_ids = function in ("orchestrator", "delegate")
    entries = []  # (source, entry) highest first
    if override:
        entries.append(("override", dict(override)))
    functions = validate(functions)
    if functions.get(function):
        entries.append(("functions", functions[function]))
    explicit = functions.get(COMMON, {}).get("agent")
    if explicit is not None and explicit in allowed:
        entries.append(("default", {"agent": explicit}))
    if common_agent is not None and (open_ids or common_agent in allowed):
        entries.append(("default", {"agent": common_agent}))
    if function == "learn" and review:
        legacy = {k: review[k] for k in ("provider", "model", "effort") if review.get(k)}
        if "provider" in legacy:
            legacy["agent"] = legacy.pop("provider")
        entries.append(("review", legacy))

    agent, source = DEFAULT_AGENT[function], "builtin"
    for src, item in entries:
        if "agent" in item:
            if item["agent"] not in allowed and not (open_ids and src in ("override", "default")):
                raise ValueError(f"agent {item['agent']!r} is not supported for {function} ({src})")
            agent, source = item["agent"], src
            break

    model = effort = None
    for _src, item in entries:  # an entry only contributes when it targets the chosen agent
        if item.get("agent", agent) != agent:
            continue
        model = model or item.get("model")
        effort = effort or item.get("effort")
    if function in ("orchestrator", "delegate"):
        legacy_agent = (agents or {}).get(agent) or {}
        model = model or legacy_agent.get("model")
        effort = effort or legacy_agent.get("effort")
    model = model or DEFAULT_MODEL.get((function, agent))
    return Choice(function, agent, model, effort, source)


def resolve_all(**kwargs) -> dict[str, Choice]:
    return {name: resolve(name, **kwargs) for name in FUNCTIONS}
