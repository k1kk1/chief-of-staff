#!/usr/bin/env python3
"""合成 fixture の生成器（詳細設計 §13.1 のうち P1 に要るもの）。

実ログを一切使わない：実ログの構造（キー名・型・入れ子・値の形式 p0-findings §4）だけを写し
本文・ID・パス・時刻はすべて架空の値を決定的に作る。出力は tests/memory/fixtures/ に置く（`python3 build_synthetic.py`）。
tests/memory/test_fixture_tools.py が 置いてある fixture とこの生成器の出力が一致することを確認する。

作る fixture
  codex_basic / codex_small / codex_small_append / codex_fix_after_error / codex_multi_command / codex_interrupted
  claude_basic / claude_basic_append / claude_correction_once / claude_cwd_change / claude_interrupted / claude_subagent
  partial_line / rotated/gen1・gen2 / unknown_format / claude_unknown_format / secrets
（long_build_success・mixed_errors・chitchat は P2 の評価コーパス用）
"""

from __future__ import annotations

import hashlib
import json
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
FIXTURES = REPO / "tests" / "memory" / "fixtures"

HOME = "/home/user"
PROJECT_A = HOME + "/dir1"      # 許可 project の cwd
PROJECT_B = HOME + "/dir2"      # 別の project の cwd

_NS = uuid.UUID("5d0f6f0e-9b1e-4c53-8a0e-0c0ffee0f1f1")
_BASE = datetime(2026, 1, 1, tzinfo=timezone.utc)

# 取り込まれてはならない項目に埋める印（許可リストの試験：safe_payload にこれらが現れないこと）
MARKERS = (
    "FIXTURE-INSTRUCTIONS-MARKER", "FIXTURE-AGENTS-MD-MARKER", "fixture-account-0001", "fixture-user-0001",
    "0123456789abcdef0123456789abcdef01234567", "https://example.invalid/fixture.git",
)


def fake_uuid(label: str) -> str:
    return str(uuid.uuid5(_NS, label))


def fake_id(prefix: str, label: str, n: int = 24) -> str:
    return prefix + hashlib.sha256(label.encode()).hexdigest()[:n]


