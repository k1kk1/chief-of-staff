"""Provider のテキスト入出力契約。外部接続は OD-04 決定後に別途実装する。"""

from __future__ import annotations

from typing import Protocol


class Provider(Protocol):
    def complete(self, prompt: str) -> str:
        """prompt text を受け取り raw response text を返す。"""


class FakeProvider:
    """テスト専用の固定応答 Provider。通信・永続化・prompt 解釈を行わない。"""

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


def make_provider(name: str, *, fake_response: str | None = None, model: str | None = None) -> Provider | None:
    """設定名から Provider を作る。none は provider を作らず、未知名は拒否する。"""
    if name == "none":
        return None
    if name == "fake":
        if fake_response is None:
            raise ValueError("fake provider にはテストから固定 response を渡す必要がある")
        return FakeProvider(fake_response)
    if name == "pi":
        from .pi_provider import DEFAULT_MODEL, PiProvider
        return PiProvider(model or DEFAULT_MODEL)
    raise ValueError("利用できる provider は none / fake / pi のみ")
