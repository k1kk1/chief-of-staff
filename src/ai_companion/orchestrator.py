"""Provider 呼出・出力検証・正規保存の順序を担う review 境界。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, TypeVar

from .review.provider import Provider

T = TypeVar("T")


@dataclass(frozen=True)
class ReviewResult:
    state: str
    raw_text: str | None = None
    value: object | None = None


def execute_review(
    provider: Provider | None,
    prompt: str,
    validate: Callable[[str], T],
    save: Callable[[T], object],
) -> ReviewResult:
    """Provider の raw text を検証し、成功した値だけを保存コールバックへ渡す。

    DB と job 状態は扱わない。呼出側は save に store の正規書込経路を渡す。
    provider=None は未処理のまま保留し、検証例外は保存せず呼出側へ返す。
    """
    if provider is None:
        return ReviewResult(state="pending")
    raw = provider.complete(prompt)
    value = validate(raw)
    save(value)
    return ReviewResult(state="completed", raw_text=raw, value=value)