def stamp(seconds: float) -> str:
    return (_BASE + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def dumps(obj: object) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def to_bytes(rows: list[dict | str]) -> bytes:
    return ("\n".join(r if isinstance(r, str) else dumps(r) for r in rows) + "\n").encode("utf-8")


# --- Codex --------------------------------------------------------------------------------------------

class CodexLog:
    """rollout-*.jsonl の構造を写す（最上位 timestamp・ordinal・type・payload response_item は metadata つき）。"""

    def __init__(self, label: str, cwd: str = PROJECT_A):
        self.label, self.cwd = label, cwd
        self.session = fake_uuid("codex:" + label)
        self.turn = fake_uuid(f"codex:{label}:turn")
        self.rows: list[dict | str] = []
        self.t = 0.0
        self.calls = 0

    def _add(self, rtype: str, payload: dict, *, item: bool = False) -> dict:
        rec: dict = {"timestamp": stamp(self.t), "ordinal": len(self.rows), "type": rtype, "payload": payload}
        if item:
            rec["metadata"] = {"client_authored": False, "history_sequence": len(self.rows)}
        self.rows.append(rec)
        self.t += 1.0
        return rec

    def session_meta(self) -> None:
        self._add("session_meta", {
            "id": self.session, "session_id": self.session, "timestamp": stamp(self.t), "cwd": self.cwd,
            "originator": "codex-tui", "cli_version": "0.169.0", "source": "vscode", "model_provider": "openai",
            "history_mode": "paginated", "thread_source": "user",
            "creator_account_id": MARKERS[2], "creator_user_id": MARKERS[3],
            "git": {"branch": "sample-branch", "commit_hash": MARKERS[4], "repository_url": MARKERS[5]},
            "base_instructions": {"text": MARKERS[0] + " [sample long text]",
                                  "provenance": {"type": "model", "model": "gpt-6.2-sol"}},
        })

    def turn_context(self) -> None:
        self._add("turn_context", {
            "turn_id": self.turn, "root_turn_id": self.turn, "cwd": self.cwd, "model": "gpt-6-luna", "effort": "max",
            "approval_policy": "never", "sandbox_policy": {"type": "danger-full-access"},
            "collaboration_mode": {"mode": "default", "settings": {
                "model": "gpt-6-luna", "reasoning_effort": "max", "developer_instructions": MARKERS[0] + " [dev]"}},
            "summary": "auto",
        })

    def world_state(self) -> None:
        self._add("world_state", {"full": True, "state": {
            "agents_md": {"directory": self.cwd, "text": MARKERS[1] + " [sample long text]"},
            "environments": {"current_date": "2026-01-01", "timezone": "UTC", "environments": {
                "local": {"cwd": self.cwd, "shell": "zsh", "status": "available"}}},
            "host_skills": {"includeInstructions": True, "body": MARKERS[0] + " [skills]"},
        }})

    def thread_settings(self) -> None:
        self._add("event_msg", {"type": "thread_settings_applied", "thread_id": self.session, "thread_settings": {
            "cwd": self.cwd, "model": "gpt-6-luna", "approval_policy": "never", "reasoning_effort": "max"}})

    def task_started(self) -> None:
        self._add("event_msg", {"type": "task_started", "turn_id": self.turn, "root_turn_id": self.turn,
                                "started_at": 1767225600, "model_context_window": 100000,
                                "collaboration_mode_kind": "default"})

    def task_complete(self, duration_ms: int = 4200) -> None:
        self._add("event_msg", {"type": "task_complete", "turn_id": self.turn, "root_turn_id": self.turn,
                                "started_at": 1767225600, "completed_at": 1767225605, "duration_ms": duration_ms,
                                "time_to_first_token_ms": 300, "last_agent_message": "[sample short text]"})

    def turn_aborted(self) -> None:
        self._add("event_msg", {"type": "turn_aborted", "turn_id": self.turn, "reason": "interrupted"})

    def _message(self, role: str, text: str, provenance: str | None, phase: str | None = None) -> None:
        kind = "output_text" if role == "assistant" else "input_text"
        part: dict = {"type": kind, "text": text}
        if role == "assistant":
            part.update({"annotations": [], "logprobs": []})
        payload: dict = {"type": "message", "role": role, "id": fake_id("msg_", f"{self.label}:{len(self.rows)}"),
                         "content": [part], "status": "completed"}
        if phase:
            payload["phase"] = phase
        if provenance:
            payload["internal_chat_message_metadata_passthrough"] = {
                "turn_id": self.turn, "create_time": 1767225600, "content_item_kinds": ["text"],
                "content_item_metadata": [{"provenance": {"type": provenance}}]}
        self._add("response_item", payload, item=True)

    def user_message(self, text: str) -> None:
        self._message("user", text, "user")

    def injected_user_message(self, kind: str = "agents_md") -> None:
        self._message("user", MARKERS[1] + " [injected]", kind)

    def developer_message(self) -> None:
        self._message("developer", MARKERS[0] + " [developer]", "harness")

    def assistant_message(self, text: str, final: bool = False) -> None:
        self._message("assistant", text, None, "final_answer" if final else "commentary")

    def reasoning(self) -> None:
        self._add("response_item", {"type": "reasoning", "summary": [], "encrypted_content": ""}, item=True)

    def tool_call(self, command: str) -> str:
        self.calls += 1
        call_id = fake_id("call_", f"{self.label}:call{self.calls}")
        self._add("response_item", {"type": "custom_tool_call", "name": "exec", "call_id": call_id,
                                    "id": fake_id("ctc_", f"{self.label}:ctc{self.calls}"),
                                    "input": command, "status": "completed"}, item=True)
        return call_id

    def function_call(self, name: str, arguments: dict) -> str:
        self.calls += 1
        call_id = fake_id("call_", f"{self.label}:fcall{self.calls}")
        self._add("response_item", {"type": "function_call", "name": name, "namespace": "functions",
                                    "call_id": call_id, "id": fake_id("fc_", f"{self.label}:fc{self.calls}"),
                                    "arguments": json.dumps(arguments), "status": "completed"}, item=True)
        return call_id

    def command_execution(self, exit_code: int, command: str = "sample-command", cwd: str | None = None) -> None:
        self._add("event_msg", {"type": "item_completed", "turn_id": self.turn, "thread_id": self.session,
                                "started_at_ms": 1767225600000, "completed_at_ms": 1767225600100, "item": {
            "type": "CommandExecution", "id": fake_id("item_", f"{self.label}:item{len(self.rows)}"),
            "command": ["bash", "-lc", command], "cwd": "file://" + (cwd or self.cwd), "exit_code": exit_code,
            "status": "completed" if exit_code == 0 else "failed", "duration": {"secs": 0, "nanos": 12000000},
            "aggregated_output": "sample output line 1", "parsed_cmd": [{"type": "unknown", "cmd": command}],
            "process_id": "1234", "source": "unified_exec_startup"}})

    def tool_output(self, call_id: str, text: str, custom: bool = True) -> None:
        if custom:
            payload = {"type": "custom_tool_call_output", "call_id": call_id,
                       "id": fake_id("cto_", f"{self.label}:out{len(self.rows)}"),
                       "output": [{"type": "input_text", "text": text}]}
        else:
            payload = {"type": "function_call_output", "call_id": call_id,
                       "id": fake_id("fco_", f"{self.label}:out{len(self.rows)}"), "output": text}
        self._add("response_item", payload, item=True)

    def token_count(self) -> None:
        self._add("event_msg", {"type": "token_count", "info": {"total_token_usage": {"total_tokens": 10}}})

    def token_usage(self, n: int = 1) -> None:
        usage = {"input_tokens": 100 * n, "cached_input_tokens": 50, "output_tokens": 20 * n,
                 "reasoning_output_tokens": 5, "total_tokens": 120 * n, "cache_write_input_tokens": 0}
        self._add("token_usage_record", {
            "session_id": self.session, "thread_id": self.session, "turn_id": self.turn, "root_turn_id": self.turn,
            "response_id": fake_id("resp_", f"{self.label}:resp{n}"),
            "usage": usage, "turn_token_usage": usage, "thread_token_usage": usage})

    def item_completed_other(self, item_type: str) -> None:
        self._add("event_msg", {"type": "item_completed", "turn_id": self.turn, "thread_id": self.session,
                                "item": {"type": item_type, "id": fake_id("item_", f"{self.label}:o{len(self.rows)}")}})

    def raw(self, text: str) -> None:
        self.rows.append(text)

    def bytes(self) -> bytes:
        return to_bytes(self.rows)


def codex_prelude(log: CodexLog) -> None:
    log.session_meta()
    log.turn_context()
    log.world_state()
    log.thread_settings()


def build_codex_basic() -> bytes:
    """依頼 → ツール → 成功（注入・思考・重複する種別を含む 4 KiB を超える）。"""
    log = CodexLog("basic")
    codex_prelude(log)
    log.task_started()
    log.developer_message()
    log.injected_user_message("agents_md")
    log.user_message("テストを実行して結果を教えて。")
    log.reasoning()
    log.assistant_message("テストを実行します。", final=False)
    call = log.tool_call("python3 -m unittest")
    log.command_execution(0, "python3 -m unittest")
    log.tool_output(call, "Ran 3 tests in 0.01s\nOK")
    log.item_completed_other("AgentMessage")
    log.token_count()
    log.token_usage(1)
    log.assistant_message("すべて成功しました。", final=True)
    log.task_complete()
    return log.bytes()


def _codex_small_rows() -> tuple[list, list]:
    """(codex_small の行, 追記する行)。1 本の会話を作って途中で分割する（ordinal が続く）。"""
    log = CodexLog("small")
    log.session_meta()
    log.task_started()
    log.user_message("短い依頼です。")
    log.assistant_message("了解しました。", final=True)
    log.token_usage(1)
    log.task_complete()
    split = len(log.rows)
    log.t += 100.0
    log.task_started()
    log.user_message("続きの依頼です。")
    log.assistant_message("続きも対応しました。", final=True)
    log.token_usage(2)
    log.task_complete()
    return log.rows[:split], log.rows[split:]


def build_codex_small() -> bytes:
    """4 KiB 未満（AT-03・04：世代判定の head_len = min(4096, committed_offset)）。"""
    return to_bytes(_codex_small_rows()[0])


def build_codex_small_append() -> bytes:
    """codex_small の末尾へ追記する行（同じ session の続き）。"""
    return to_bytes(_codex_small_rows()[1])


def build_codex_fix_after_error() -> bytes:
    """失敗 → 訂正 → 成功。"""
    log = CodexLog("fix")
    log.session_meta()
    log.task_started()
    log.user_message("ビルドして。")
    first = log.tool_call("make build")
    log.command_execution(1, "make build")
    log.tool_output(first, "make: *** [build] Error 1")
    log.assistant_message("失敗しました。", final=False)
    log.user_message("違う ターゲットは release です。")
    second = log.tool_call("make release")
    log.command_execution(0, "make release")
    log.tool_output(second, "done")
    log.assistant_message("release をビルドできました。", final=True)
    log.task_complete()
    return log.bytes()


def build_codex_multi_command() -> bytes:
    """DD-06：1 呼出に CommandExecution が 3 件（0・1・0）出力のない呼出と 呼出のない CommandExecution を各 1 件。"""
    log = CodexLog("multi")
    log.session_meta()
    log.task_started()
    log.user_message("3 つのコマンドを順に実行して。")
    call = log.tool_call("run three commands")
    log.command_execution(0, "step-one")
    log.command_execution(1, "step-two")
    log.command_execution(0, "step-three")
    log.tool_output(call, "step results")
    log.command_execution(0, "stray-command")        # 呼出のない CommandExecution（orphan_exec として件数だけ）
    log.tool_call("call without output")              # 出力のない呼出（tool_result を作らない）
    fn_call = log.function_call("shell", {"command": ["bash", "-lc", "echo hi"]})
    log.tool_output(fn_call, "hi", custom=False)      # function_call_output は exit_codes が無く outcome unknown
    log.task_complete()
    return log.bytes()


def build_codex_interrupted() -> bytes:
    """turn_aborted（interrupted）で task_complete なし。"""
    log = CodexLog("interrupted")
    log.session_meta()
    log.task_started()
    log.user_message("長い作業を始めて。")
    log.assistant_message("始めます。", final=False)
    log.turn_aborted()
    return log.bytes()


def build_long_build_success() -> bytes:
    """反復する無害な成功出力。圧縮対象だが成功状態は保持する。"""
    log = CodexLog("long-build-success")
    log.session_meta()
    log.task_started()
    log.user_message("テストを実行して。")
    call = log.tool_call("python3 -m unittest")
    log.command_execution(0, "python3 -m unittest")
    log.tool_output(call, "".join(f"Ran test group {i} successfully\n" for i in range(1, 41)) + "OK")
    log.assistant_message("すべて成功しました。", final=True)
    log.task_complete()
    return log.bytes()


def build_mixed_errors() -> bytes:
    """同じ形式だが例外コードが異なるエラーを含む。"""
    log = CodexLog("mixed-errors")
    log.session_meta()
    log.task_started()
    log.user_message("テストを実行して問題を直して。")
    first = log.tool_call("pytest")
    log.command_execution(1, "pytest")
    log.tool_output(first, "ERROR E100: missing configuration\n")
    second = log.tool_call("pytest")
    log.command_execution(1, "pytest")
    log.tool_output(second, "ERROR E200: invalid configuration\n")
    log.assistant_message("原因の異なる2件のエラーを確認しました。", final=True)
    log.task_complete()
    return log.bytes()


def build_mixed_errors_shared_template_prefix() -> bytes:
    """同じ先頭語を持ち、保護がなければ類似テンプレートになり得る別種エラー。"""
    log = CodexLog("mixed-errors-shared-template-prefix")
    log.session_meta()
    log.task_started()
    log.user_message("異なる設定エラーを調べて。")
    first = log.tool_call("pytest")
    log.command_execution(1, "pytest")
    log.tool_output(first, "ERROR config E100: missing config\n")
    second = log.tool_call("pytest")
    log.command_execution(1, "pytest")
    log.tool_output(second, "ERROR config E200: invalid config\n")
    log.assistant_message("コードと原因の異なる設定エラーです。", final=True)
    log.task_complete()
    return log.bytes()


def build_chitchat() -> bytes:
    """ツール呼出も訂正シグナルもない雑談。"""
    log = CodexLog("chitchat")
    log.session_meta()
    log.task_started()
    log.user_message("今日はいい天気ですね。")
    log.assistant_message("そうですね。", final=True)
    log.task_complete()
    return log.bytes()


def build_codex_unknown_format() -> bytes:
    """未知の種別・壊れた JSON・必須項目の欠落が各 1 件（既知の行は events になる）。"""
    log = CodexLog("unknown")
    log.session_meta()
    log.raw(dumps({"timestamp": stamp(1), "ordinal": 1, "type": "future_record_kind", "payload": {"type": "x"}}))
    log.raw('{"timestamp":"' + stamp(2) + '","ordinal":2,"type":"event_msg","payload":{"type":"task_started"')
    log.raw(dumps({"timestamp": stamp(3), "ordinal": 3, "type": "response_item", "payload": {
        "type": "function_call", "name": "shell", "arguments": "{}"}}))        # call_id が無い
    log.task_started()
    log.task_complete()
    return log.bytes()


# --- Claude Code --------------------------------------------------------------------------------------------

class ClaudeLog:
    """<sessionId>.jsonl の構造を写す（レコードごとに sessionId・cwd・timestamp・uuid・parentUuid）。"""

    def __init__(self, label: str, cwd: str = PROJECT_A, sidechain: bool = False, session: str | None = None):
        self.label, self.cwd, self.sidechain = label, cwd, sidechain
        self.session = session or fake_uuid("claude:" + label)
        self.rows: list[dict | str] = []
        self.t = 0.0
        self.parent: str | None = None
        self.calls = 0
        self.msgs = 0

    def _base(self, rtype: str) -> dict:
        uid = fake_uuid(f"claude:{self.label}:{len(self.rows)}")
        rec = {"type": rtype, "uuid": uid, "parentUuid": self.parent, "sessionId": self.session, "cwd": self.cwd,
               "gitBranch": "sample-branch", "timestamp": stamp(self.t), "isSidechain": self.sidechain,
               "userType": "external", "entrypoint": "cli", "version": "2.1.311"}
        self.parent = uid
        self.t += 1.0
        return rec

    def at(self, cwd: str) -> "ClaudeLog":
        self.cwd = cwd
        return self

    def human(self, text: str, **extra: object) -> None:
        rec = self._base("user")
        rec.update({"origin": {"kind": "human"}, "promptId": fake_uuid(f"p:{self.label}:{len(self.rows)}"),
                    "message": {"role": "user", "content": text}})
        rec.update(extra)
        self.rows.append(rec)

    def meta_user(self, text: str) -> None:
        rec = self._base("user")
        rec.update({"isMeta": True, "message": {"role": "user", "content": text}})
        self.rows.append(rec)

    def wrapped_user(self, text: str) -> None:
        rec = self._base("user")
        rec.update({"origin": {"kind": "human"}, "message": {"role": "user", "content": text}})
        self.rows.append(rec)

    def peer_user(self, text: str) -> None:
        rec = self._base("user")
        rec.update({"origin": {"kind": "peer"}, "message": {"role": "user", "content": text}})
        self.rows.append(rec)

    def image_only_user(self) -> None:
        rec = self._base("user")
        rec.update({"origin": {"kind": "human"}, "message": {"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": ""}}]}})
        self.rows.append(rec)

    def interrupt_marker(self, for_tool: bool = False) -> None:
        text = "[Request interrupted by user for tool use]" if for_tool else "[Request interrupted by user]"
        rec = self._base("user")
        rec.update({"message": {"role": "user", "content": [{"type": "text", "text": text}]}})
        self.rows.append(rec)

    def assistant_blocks(self, blocks: list[dict], stop_reason: str | None) -> str:
        """1 回の API 応答：ブロックごとに 1 レコード（同じ message.id apiBlockIndex は 0 から usage は全レコードで同一）。"""
        self.msgs += 1
        msg_id = fake_id("msg_", f"{self.label}:msg{self.msgs}")
        request_id = fake_id("req_", f"{self.label}:req{self.msgs}")
        usage = {"input_tokens": 10 * self.msgs, "output_tokens": 5, "cache_creation_input_tokens": 0,
                 "cache_read_input_tokens": 20, "service_tier": "standard"}
        for index, block in enumerate(blocks):
            rec = self._base("assistant")
            rec.update({"requestId": request_id, "apiBlockIndex": index, "message": {
                "id": msg_id, "type": "message", "role": "assistant", "model": "claude-sonnet-5-5",
                "content": [block], "stop_reason": stop_reason if index == len(blocks) - 1 else None,
                "stop_sequence": None, "usage": dict(usage)}})
            self.rows.append(rec)
        return msg_id

    def _assistant(self, block: dict, stop_reason: str | None) -> str:
        return self.assistant_blocks([block], stop_reason)

    def assistant_text(self, text: str, final: bool = False) -> None:
        self._assistant({"type": "text", "text": text}, "end_turn" if final else None)

    def assistant_thinking(self) -> None:
        self._assistant({"type": "thinking", "thinking": "", "signature": ""}, None)

    def thinking_then_tool_use(self, command: str, name: str = "Bash") -> str:
        """思考とツール呼出が同じ API 応答（同じ message.id の 2 レコード）。"""
        self.calls += 1
        call_id = fake_id("toolu_", f"{self.label}:tool{self.calls}")
        self.assistant_blocks([
            {"type": "thinking", "thinking": "", "signature": ""},
            {"type": "tool_use", "id": call_id, "name": name,
             "input": {"command": command, "description": "[sample short text]"}}], "tool_use")
        return call_id

    def assistant_block(self, block: dict, stop_reason: str | None = None) -> None:
        self._assistant(block, stop_reason)

    def tool_use(self, command: str, name: str = "Bash") -> str:
        self.calls += 1
        call_id = fake_id("toolu_", f"{self.label}:tool{self.calls}")
        self._assistant({"type": "tool_use", "id": call_id, "name": name,
                         "input": {"command": command, "description": "[sample short text]"}}, "tool_use")
        return call_id

    def tool_result(self, call_id: str, text: str, is_error: bool | None = False) -> None:
        part: dict = {"type": "tool_result", "tool_use_id": call_id, "content": text}
        if is_error is not None:
            part["is_error"] = is_error
        rec = self._base("user")
        rec.update({"message": {"role": "user", "content": [part]},
                    "toolUseResult": {"stdout": "", "stderr": "", "interrupted": False},
                    "sourceToolAssistantUUID": self.rows[-1]["uuid"] if self.rows else None})
        self.rows.append(rec)

    def turn_duration(self, ms: int = 1500) -> None:
        rec = self._base("system")
        rec.update({"subtype": "turn_duration", "durationMs": ms, "messageCount": 4})
        self.rows.append(rec)

    def system(self, subtype: str, **extra: object) -> None:
        rec = self._base("system")
        rec.update({"subtype": subtype, "level": "info", "content": "[sample short text]"})
        rec.update(extra)
        self.rows.append(rec)

    def extra(self, rtype: str, **fields: object) -> None:
        """付随レコード（permission-mode・queue-operation・last-prompt など sessionId だけ持つもの）。"""
        rec = {"type": rtype, "sessionId": self.session}
        rec.update(fields)
        self.rows.append(rec)

    def raw(self, text: str) -> None:
        self.rows.append(text)

    def bytes(self) -> bytes:
        return to_bytes(self.rows)


