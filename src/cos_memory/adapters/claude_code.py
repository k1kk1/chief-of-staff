"""Claude Code（~/.claude/projects/<符号化した cwd>/<sessionId>.jsonl とサブエージェント）のアダプタ（詳細設計 §7.2）。

状態を持たない変換。終了コードの欄は無く message.content[].is_error と本文で判定する。
call_id は tool_call が message.content[].id tool_result が tool_use_id（§7.5）。
"""

from __future__ import annotations

import json
import re
from pathlib import PurePath
from typing import Any

from ..normalize.events import Line, LineOutput
from ..util import safe_id, safe_name, strip_file_uri, to_utc_iso
from .base import (
    UUID_PATTERN, Adapter, LineBuilder, ScanInfo, dig, int_or_none, join_text_parts, nonempty_str, numeric_items,
    str_or_none,
)

PARSER_VERSION = "claude_code-3"

# 保存しない（件数だけ）レコードの種別（会話内容の複製・付随情報 暫定 §7.2）
IGNORED_TYPES = frozenset({
    "attachment", "api-request", "mode", "permission-mode", "atis-latch",
    "api-request-blob", "queue-operation", "last-prompt",
    "file-history-snapshot", "bridge-session", "agent-name", "custom-title", "relocated",
    "ai-title", "tools-used", "api-request-shape", "file-history-delta", "cost-state",
})

# 中断の印（固定文言 実ログの `[Request interrupted by user]`・`… for tool use]` の接頭辞）
INTERRUPT_PREFIX = "[Request interrupted by user"

# ラッパー（注入）として扱う既知のタグ。未知のタグ始まりは人の発話として扱う（m-5）
WRAPPER_TAGS = frozenset({
    "local-command-stdout", "local-command-stderr", "local-command-caveat", "command-name", "command-message",
    "command-args", "bash-input", "bash-stdout", "bash-stderr", "system-reminder", "user-prompt-submit-hook",
    "task-notification", "ide_opened_file", "ide_selection", "ide_diagnostics", "environment_context",
})
_TAG_START = re.compile(r"\s*<([A-Za-z][A-Za-z0-9_\-:.]*)[\s>/]")


def _is_wrapper(text: str) -> bool:
    match = _TAG_START.match(text)
    return match is not None and match.group(1) in WRAPPER_TAGS
_EXIT_CODE = re.compile(r"Exit code (\d+)")


