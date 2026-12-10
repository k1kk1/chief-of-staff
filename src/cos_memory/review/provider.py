"""実行役（Provider）の共通の形・失敗の種類と、名前からの作成。"""

from __future__ import annotations

from typing import Protocol


class Provider(Protocol):
    """実行役の共通の形。name / model は実行役名と要求したモデル last_model は応答で分かった実際のモデル（無ければ None）。"""
    name: str
    model: str | None
    effort: str | None
    last_model: str | None
    last_usage: tuple[int, int] | None

    def complete(self, prompt: str) -> str:
        """prompt text を受け取り raw response text を返す。"""



class ProviderError(RuntimeError):
    """実行役に依らない失敗。メッセージは理由コードだけ（応答本文・入力本文を残さない）。error_code は例外のクラス名。"""
    usage: tuple[int, int] | None = None


class ProviderUsageLimit(ProviderError):
    """利用上限（job を消費せず 上限の解除後に再実行する）。"""


class ProviderTimeout(ProviderError):
    pass


class ProviderUnavailable(ProviderError):
    pass


class ProviderExit(ProviderError):
    pass


class ProviderNoResponse(ProviderError):
    pass


from ..providers import DEFAULT_EFFORTS, DEFAULT_MODELS, EFFORTS, PROVIDER_NAMES, resolve_selection  # noqa: F401


def make_provider(name: str, *, model: str | None = None, effort: str | None = None,
                  purpose: str = "learn") -> Provider:
    """設定名から Provider を作る。purpose で learn / 会話要約の指示を選ぶ。"""
    if purpose not in {"learn", "conversation_summary"}:
        raise ValueError("未知の Provider purpose")
    model, effort = resolve_selection(name, model, effort)
    rules_path = None
    if purpose == "conversation_summary":
        from pathlib import Path
        rules_path = Path(__file__).resolve().parent / "rules" / "conversation" / "SKILL.md"
    if name == "apple-fm" and purpose == "learn":
        from .apple_fm_provider import AppleFmLearnProvider
        return AppleFmLearnProvider(model=model, effort=effort)
    if name in ("pi", "apple-fm"):
        from .pi_provider import PiProvider
        return PiProvider(model, effort=effort, name=name, **({"rules_path": rules_path} if rules_path else {}))
    from . import cli_provider
    return cli_provider.make(name, model, effort, **({"rules_path": rules_path} if rules_path else {}))