def _claude_basic_rows() -> tuple[list, list]:
    """(claude_basic の行, 追記する行)。1 本の会話を作って途中で分割する。"""
    log = ClaudeLog("basic")
    log.extra("permission-mode", permissionMode="default")
    log.human("テストを実行して結果を教えて。")
    log.extra("last-prompt", lastPrompt="[sample short text]")
    call = log.thinking_then_tool_use("python3 -m unittest")
    log.tool_result(call, "Ran 3 tests in 0.01s\nOK", is_error=False)
    log.assistant_text("すべて成功しました。", final=True)
    log.turn_duration()
    split = len(log.rows)
    log.t += 100.0
    log.human("続きの依頼です。")
    log.assistant_text("続きも対応しました。", final=True)
    log.turn_duration(900)
    return log.rows[:split], log.rows[split:]


def build_claude_basic() -> bytes:
    """依頼 → ツール → 成功（4 KiB 未満）。"""
    return to_bytes(_claude_basic_rows()[0])


def build_claude_basic_append() -> bytes:
    """claude_basic の末尾へ追記する行。"""
    return to_bytes(_claude_basic_rows()[1])


def build_claude_correction_once() -> bytes:
    """is_error が真の tool_result（本文先頭 Exit code 1）→ 人の訂正 → 成功。"""
    log = ClaudeLog("correction")
    log.human("設定ファイルを検証して。")
    call = log.tool_use("validate --strict")
    log.tool_result(call, "Exit code 1\nvalidation failed", is_error=True)
    log.assistant_text("検証に失敗しました。", final=False)
    log.human("そうではなく --lenient を使って。")
    call2 = log.tool_use("validate --lenient")
    log.tool_result(call2, "validated", is_error=False)
    log.assistant_text("検証できました。", final=True)
    log.turn_duration()
    return log.bytes()


