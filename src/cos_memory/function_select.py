"""機能別の実行役の選択（AIDD-092）：~/.cos/config.toml の明示指定を旧 [review] より優先する。

優先順（learn）：--provider > [functions.learn] > [functions.default] > 旧 [review] > 既定 pi/openai/gpt-6-luna。
ct_summary は旧 [review] を引き継がず 既定 apple-fm。純粋な選択だけで モデルも実行役も起動しない。
~/.cos/config.toml の [functions] は標準ライブラリだけで読む（Memory は cos_command / cos_orchestrator に依存しない 設定の形は両側で同じに保つ）。
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

from .config import Config, ConfigError
from .providers import DEFAULT_MODELS, PROVIDER_NAMES

_FUNCTIONS = ("learn", "ct_summary")
_OTHER_FUNCTIONS = ("orchestrator", "delegate")  # Orchestrator の機能 agent の可否は cos_orchestrator が判断する
_COMMON = "default"
_ENTRY_KEYS = frozenset({"agent", "model", "effort"})
# COS recognizes Hermes as an agent, though Memory cannot execute it.
_KNOWN_COMMON_AGENTS = frozenset((*PROVIDER_NAMES, "hermes"))
_DEFAULT_AGENT = {"learn": "pi", "ct_summary": "apple-fm"}


@dataclass(frozen=True)
class Selection:
    function: str
    provider: str            # pi / codex / claude / apple-fm（旧設定の none / fake はそのまま）
    model: str | None
    effort: str | None
    source: str              # override / functions / default / review / builtin


def _cos_config_path() -> Path:
    home = os.environ.get("COS_HOME")
    return (Path(home) if home else Path(os.environ.get("HOME", str(Path.home()))) / ".cos") / "config.toml"


def _load_functions(path) -> dict:
    """cos 設定の [functions] を読んで検証する。ファイルが無ければ空。壊れていれば ValueError。"""
    path = _cos_config_path() if path is None else Path(path)
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"could not read {path}: {exc}") from None
    functions = raw.get("functions", {})
    if not isinstance(functions, dict):
        raise ValueError(f"{path}: functions must be a table")
    try:
        _validate(functions)
    except ValueError as exc:
        raise ValueError(f"{path}: {exc}") from None
    return functions


def _validate(functions: dict) -> None:
    for name, entry in functions.items():
        if name == _COMMON:
            if not isinstance(entry, dict) or set(entry) != {"agent"}:
                raise ValueError("[functions.default] takes agent only")
            if not isinstance(entry["agent"], str) or not entry["agent"]:
                raise ValueError("[functions.default] agent must be a non-empty string")
            if entry["agent"] not in _KNOWN_COMMON_AGENTS:
                raise ValueError(f"[functions.default] agent {entry['agent']!r} is not supported")
            continue
        if name not in _FUNCTIONS and name not in _OTHER_FUNCTIONS:
            raise ValueError(f"[functions.{name}]: unknown function")
        if not isinstance(entry, dict) or set(entry) - _ENTRY_KEYS:
            raise ValueError(f"[functions.{name}] takes agent, model and effort only")
        for key, value in entry.items():
            if not isinstance(value, str) or not value:
                raise ValueError(f"[functions.{name}] {key} must be a non-empty string")
        if name in _FUNCTIONS and "agent" in entry and entry["agent"] not in PROVIDER_NAMES:
            raise ValueError(f"[functions.{name}] agent {entry['agent']!r} is not supported for {name}")


def _legacy_review(cfg: Config) -> dict | None:
    review = cfg.review
    if review.provider not in PROVIDER_NAMES:
        return None
    return {"agent": review.provider, "model": review.model("review"), "effort": review.effort}


def select_function(function: str, cfg: Config, *, provider: str | None = None, cos_config_path=None) -> Selection:
    """learn / ct_summary の実行役を決める。cos 設定が壊れていれば ConfigError。"""
    if function not in _FUNCTIONS:
        raise ValueError(f"Memory が選ぶ機能は learn / ct_summary のみ: {function!r}")
    try:
        functions = _load_functions(cos_config_path)
    except ValueError as exc:
        raise ConfigError(str(exc)) from None
    entries = []  # (source, entry) 優先順
    if provider:
        if provider not in PROVIDER_NAMES:
            raise ConfigError(f"agent {provider!r} is not supported for {function} (override)")
        entries.append(("override", {"agent": provider}))
    if functions.get(function):
        entries.append(("functions", functions[function]))
    common = functions.get(_COMMON, {}).get("agent")
    if common in PROVIDER_NAMES:  # Memory が動かせない共通 agent は読み飛ばす
        entries.append(("default", {"agent": common}))
    legacy = _legacy_review(cfg) if function == "learn" else None
    if legacy:
        entries.append(("review", legacy))

    agent, source = _DEFAULT_AGENT[function], "builtin"
    for src, item in entries:
        if "agent" in item:
            agent, source = item["agent"], src
            break
    if function == "learn" and source in ("review", "builtin") and cfg.review.provider in ("none", "fake"):
        # 明示指定が無く 旧 [review] が none / fake なら 従来どおり実行役を起動しない（試験用 fake も維持）
        return Selection(function, cfg.review.provider, None, None, "review")
    model = effort = None
    for _src, item in entries:  # 選ばれた agent を指す層だけが model / effort を与える
        if item.get("agent", agent) != agent:
            continue
        model = model or item.get("model")
        effort = effort or item.get("effort")
    if not model and (function, agent) in (("learn", "pi"), ("ct_summary", "apple-fm")):
        model = DEFAULT_MODELS[agent]
    return Selection(function, agent, model, effort, source)
