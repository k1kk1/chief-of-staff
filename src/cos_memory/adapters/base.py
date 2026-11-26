"""Adapter の契約（詳細設計 §7.2）。

- 入力：1 バッチ分の完全な行（バイト位置つきの解析済み JSON）を順に convert へ渡す
- 出力：共通イベント・隔離項目・保存しないレコードの件数
- 状態：begin_batch で初期化し バッチをまたいで持ち越さない（状態を要するのは Codex の終了コードの対応づけだけ）
- 同じバイト範囲を同じ parser_version と同じバッチ境界で処理した結果は同じ（決定的）
- 意味の評価はしない（形式の変換だけ）
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any

from ..util import safe_id
from ..normalize.events import (
    EventDraft, Line, LineOutput, QuarantineDraft, missing_required,
)


class LineBuilder:
    """1 行の変換結果を組み立てる。必須キーの元が無いイベントは unknown_format の隔離へ回す。"""

    def __init__(self) -> None:
        self.out = LineOutput()

    def event(self, kind: str, occurred_at: str | None, payload: dict, *,
              type_name: str, missing: tuple[str, ...] | list[str] = ()) -> None:
        if missing:
            self.quarantine("unknown_format", {"type": type_name, "missing": sorted(missing)})
            return
        lacking = missing_required(kind, payload)
        if lacking:  # アダプタの不具合（キーの付け忘れ）
            raise ValueError(f"{type_name}: {kind} の必須キーが無い: {lacking}")
        self.out.events.append(EventDraft(kind=kind, occurred_at=occurred_at, payload=payload))

    def quarantine(self, reason: str, safe_meta: dict) -> None:
        self.out.quarantines.append(QuarantineDraft(reason=reason, safe_meta=safe_meta))

    def count(self, name: str, n: int = 1) -> None:
        self.out.stats[name] += n

    def format_version(self, value: object) -> None:
        safe = safe_id(value)
        if safe is not None:
            self.out.format_version = safe


@dataclass(frozen=True)
class ScanInfo:
    """discover の走査で 1 レコードから取り出す項目（ネイティブのセッション ID・cwd・ログの版）。"""
    native_id: str | None = None
    cwd: str | None = None
    version: str | None = None


UUID_PATTERN = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"


class Adapter:
    """形式の変換だけを行う。サブクラスは convert を実装する。"""

    agent_kind: str = ""

    @property
    def parser_version(self) -> str:
        raise NotImplementedError

    def begin_batch(self) -> None:
        """バッチの開始で状態を初期化する。"""

    def convert(self, line: Line) -> LineOutput:
        raise NotImplementedError

    def end_batch(self) -> Counter:
        """バッチの終わりに残った状態から出る件数（保存しないレコードの件数）を返す。"""
        return Counter()

    def scan_record(self, record: Any) -> ScanInfo:
        """discover の走査：ネイティブのセッション ID・cwd・版を取り出す（形式の知識だけ）。"""
        return ScanInfo()

    def fallback_session_id(self, path: str) -> str | None:
        """レコードに ID が無いときのファイル名の UUID（§7.1）。"""
        return None


# --- 変換の共通ヘルパー --------------------------------------------------------------

def dig(obj: Any, *keys: str) -> Any:
    """入れ子の辞書を安全にたどる。途中が辞書でなければ None。"""
    cur = obj
    for key in keys:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(key)
    return cur


def str_or_none(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def nonempty_str(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def int_or_none(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def join_text_parts(parts: Any) -> str | None:
    """部品の配列（{"text": ...}）の text を改行でつなぐ。文字列はそのまま。それ以外は None。"""
    if isinstance(parts, str):
        return parts
    if not isinstance(parts, list):
        return None
    texts: list[str] = []
    for part in parts:
        if isinstance(part, str):
            texts.append(part)
        elif isinstance(part, dict) and isinstance(part.get("text"), str):
            texts.append(part["text"])
    return "\n".join(texts)


_NUM_KEY = re.compile(r"[A-Za-z0-9_]{1,64}")


def numeric_items(d: Any, depth: int = 1) -> dict[str, int | float]:
    """使用量の数値項目だけを集める（入れ子は depth の深さまで a.b の形）。文字列・真偽値・配列は捨てる。"""
    out: dict[str, int | float] = {}
    if not isinstance(d, dict):
        return out
    for key, value in d.items():
        if not isinstance(key, str) or not _NUM_KEY.fullmatch(key) or isinstance(value, bool):
            continue
        if isinstance(value, (int, float)):
            if isinstance(value, float) and not math.isfinite(value):
                continue
            out[key] = value
        elif isinstance(value, dict) and depth > 0:
            for sub_key, sub_value in numeric_items(value, depth - 1).items():
                out[f"{key}.{sub_key}"] = sub_value
    return out


def command_text(value: Any) -> str | None:
    """実行コマンドの文字列（文字列または文字列の配列）。"""
    if isinstance(value, str):
        return value
    if isinstance(value, list) and value and all(isinstance(x, str) for x in value):
        return " ".join(value)
    return None