def build_claude_cwd_change() -> bytes:
    """DD-05：ホームで起動 → 許可 project の cwd へ移動 → 別の project の cwd へ移動。"""
    log = ClaudeLog("cwdchange", cwd=HOME)
    log.human("ここはホームです。")
    log.assistant_text("了解しました。", final=True)
    log.at(PROJECT_A).human("プロジェクト A へ移動しました。")
    log.assistant_text("A で作業します。", final=True)
    log.at(PROJECT_B).human("次はプロジェクト B です。")
    log.assistant_text("B でも作業します。", final=True)
    return log.bytes()


def build_claude_interrupted() -> bytes:
    """中断の印を持つ user と tool_result。"""
    log = ClaudeLog("interrupted")
    log.human("危険なコマンドを実行して。")
    call = log.tool_use("rm -rf sample")
    log.tool_result(call, "The user doesn't want to proceed with this tool use.", is_error=True)
    log.interrupt_marker(for_tool=True)
    log.human("やっぱり別の方法で。")
    log.assistant_text("考えています。", final=False)
    log.interrupt_marker()
    return log.bytes()


def build_claude_subagent() -> bytes:
    """サブエージェントのファイル（全レコード isSidechain = true sessionId は親セッション）。"""
    parent = fake_uuid("claude:basic")
    log = ClaudeLog("subagent", sidechain=True, session=parent)
    log.wrapped_user("サブエージェントの初回プロンプトです。")   # origin.kind が human でも sidechain は発話にしない
    call = log.tool_use("ls", name="Bash")
    log.tool_result(call, "file-a\nfile-b", is_error=False)
    log.assistant_text("調査が終わりました。", final=True)
    return log.bytes()


