"""機能別の実行役の選択（AIDD-092）：~/.cos/config.toml の明示指定を旧 [review] より優先する。

優先順（learn）：--provider > [functions.learn] > [functions.default] > 旧 [review] > 既定 pi/openai/gpt-6-luna。
ct_summary は旧 [review] を引き継がず 既定 apple-fm。純粋な選択だけで モデルも実行役も起動しない。
"""

from __future__ import annotations

from dataclasses import dataclass

from cos_command import functions as function_choice
from cos_orchestrator import config as cos_config

from .config import Config, ConfigError
from .providers import PROVIDER_NAMES


@dataclass(frozen=True)
class Selection:
    function: str
    provider: str            # pi / codex / claude / apple-fm（旧設定の none / fake はそのまま）
    model: str | None
    effort: str | None
    source: str              # override / functions / default / review / builtin


def _legacy_review(cfg: Config) -> dict | None:
    review = cfg.review
    if review.provider not in PROVIDER_NAMES:
        return None
    return {"provider": review.provider, "model": review.model("review"), "effort": review.effort}


def select_function(function: str, cfg: Config, *, provider: str | None = None, cos_config_path=None) -> Selection:
    """learn / ct_summary の実行役を決める。cos 設定が壊れていれば ConfigError。"""
    if function not in ("learn", "ct_summary"):
        raise ValueError(f"Memory が選ぶ機能は learn / ct_summary のみ: {function!r}")
    try:
        loaded = cos_config.load(cos_config_path)
        choice = cos_config.resolve_function(
            loaded, function, agent=provider,
            review=_legacy_review(cfg) if function == "learn" else None)
    except ValueError as exc:
        raise ConfigError(str(exc)) from None
    if function == "learn" and choice.source in ("review", "builtin") and cfg.review.provider in ("none", "fake"):
        # 明示指定が無く 旧 [review] が none / fake なら 従来どおり実行役を起動しない（試験用 fake も維持）
        return Selection(function, cfg.review.provider, None, None, "review")
    return _from_choice(choice)


def _from_choice(choice: function_choice.Choice) -> Selection:
    return Selection(choice.function, choice.agent, choice.model, choice.effort, choice.source)
