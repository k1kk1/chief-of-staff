"""Codex（~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl）のアダプタ（詳細設計 §7.2 の Codex の表）。

状態を持つのは終了コードの対応づけだけ（DD-06）：custom_tool_call を未完了として保持し 以降の CommandExecution を
最後に開いた呼出へ付け 同じ call_id の custom_tool_call_output で tool_result を作って閉じる。
バッチの終わりに出力が来ていない呼出へ付けた CommandExecution と 対応先の無い CommandExecution は
ingest_stats の orphan_exec として件数だけ記録する（§7.5）。
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import PurePath
from typing import Any

from ..normalize.events import Line, LineOutput, SESSION_META_ALLOW
from ..util import safe_id, safe_name, strip_file_uri, to_utc_iso
from .base import (
    UUID_PATTERN, Adapter, LineBuilder, ScanInfo, command_text, dig, int_or_none, join_text_parts, nonempty_str,
    numeric_items, str_or_none,
)

PARSER_VERSION = "codex-1"

ORPHAN_EXEC = "orphan_exec"
_ITEM_COMPLETED_COUNT_ONLY = frozenset({"Reasoning", "AgentMessage", "UserMessage", "Extension", "FileChange"})
_RESPONSE_ITEM_COUNT_ONLY = frozenset({"reasoning", "additional_tools", "configuration_update", "CollabAgentToolCall", "SubAgentActivity", "agent_message", "inter_agent_communication_metadata"})
_TOP_LEVEL_COUNT_ONLY = frozenset({"CollabAgentToolCall", "SubAgentActivity", "agent_message", "inter_agent_communication_metadata", "FileChange"})


@dataclass
class _Exec:
    exit_code: int
    status: str | None
    duration_ms: int | None
    cwd: str | None


@dataclass
class _OpenCall:
    call_id: str
    executions: list[_Exec] = field(default_factory=list)


class CodexAdapter(Adapter):
    agent_kind = "codex"

    def __init__(self) -> None:
        self._open_calls: list[_OpenCall] = []

    @property
    def parser_version(self) -> str:
        return PARSER_VERSION  # モジュールの値を呼出時に読む（版を上げる試験のため）

    def begin_batch(self) -> None:
        self._open_calls = []

    def end_batch(self) -> Counter:
        stats: Counter = Counter()
        for call in self._open_calls:
            if call.executions:
                stats[ORPHAN_EXEC] += len(call.executions)
        self._open_calls = []
        return stats

    # --- discover の走査（§7.1）----------------------------------------------------------

    def scan_record(self, record: Any) -> ScanInfo:
        """session_meta.payload.id・cwd（session_meta・turn_context・thread_settings_applied・world_state・item_completed）。"""
        if not isinstance(record, dict) or not isinstance(record.get("payload"), dict):
            return ScanInfo()
        rtype, payload = record.get("type"), record["payload"]
        native_id = cwd = version = None
        if rtype == "session_meta":
            native_id = safe_id(payload.get("id"))
            cwd = payload.get("cwd")
            version = safe_id(payload.get("cli_version"))
        elif rtype == "turn_context":
            cwd = payload.get("cwd")
        elif rtype == "world_state":
            cwd = dig(payload, "state", "environments", "environments", "local", "cwd")
        elif rtype == "event_msg":
            ptype = payload.get("type")
            if ptype == "thread_settings_applied":
                cwd = dig(payload, "thread_settings", "cwd")
            elif ptype == "item_completed":
                cwd = dig(payload, "item", "cwd")  # file:// URI（照合の前に外す）
        return ScanInfo(native_id, cwd if isinstance(cwd, str) and cwd else None, version)

    def fallback_session_id(self, path: str) -> str | None:
        """rollout-<日時>-<UUID>.jsonl の UUID。"""
        match = re.search("(" + UUID_PATTERN + r")\.jsonl$", PurePath(path).name)
        return match.group(1) if match else None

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
        payload = rec.get("payload")
        ts = to_utc_iso(rec.get("timestamp"))

        if rtype in ("session_meta", "turn_context", "world_state", "token_usage_record"):
            if not isinstance(payload, dict):
                b.quarantine("unknown_format", {"type": rtype, "missing": ["payload"]})
                return b.out
            if rtype == "token_usage_record":
                self._usage(b, ts, payload)
            else:
                self._session_meta(b, ts, rtype, payload)
        elif rtype in ("event_msg", "response_item"):
            if not isinstance(payload, dict):
                b.quarantine("unknown_format", {"type": rtype, "missing": ["payload"]})
                return b.out
            ptype = payload.get("type")
            name = f"{rtype}/{ptype}" if isinstance(ptype, str) and ptype else rtype
            if rtype == "event_msg":
                self._event_msg(b, line, ts, name, ptype, payload)
            else:
                self._response_item(b, line, ts, name, ptype, payload)
        elif rtype in _TOP_LEVEL_COUNT_ONLY:
            b.count(rtype)
        else:
            b.quarantine("unknown_format", {"type": safe_name(rtype)})
        return b.out

    # --- 共通キー --------------------------------------------------------------------

    @staticmethod
    def _common(payload: dict, cwd: str | None = None) -> dict:
        return {"cwd": cwd, "sidechain": False, "uuid": None, "turn_id": str_or_none(payload.get("turn_id"))}

    # --- session_meta・turn_context・world_state・thread_settings_applied --------------

    def _session_meta(self, b: LineBuilder, ts: str | None, rtype: str, payload: dict) -> None:
        if rtype == "session_meta":
            values = {
                "cwd": payload.get("cwd"),
                "cli_version": payload.get("cli_version"),
                "originator": payload.get("originator"),
                "source": payload.get("source"),
                "model_provider": payload.get("model_provider"),
                "git_branch": dig(payload, "git", "branch"),
            }
            b.format_version(payload.get("cli_version"))
        elif rtype == "turn_context":
            values = {
                "cwd": payload.get("cwd"),
                "model": payload.get("model"),
                "effort": payload.get("effort"),
                "approval_policy": payload.get("approval_policy"),
                "sandbox_policy_type": dig(payload, "sandbox_policy", "type"),
            }
        elif rtype == "world_state":
            values = {"cwd": dig(payload, "state", "environments", "environments", "local", "cwd")}
        else:  # thread_settings_applied
            values = {"cwd": dig(payload, "thread_settings", "cwd")}
        self._emit_meta(b, ts, rtype, payload, values)

    def _emit_meta(self, b: LineBuilder, ts: str | None, source: str, payload: dict, values: dict) -> None:
        allowed = SESSION_META_ALLOW[source]  # 許可リストの項目だけを取り出す
        picked = {key: str_or_none(values.get(key)) for key in allowed}
        cwd = picked.get("cwd")
        picked["cwd"] = strip_file_uri(cwd) if cwd else None
        body = {**self._common(payload, picked["cwd"]), **{k: v for k, v in picked.items() if k != "cwd"}}
        b.event("session_meta", ts, body, type_name=source)

    # --- usage ------------------------------------------------------------------------

    def _usage(self, b: LineBuilder, ts: str | None, payload: dict) -> None:
        tokens = numeric_items(payload.get("usage"))
        body = {**self._common(payload), "tokens": tokens, "message_id": nonempty_str(payload.get("response_id"))}
        b.event("usage", ts, body, type_name="token_usage_record", missing=[] if tokens else ["tokens"])

    # --- event_msg ---------------------------------------------------------------------

    def _event_msg(self, b: LineBuilder, line: Line, ts: str | None, name: str, ptype: Any, payload: dict) -> None:
        if ptype == "task_started":
            body = {**self._common(payload), "reason": None, "duration_ms": None}
            b.event("turn_start", ts, body, type_name=name)
        elif ptype == "task_complete":
            body = {**self._common(payload), "reason": "completed", "duration_ms": int_or_none(payload.get("duration_ms"))}
            b.event("turn_end", ts, body, type_name=name)
        elif ptype == "turn_aborted":
            # payload.reason は interrupted（task_complete は無い）中断は reason=interrupted の turn_end にする
            body = {**self._common(payload), "reason": "interrupted", "duration_ms": int_or_none(payload.get("duration_ms"))}
            b.event("turn_end", ts, body, type_name=name)
        elif ptype == "thread_settings_applied":
            self._session_meta(b, ts, "thread_settings_applied", payload)
        elif ptype == "token_count":
            b.count(name)  # token_usage_record と同じ使用量（DD-07）件数だけ
        elif ptype == "item_completed":
            self._item_completed(b, ts, name, payload)
        elif ptype in _RESPONSE_ITEM_COUNT_ONLY:
            b.count(name)
        else:
            b.quarantine("unknown_format", {"type": safe_name(name)})

    def _item_completed(self, b: LineBuilder, ts: str | None, name: str, payload: dict) -> None:
        item = payload.get("item")
        if not isinstance(item, dict):
            b.quarantine("unknown_format", {"type": name, "missing": ["item"]})
            return
        item_type = item.get("type")
        if item_type == "CommandExecution":
            exit_code = int_or_none(item.get("exit_code"))
            if exit_code is None:
                b.quarantine("unknown_format", {"type": name, "item_type": "CommandExecution", "missing": ["exit_code"]})
                return
            cwd = item.get("cwd")
            execution = _Exec(
                exit_code=exit_code,
                status=nonempty_str(item.get("status")),
                duration_ms=_duration_ms(item.get("duration")),
                cwd=strip_file_uri(cwd) if isinstance(cwd, str) and cwd else None,
            )
            if self._open_calls:  # 最後に開いた呼出へ付ける（並行呼出は未観測 §7.5）
                self._open_calls[-1].executions.append(execution)
            else:
                b.count(ORPHAN_EXEC)
        elif item_type in _ITEM_COMPLETED_COUNT_ONLY:
            b.count(name)  # 他の種別と重複するため件数だけ
        else:
            b.quarantine("unknown_format", {"type": name, "item_type": safe_name(item_type)})

    # --- response_item -------------------------------------------------------------------

    def _response_item(self, b: LineBuilder, line: Line, ts: str | None, name: str, ptype: Any, payload: dict) -> None:
        if ptype == "message":
            self._message(b, ts, name, payload)
        elif ptype in ("function_call", "custom_tool_call"):
            self._tool_call(b, ts, name, ptype, payload)
        elif ptype in ("function_call_output", "custom_tool_call_output"):
            self._tool_output(b, line, ts, name, ptype, payload)
        elif ptype in _RESPONSE_ITEM_COUNT_ONLY:
            b.count(name)
        else:
            b.quarantine("unknown_format", {"type": safe_name(name)})

    def _message(self, b: LineBuilder, ts: str | None, name: str, payload: dict) -> None:
        role = payload.get("role")
        if role == "developer":
            b.count(name)  # 注入（権限・スキル一覧・ツール一覧など）
        elif role == "user":
            provenance = _provenance_types(payload)
            if not provenance:
                b.quarantine("unknown_format", {"type": name, "missing": ["provenance"]})
            elif all(p == "user" for p in provenance):
                text = join_text_parts(payload.get("content"))
                body = {**self._common(payload), "text": text, "final": False}
                b.event("user_message", ts, body, type_name=name, missing=[] if text is not None else ["text"])
            elif "user" in provenance:  # 人の発話と注入が 1 つの発話に混在（扱いは要検証）
                b.quarantine("unknown_format", {"type": name, "variant": "mixed_provenance"})
            else:
                b.count(name)  # 注入（agents_md・harness など）
        elif role == "assistant":
            text = join_text_parts(payload.get("content"))
            body = {**self._common(payload), "text": text, "final": payload.get("phase") == "final_answer"}
            b.event("assistant_message", ts, body, type_name=name, missing=[] if text is not None else ["text"])
        else:
            b.quarantine("unknown_format", {"type": name, "variant": "role:" + safe_name(role)})

    def _tool_call(self, b: LineBuilder, ts: str | None, name: str, ptype: str, payload: dict) -> None:
        tool = nonempty_str(payload.get("name"))
        call_id = nonempty_str(payload.get("call_id"))
        raw_args = payload.get("arguments") if ptype == "function_call" else payload.get("input")
        body = {
            **self._common(payload),
            "name": tool,
            "call_id": call_id,
            "args_summary": _args_summary(raw_args),
        }
        missing = [key for key, value in (("name", tool), ("call_id", call_id)) if value is None]
        b.event("tool_call", ts, body, type_name=name, missing=missing)
        if ptype == "custom_tool_call" and call_id is not None:
            self._open_calls.append(_OpenCall(call_id))

    def _tool_output(self, b: LineBuilder, line: Line, ts: str | None, name: str, ptype: str, payload: dict) -> None:
        call_id = nonempty_str(payload.get("call_id"))
        executions: list[_Exec] = []
        if ptype == "custom_tool_call_output" and call_id is not None:
            for index in range(len(self._open_calls) - 1, -1, -1):
                if self._open_calls[index].call_id == call_id:
                    executions = self._open_calls.pop(index).executions
                    break
        exit_codes = [e.exit_code for e in executions]
        nonzero = [code for code in exit_codes if code != 0]
        if not exit_codes:
            exit_code, outcome = None, "unknown"  # 境界をまたぐ・対応する CommandExecution が無い・function_call_output
        else:
            exit_code = nonzero[0] if nonzero else 0
            outcome = "failed" if nonzero else "success"
        cwd = next((e.cwd for e in executions if e.cwd), None)
        body = {
            **self._common(payload, cwd),
            "call_id": call_id,
            "outcome": outcome,
            "exit_codes": exit_codes,
            "exit_code": exit_code,
            "statuses": [e.status for e in executions],
            "durations_ms": [e.duration_ms for e in executions],
            "body": _output_text(payload.get("output")),
            "truncated": False,
            "ref": line.ref,
        }
        b.event("tool_result", ts, body, type_name=name, missing=[] if call_id is not None else ["call_id"])


# --- ヘルパー ------------------------------------------------------------------------------

def _provenance_types(payload: dict) -> list[str]:
    """payload.internal_chat_message_metadata_passthrough.content_item_metadata[].provenance.type の一覧。"""
    items = dig(payload, "internal_chat_message_metadata_passthrough", "content_item_metadata")
    if not isinstance(items, list):
        return []
    types: list[str] = []
    for item in items:
        value = dig(item, "provenance", "type")
        if isinstance(value, str):
            types.append(value)
    return types


def _duration_ms(duration: Any) -> int | None:
    secs, nanos = dig(duration, "secs"), dig(duration, "nanos")
    if int_or_none(secs) is None:
        return None
    return secs * 1000 + (nanos // 1_000_000 if int_or_none(nanos) is not None else 0)


def _output_text(output: Any) -> str | None:
    """tool_result の本文：payload.output[] の text 部品（function_call_output は文字列）。"""
    if output is None:
        return None
    text = join_text_parts(output)
    if text is not None:
        return text
    if isinstance(output, dict):
        for key in ("content", "output", "text"):
            inner = join_text_parts(output.get(key))
            if inner is not None:
                return inner
    return None


def _args_summary(args: Any) -> str:
    """引数の要約（実行コマンドを持つ呼出はそのコマンド）。秘匿化と 200 文字への切り詰めは取込側で行う。"""
    if isinstance(args, str):
        if args.lstrip().startswith("{"):
            try:
                obj = json.loads(args)
            except (ValueError, RecursionError):
                obj = None
            if isinstance(obj, dict):
                for key in ("cmd", "command"):
                    cmd = command_text(obj.get(key))
                    if cmd:
                        return cmd
        return args
    if args is None:
        return ""
    try:
        return json.dumps(args, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        return ""
