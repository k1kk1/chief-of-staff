"""Pi（`pi -p --mode json`）を子プロセスで呼ぶ Provider。入力は stdin で渡し shell を使わない。

失敗は理由コードだけの PiError にする（応答本文・入力本文を例外メッセージへ残さない）。
Pi 1.6.0 の自動再試行（settings の retry.enabled）は CLI フラグで止められず ユーザー設定も書き換えない（既知の問題）。
"""

from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path

DEFAULT_MODEL = "openai/gpt-6-luna"
DEFAULT_TIMEOUT_SECONDS = 540          # lease（600 秒）より短くする
RULES_PATH = Path(__file__).resolve().parent / "rules" / "learn" / "SKILL.md"
STDIN_INSTRUCTION = "上の入力を規則に従って判定し JSON だけを返す。"


class PiError(RuntimeError):
    """Pi の失敗。メッセージは理由コードだけ。"""


class PiProvider:
    def __init__(self, model: str = DEFAULT_MODEL, *, rules_path: Path = RULES_PATH,
                 timeout: float = DEFAULT_TIMEOUT_SECONDS, command: str = "pi"):
        if not isinstance(model, str) or not model.strip():
            raise ValueError("model は空でない文字列でなければならない")
        if not Path(rules_path).is_file():
            raise ValueError("判断規則ファイルが無い")
        self.model, self.rules_path, self.timeout, self.command = model, Path(rules_path), timeout, command
        self.last_usage: tuple[int, int] | None = None

    def argv(self) -> list[str]:
        return [self.command, "-p", "--mode", "json", "--no-session", "--no-tools", "--no-mcp",
                "--no-extensions", "--no-skills", "--no-context-files", "--no-approve", "--offline",
                "--system-prompt", str(self.rules_path), "--model", self.model, "--thinking", "low",
                "--", STDIN_INSTRUCTION]

    def complete(self, prompt: str) -> str:
        if not isinstance(prompt, str):
            raise TypeError("prompt は文字列でなければならない")
        self.last_usage = None
        with tempfile.TemporaryDirectory(prefix="ai-companion-pi-") as cwd:
            try:
                done = subprocess.run(self.argv(), input=prompt.encode("utf-8"), capture_output=True,
                                      timeout=self.timeout, cwd=cwd, shell=False, check=False)
            except subprocess.TimeoutExpired:
                raise PiError("pi_timeout") from None
            except OSError:
                raise PiError("pi_unavailable") from None
        if done.returncode != 0:
            raise PiError(f"pi_exit_{done.returncode}")
        text, usage = parse_json_events(done.stdout)
        self.last_usage = usage
        return text


def parse_json_events(stdout: bytes) -> tuple[str, tuple[int, int] | None]:
    """最後の assistant の message_end から応答テキストと usage（input, output）を取る。"""
    final = None
    for line in stdout.split(b"\n"):
        line = line.rstrip(b"\r")
        if not line:
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        message = event.get("message") if isinstance(event, dict) else None
        if (isinstance(event, dict) and event.get("type") == "message_end" and isinstance(message, dict)
                and message.get("role") == "assistant"):
            final = message
    if final is None or final.get("stopReason") in ("error", "aborted"):
        raise PiError("pi_no_response")
    content = final.get("content")
    if isinstance(content, str):
        text = content
    elif isinstance(content, list):
        text = "".join(b.get("text", "") for b in content
                       if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str))
    else:
        text = ""
    if not text.strip():
        raise PiError("pi_no_response")
    usage = None
    raw = final.get("usage")
    if isinstance(raw, dict):
        i, o = raw.get("input"), raw.get("output")
        if all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in (i, o)) and (i or o):
            usage = (i, o)
    return text.strip(), usage