class ClaudeCodeAdapter(Adapter):
    agent_kind = "claude_code"

    @property
    def parser_version(self) -> str:
        return PARSER_VERSION

    # --- discover の走査（§7.1）----------------------------------------------------------

    def scan_record(self, record: Any) -> ScanInfo:
        """sessionId・cwd（レコードごと）・version。"""
        if not isinstance(record, dict):
            return ScanInfo()
        cwd = record.get("cwd")
        return ScanInfo(
            safe_id(record.get("sessionId")),
            cwd if isinstance(cwd, str) and cwd else None,
            safe_id(record.get("version")),
        )

    def fallback_session_id(self, path: str) -> str | None:
        """<sessionId>.jsonl の UUID サブエージェント（<sessionId>/subagents/agent-*.jsonl）は親ディレクトリ名。"""
        p = PurePath(path)
        candidate = p.parent.parent.name if p.parent.name == "subagents" else p.stem
        return candidate if re.fullmatch(UUID_PATTERN, candidate) else None

    # --- 入口 ----------------------------------------------------------------------

    def convert(self, line: Line) -> LineOutput:
        b = LineBuilder()
        rec = line.record
        if not isinstance(rec, dict):
            b.quarantine("unknown_format", {"type": "<non-object>"})
            return b.out
        rtype = rec.get("type")
        if not isinstance(rtype, str) or not rtype:
            b.quarantine("unknown_format", {"type": "<none>", "missing": ["type"]})
            return b.out
        b.format_version(rec.get("version"))
        ts = to_utc_iso(rec.get("timestamp"))
        common = self._common(rec)

        if rtype == "user":
            self._user(b, rec, ts, common, line)
        elif rtype == "assistant":
            self._assistant(b, rec, ts, common)
        elif rtype == "system":
            self._system(b, rec, ts, common)
        elif rtype in IGNORED_TYPES:
            b.count(rtype)
        else:
            b.quarantine("unknown_format", {"type": safe_name(rtype)})
        return b.out

    @staticmethod
    def _common(rec: dict) -> dict:
        cwd = rec.get("cwd")
        return {
            "cwd": strip_file_uri(cwd) if isinstance(cwd, str) and cwd else None,
            "sidechain": rec.get("isSidechain") is True,
            "uuid": nonempty_str(rec.get("uuid")),
            "turn_id": None,
        }

    # --- user ----------------------------------------------------------------------------

    def _user(self, b: LineBuilder, rec: dict, ts: str | None, common: dict, line: Line) -> None:
        content = dig(rec, "message", "content")
        if isinstance(content, str):
            parts: list[Any] = [{"type": "text", "text": content}]
        elif isinstance(content, list):
            parts = content
        else:
            b.quarantine("unknown_format", {"type": "user", "missing": ["text"]})
            return
        tool_parts = [p for p in parts if isinstance(p, dict) and p.get("type") == "tool_result"]
        texts = [p["text"] for p in parts
                 if isinstance(p, dict) and p.get("type") == "text" and isinstance(p.get("text"), str)]

        for part in tool_parts:
            self._tool_result(b, ts, common, line, part, rec.get("toolUseResult"))

        # 中断の印は人の発話の判定より先に評価する（§7.5）
        if any(t.lstrip().startswith(INTERRUPT_PREFIX) for t in texts):
            body = {**common, "reason": "interrupted", "duration_ms": None}
            b.event("turn_end", ts, body, type_name="user")
            return
        if tool_parts:
            return
        human_texts = [t for t in texts if not _is_wrapper(t)]   # text 部品ごとに判定
        text = "\n".join(human_texts)
        origin_kind = dig(rec, "origin", "kind")
        is_human = (
            rec.get("isSidechain") is not True
            and rec.get("isMeta") is not True
            and (origin_kind == "human"
                 or (origin_kind is None and rec.get("origin") is None
                     and rec.get("promptSource") == "sdk"))
            and (human_texts or not texts)
        )
        if is_human:
            # 画像だけの発話は text を空文字にして取り込む
            b.event("user_message", ts, {**common, "text": text, "final": False}, type_name="user")
        else:
            b.count("user")  # 注入・ラッパー・サブエージェントの初回プロンプトなど

    def _tool_result(self, b: LineBuilder, ts: str | None, common: dict, line: Line, part: dict,
                     tool_use_result: Any = None) -> None:
        call_id = nonempty_str(part.get("tool_use_id"))
        is_error = part.get("is_error")
        text = join_text_parts(part.get("content"))
        exit_codes: list[int] = []
        exit_code: int | None = None
        if is_error is True:
            outcome = "failed"
            match = _EXIT_CODE.match(text or "")
            if match:
                exit_code = int(match.group(1))
                exit_codes = [exit_code]
        elif is_error is False:
            outcome = "success"
        else:
            outcome = "unknown"  # 欄なし（内訳は要検証）
        body = {
            **common,
            "call_id": call_id,
            "outcome": outcome,
            "exit_codes": exit_codes,
            "exit_code": exit_code,
            "statuses": [],
            "durations_ms": [],
            "body": text,
            "truncated": False,
            "ref": line.ref,
        }
        # persistedOutputSize は元出力の byte 数。preview の byte_count とは別値。
        if isinstance(tool_use_result, dict):
            persisted_size = tool_use_result.get("persistedOutputSize")
            if type(persisted_size) is int and persisted_size >= 0:
                body["persisted_output_size"] = persisted_size
        b.event("tool_result", ts, body, type_name="user/tool_result", missing=[] if call_id else ["call_id"])

    # --- assistant -----------------------------------------------------------------------

    def _assistant(self, b: LineBuilder, rec: dict, ts: str | None, common: dict) -> None:
        message = rec.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, str):
            blocks: list[Any] = [{"type": "text", "text": content}]
        elif isinstance(content, list):
            blocks = content
        else:
            b.quarantine("unknown_format", {"type": "assistant", "missing": ["content"]})
            return
        final = isinstance(message, dict) and message.get("stop_reason") == "end_turn"
        for block in blocks:
            btype = block.get("type") if isinstance(block, dict) else None
            if btype == "text":
                text = block.get("text")
                body = {**common, "text": text, "final": final}
                b.event("assistant_message", ts, body, type_name="assistant/text",
                        missing=[] if isinstance(text, str) else ["text"])
            elif btype == "tool_use":
                name = nonempty_str(block.get("name"))
                call_id = nonempty_str(block.get("id"))
                body = {**common, "name": name, "call_id": call_id, "args_summary": _args_summary(block.get("input"))}
                missing = [key for key, value in (("name", name), ("call_id", call_id)) if value is None]
                b.event("tool_call", ts, body, type_name="assistant/tool_use", missing=missing)
            elif btype == "thinking":
                b.count("assistant/thinking")
            else:
                b.quarantine("unknown_format", {"type": "assistant", "block_type": safe_name(btype)})
        # 使用量は apiBlockIndex が 0 のレコードからだけ作る（同じ message.id の全レコードで usage は同一 DD-07）
        index = rec.get("apiBlockIndex")
        if type(index) is int and index == 0:
            tokens = numeric_items(message.get("usage") if isinstance(message, dict) else None)
            body = {**common, "tokens": tokens, "message_id": nonempty_str(dig(message, "id"))}
            b.event("usage", ts, body, type_name="assistant/usage", missing=[] if tokens else ["tokens"])

    # --- system ----------------------------------------------------------------------------

    def _system(self, b: LineBuilder, rec: dict, ts: str | None, common: dict) -> None:
        subtype = rec.get("subtype")
        if subtype == "turn_duration":
            body = {**common, "reason": "completed", "duration_ms": int_or_none(rec.get("durationMs"))}
            b.event("turn_end", ts, body, type_name="system/turn_duration")
        elif subtype == "compact_boundary":
            b.count("system/compact_boundary")  # 圧縮の境界として件数
        elif rec.get("level") == "error":
            text = str_or_none(rec.get("content"))
            b.event("error", ts, {**common, "text": text}, type_name="system/error",
                    missing=[] if text is not None else ["text"])
        else:
            name = "system/" + safe_name(subtype, "other") if isinstance(subtype, str) else "system"
            b.count(name)  # 保存しない（件数だけ）


def _args_summary(value: Any) -> str:
    """tool_use.input の要約（実行コマンドを持つ呼出はそのコマンド）。秘匿化と 200 文字への切り詰めは取込側。"""
    if not isinstance(value, dict):
        return ""
    for key in ("command", "cmd", "file_path", "path", "pattern", "query", "url", "skill", "description", "prompt"):
        item = value.get(key)
        if isinstance(item, str) and item:
            return item
    try:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError, RecursionError):
        return ""
