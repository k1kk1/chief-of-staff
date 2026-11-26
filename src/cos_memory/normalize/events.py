"""共通イベントの型と kind 別の必須キー（詳細設計 §7.2）。

アダプタは Line を受け取り LineOutput（EventDraft・QuarantineDraft・保存しない件数）を返す。
取込（ingest.py）が秘匿化・切り詰め・ID の付与を行い EventRow・QuarantineRow にして保存する。
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any

EVENT_SCHEMA_VERSION = "1"

KINDS = (
    "user_message", "assistant_message", "tool_call", "tool_result", "error",
    "turn_start", "turn_end", "session_meta", "usage",
)

# safe_payload の共通キー（全 kind 取れない場合は欠落させず null）
COMMON_KEYS = ("cwd", "sidechain", "uuid", "turn_id")

# kind 別の必須キー（共通キーに加えて）。値を持たない場合に null を許すキーは NULLABLE_KEYS
REQUIRED_KEYS: dict[str, tuple[str, ...]] = {
    "user_message": ("text", "final"),
    "assistant_message": ("text", "final"),
    "tool_call": ("name", "call_id", "args_summary"),
    "tool_result": ("call_id", "outcome", "exit_codes", "ref"),
    "turn_start": ("turn_id", "reason", "duration_ms"),
    "turn_end": ("turn_id", "reason", "duration_ms"),
    "usage": ("tokens", "message_id"),
    "session_meta": (),
    "error": ("text",),
}

# null を許すキー：これが無くても quarantine にしない（§7.2）
NULLABLE_KEYS = frozenset(COMMON_KEYS) | {"reason", "duration_ms", "message_id"}

# 本文を持つ kind のうち 切り詰め（max_body_bytes）の対象のキー
BODY_KEYS = {
    "user_message": "text",
    "assistant_message": "text",
    "tool_result": "body",
    "error": "text",
}
ARGS_SUMMARY_MAX_CHARS = 200

# session_meta の許可リスト（取り込む項目はここだけ §7.2）：元のレコード → safe_payload のキー
SESSION_META_ALLOW: dict[str, tuple[str, ...]] = {
    "session_meta": ("cwd", "cli_version", "originator", "source", "model_provider", "git_branch"),
    "turn_context": ("cwd", "model", "effort", "approval_policy", "sandbox_policy_type"),
    "world_state": ("cwd",),
    "thread_settings_applied": ("cwd",),
}


@dataclass(frozen=True)
class Line:
    """アダプタへの入力：完全な 1 行（バイト位置つきの解析済み JSON）。"""
    byte_start: int
    byte_end: int
    record: Any
    ref: str  # source_id#generation:byte_start-byte_end


@dataclass
class EventDraft:
    kind: str
    occurred_at: str | None
    payload: dict


@dataclass
class QuarantineDraft:
    reason: str
    safe_meta: dict


@dataclass
class LineOutput:
    events: list[EventDraft] = field(default_factory=list)
    quarantines: list[QuarantineDraft] = field(default_factory=list)
    stats: Counter = field(default_factory=Counter)       # 保存しないレコードの件数（種別名ごと）
    format_version: str | None = None


@dataclass(frozen=True)
class EventRow:
    event_id: str
    session_id: str
    source_id: str
    generation: int
    byte_start: int
    byte_end: int
    kind: str
    occurred_at: str | None
    safe_payload: str       # JSON 文字列
    redaction_hits: int
    schema_version: str
    parser_version: str


@dataclass(frozen=True)
class QuarantineRow:
    item_key: str
    source_id: str
    generation: int
    byte_start: int
    byte_end: int
    reason: str
    safe_meta: str | None   # JSON 文字列


def missing_required(kind: str, payload: dict) -> list[str]:
    """payload に無い必須キー（共通キーを含む）を返す。キーが在れば値が null でも欠落とは見なさない。"""
    need = COMMON_KEYS + REQUIRED_KEYS[kind]
    return [key for key in need if key not in payload]