def build_claude_unknown_format() -> bytes:
    log = ClaudeLog("unknown")
    log.human("既知の行です。")
    log.rows.append({"type": "future-record-kind", "sessionId": log.session, "cwd": PROJECT_A})
    log.raw('{"type":"user","sessionId":"' + log.session + '","message":{"role":"user","content":')
    log.t = 5.0
    log.assistant_block({"type": "tool_use", "name": "Bash", "input": {"command": "ls"}}, "tool_use")  # id が無い
    log.assistant_text("既知の応答です。", final=True)
    return log.bytes()


def build_secrets() -> bytes:
    """ダミーの鍵・トークン・メール（形式だけ模倣 実在の値ではない）。"""
    log = ClaudeLog("secrets")
    pem = ("-----BEGIN RSA PRIVATE KEY-----\nZHVtbXkga2V5IG1hdGVyaWFsIGZvciB0ZXN0cw==\n-----END RSA PRIVATE KEY-----")
    log.human("鍵とトークンを貼ります。\nAuthorization: Bearer dummyBearerValue0123456789\n"
              + "sk-" + "A" * 32 + " ghp_" + "B" * 36 + " AKIA" + "C" * 16 + "\n"
              + "連絡先 dummy.person@example.invalid\n" + pem + "\napi_key=dummyApiKeyValue99")
    call = log.tool_use('curl -H "Authorization: Basic ZHVtbXk6ZHVtbXk=" https://example.invalid/api')
    log.tool_result(call, "token: dummyTokenValue12345 jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJkdW1teSJ9.ZHVtbXlzaWc",
                    is_error=False)
    log.assistant_text("受け取りました。", final=True)
    return log.bytes()


