"""Provider のテキスト入出力契約。外部接続は OD-04 決定後に別途実装する。"""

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



class BoundedProvider(Protocol):
    """Optional capability; cap must include every generated token, including hidden reasoning."""
    last_usage: tuple[int, int] | None

    def complete_bounded(self, prompt: str, *, max_output_tokens: int) -> str:
        """Complete only if total generated output stays within the hard token cap."""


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


class FakeProvider:
    """テスト専用の固定応答 Provider。通信・永続化・prompt 解釈を行わない。"""

    name = "fake"
    model = None
    effort = None
    last_model = None
    last_usage = None

    def __init__(self, response: str):
        if not isinstance(response, str):
            raise TypeError("fake response は文字列でなければならない")
        self.response = response
        self.prompts: list[str] = []

    def complete(self, prompt: str) -> str:
        if not isinstance(prompt, str):
            raise TypeError("prompt は文字列でなければならない")
        self.prompts.append(prompt)
        return self.response

    def complete_bounded(self, prompt: str, *, max_output_tokens: int) -> str:
        """Test-only hard-cap simulation; production providers must prove their own cap."""
        if isinstance(max_output_tokens, bool) or not isinstance(max_output_tokens, int) or max_output_tokens < 1:
            raise ValueError("max_output_tokens must be a positive integer")
        # The fixture provider treats each UTF-8 byte as one output token, a
        # conservative test contract that cannot silently exceed the requested cap.
        if len(self.response.encode("utf-8")) > max_output_tokens:
            raise ProviderNoResponse("fake_output_cap_exceeded")
        self.prompts.append(prompt)
        self.last_usage = (len(prompt.encode("utf-8")), len(self.response.encode("utf-8")))
        return self.response


def make_provider(name: str, *, fake_response: str | None = None, model: str | None = None,
                  effort: str | None = None, purpose: str = "learn") -> Provider | None:
    """設定名から Provider を作る。purpose で learn / 会話要約の指示を選ぶ。"""
    if name == "none":
        return None
    if name == "fake":
        if fake_response is None:
            raise ValueError("fake provider にはテストから固定 response を渡す必要がある")
        return FakeProvider(fake_response)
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
