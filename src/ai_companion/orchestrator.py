"""Provider 呼出・出力検証・正規保存の順序を担う review 境界。"""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from typing import Callable, TypeVar

from .review.provider import Provider

T = TypeVar("T")
_nice_lock = threading.Lock()
_nice_applied = False


def _apply_nice_once(nice: int) -> None:
    """適用するプロセス優先度を一度だけ設定する。失敗時は後続呼出で再試行する。"""
    global _nice_applied
    if isinstance(nice, bool) or not isinstance(nice, int) or not 0 <= nice <= 19:
        raise ValueError("nice は 0..19 の整数でなければならない")
    with _nice_lock:
        if not _nice_applied:
            os.nice(nice)
            _nice_applied = True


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
    *,
    nice: int,
) -> ReviewResult:
    """Provider の raw text を検証し、成功した値だけを保存コールバックへ渡す。

    DB と job 状態は扱わない。呼出側は save に store の正規書込経路を渡す。
    provider=None は未処理のまま保留し、検証例外は保存せず呼出側へ返す。
    """
    if provider is None:
        return ReviewResult(state="pending")
    _apply_nice_once(nice)
    raw = provider.complete(prompt)
    value = validate(raw)
    save(value)
    return ReviewResult(state="completed", raw_text=raw, value=value)