def build_rotated_gen1() -> bytes:
    log = ClaudeLog("rotated", session=fake_uuid("claude:rotated"))
    log.human("世代 1 の依頼です。")
    log.assistant_text("世代 1 の応答です。", final=True)
    log.human("世代 1 の続きです。")
    log.assistant_text("世代 1 の続きの応答です。", final=True)
    return log.bytes()


def build_rotated_gen2() -> bytes:
    log = ClaudeLog("rotated-gen2", session=fake_uuid("claude:rotated"))
    log.human("世代 2 は別の内容で再作成されました。")
    log.assistant_text("世代 2 の応答です。", final=True)
    return log.bytes()


def build_partial_line() -> bytes:
    """claude_basic の最終行を途中で切る（末尾の改行なし 合成）。"""
    full = build_claude_basic()
    body = full.rstrip(b"\n")
    start = body.rfind(b"\n") + 1
    cut = start + (len(body) - start) // 2
    return full[:cut]


def all_fixtures() -> dict[str, bytes]:
    return {
        "codex_basic.jsonl": build_codex_basic(),
        "codex_small.jsonl": build_codex_small(),
        "codex_small_append.jsonl": build_codex_small_append(),
        "codex_fix_after_error.jsonl": build_codex_fix_after_error(),
        "codex_multi_command.jsonl": build_codex_multi_command(),
        "codex_interrupted.jsonl": build_codex_interrupted(),
        "codex_long_build_success.jsonl": build_long_build_success(),
        "codex_mixed_errors.jsonl": build_mixed_errors(),
        "codex_mixed_errors_shared_prefix.jsonl": build_mixed_errors_shared_template_prefix(),
        "codex_chitchat.jsonl": build_chitchat(),
        "claude_basic.jsonl": build_claude_basic(),
        "claude_basic_append.jsonl": build_claude_basic_append(),
        "claude_correction_once.jsonl": build_claude_correction_once(),
        "claude_cwd_change.jsonl": build_claude_cwd_change(),
        "claude_interrupted.jsonl": build_claude_interrupted(),
        "claude_subagent.jsonl": build_claude_subagent(),
        "partial_line.jsonl": build_partial_line(),
        "rotated/gen1.jsonl": build_rotated_gen1(),
        "rotated/gen2.jsonl": build_rotated_gen2(),
        "unknown_format.jsonl": build_codex_unknown_format(),
        "claude_unknown_format.jsonl": build_claude_unknown_format(),
        "secrets.jsonl": build_secrets(),
    }


def main(out_dir: str | None = None) -> int:
    root = Path(out_dir) if out_dir else FIXTURES
    for name, data in all_fixtures().items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        print(f"{name}: {len(data)} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1] if len(sys.argv) > 1 else None))
