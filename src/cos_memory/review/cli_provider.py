"""Claude Code / Codex CLI を子プロセスで呼ぶ Provider。入力は stdin で渡し shell を使わず cwd は一時ディレクトリにする。

失敗は理由コードだけの例外にする（応答本文・入力本文・CLI のエラー文を例外メッセージへ残さない）。
従量課金にならないよう API キーの環境変数は子プロセスへ渡さない。
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path

from .provider import (ProviderError, ProviderExit, ProviderNoResponse, ProviderTimeout, ProviderUnavailable,
                       ProviderUsageLimit)

DEFAULT_TIMEOUT_SECONDS = 540          # lease（600 秒）より短くする
RULES_PATH = Path(__file__).resolve().parent / "rules" / "learn" / "SKILL.md"
STDIN_INSTRUCTION = "上の入力を規則に従って判定し JSON だけを返す。"
STRIPPED_ENV = {"claude": ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"), "codex": ("OPENAI_API_KEY", "CODEX_API_KEY")}
CODEX_DISABLED_FEATURES = ("shell_tool", "unified_exec", "apps", "plugins", "hooks", "memories",
                           "browser_use", "browser_use_external", "computer_use")
_LIMIT_MARKERS = ("usage limit", "rate limit", "limit reached")


def _make_errors(prefix: str) -> dict[str, type]:
    """実行役ごとのクラス名（error_code として DB に残る）を持つ共通の階層の派生。"""
    base = type(f"{prefix}Error", (ProviderError,), {})
    out = {"Error": base}
    for kind, parent in (("UsageLimit", ProviderUsageLimit), ("Timeout", ProviderTimeout),
                         ("Unavailable", ProviderUnavailable), ("Exit", ProviderExit),
                         ("NoResponse", ProviderNoResponse)):
        out[kind] = type(f"{prefix}{kind}", (base, parent), {})
    return out


CLAUDE_ERRORS = _make_errors("Claude")
CODEX_ERRORS = _make_errors("Codex")


def is_usage_limit(text: object) -> bool:
    """種別の判定だけに使い 保存・表示しない。"""
    return isinstance(text, str) and any(m in text.lower() for m in _LIMIT_MARKERS)


def _int(v: object) -> int:
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else 0


class _CliProvider:
    name = ""
    errors: dict[str, type] = {}

    def __init__(self, model: str, *, effort: str | None = None, rules_path: Path = RULES_PATH, timeout: float = DEFAULT_TIMEOUT_SECONDS,
                 command: str | None = None):
        if not isinstance(model, str) or not model.strip():
            raise ValueError("model は空でない文字列でなければならない")
        if not Path(rules_path).is_file():
            raise ValueError("判断規則ファイルが無い")
        self.effort = effort
        self.model, self.rules_path, self.timeout = model, Path(rules_path), timeout
        self.command = command or self.name
        self.last_usage: tuple[int, int] | None = None
        self.last_model: str | None = None

    def _env(self) -> dict[str, str]:
        return {k: v for k, v in os.environ.items() if k not in STRIPPED_ENV[self.name]}

    def _run(self, argv: list[str], prompt: str, cwd: str) -> subprocess.CompletedProcess:
        try:
            return subprocess.run(argv, input=prompt.encode("utf-8"), capture_output=True, timeout=self.timeout,
                                  cwd=cwd, env=self._env(), shell=False, check=False)
        except subprocess.TimeoutExpired:
            raise self.errors["Timeout"](f"{self.name}_timeout") from None
        except OSError:
            raise self.errors["Unavailable"](f"{self.name}_unavailable") from None

    def _fail(self, kind: str, code: str, usage=None):
        error = self.errors[kind](code)
        error.usage = usage
        raise error


class ClaudeProvider(_CliProvider):
    name = "claude"
    errors = CLAUDE_ERRORS

    def argv(self) -> list[str]:
        effort = ["--effort", self.effort] if self.effort else []
        return [self.command, "-p", "--model", self.model, *effort, "--safe-mode", "--tools", "", "--strict-mcp-config",
                "--no-session-persistence", "--output-format", "json", "--system-prompt-file", str(self.rules_path),
                STDIN_INSTRUCTION]

    def complete(self, prompt: str) -> str:
        if not isinstance(prompt, str):
            raise TypeError("prompt は文字列でなければならない")
        self.last_usage = self.last_model = None
        with tempfile.TemporaryDirectory(prefix="ai-companion-claude-") as cwd:
            done = self._run(self.argv(), prompt, cwd)
        data = _result_object(done.stdout)
        if done.returncode != 0:
            if is_usage_limit(_result_text(data)) or is_usage_limit(done.stderr.decode("utf-8", "replace")):
                self._fail("UsageLimit", "claude_usage_limit")
            self._fail("Exit", f"claude_exit_{done.returncode}")
        if data is None:
            self._fail("NoResponse", "claude_no_response")
        usage = _claude_usage(data)
        self.last_usage = usage
        self.last_model = _claude_model(data, self.model)
        text = _result_text(data)
        if data.get("is_error") or str(data.get("subtype", "success")) != "success":
            self._fail("UsageLimit" if is_usage_limit(text) else "NoResponse",
                       "claude_usage_limit" if is_usage_limit(text) else "claude_no_response", usage)
        if not isinstance(text, str) or not text.strip():
            self._fail("NoResponse", "claude_no_response", usage)
        return text.strip()


def _result_object(stdout: bytes) -> dict | None:
    try:
        data = json.loads(stdout.decode("utf-8", "replace"))
    except ValueError:
        return None
    if isinstance(data, list):
        data = next((d for d in reversed(data) if isinstance(d, dict) and d.get("type") == "result"), None)
    return data if isinstance(data, dict) else None


def _result_text(data: dict | None) -> object:
    return data.get("result") if isinstance(data, dict) else None


def _claude_usage(data: dict) -> tuple[int, int] | None:
    u = data.get("usage")
    if not isinstance(u, dict):
        return None
    i = _int(u.get("input_tokens")) + _int(u.get("cache_creation_input_tokens")) + _int(u.get("cache_read_input_tokens"))
    o = _int(u.get("output_tokens"))
    return (i, o) if (i or o) else None


def _claude_model(data: dict, requested: str) -> str:
    """使われたモデルは modelUsage のキー 補助モデル（haiku など）が混ざるので 要求したモデルを含めば それを優先する。"""
    usage = data.get("modelUsage")
    keys = [k for k in usage if isinstance(k, str)] if isinstance(usage, dict) else []
    if not keys or any(k == requested or k.startswith(requested) for k in keys):
        return requested
    return max(keys, key=lambda k: _int(usage[k].get("outputTokens")) if isinstance(usage[k], dict) else 0)


class CodexProvider(_CliProvider):
    name = "codex"
    errors = CODEX_ERRORS

    def argv(self, output_file: str) -> list[str]:
        argv = [self.command, "exec", "--ephemeral", "--ignore-user-config", "--ignore-rules", "--skip-git-repo-check",
                "-s", "read-only", "--color", "never", "--json", "-m", self.model, "-o", output_file]
        if self.effort:
            argv += ["-c", f'model_reasoning_effort="{self.effort}"']
        for feature in CODEX_DISABLED_FEATURES:
            argv += ["--disable", feature]
        rules = self.rules_path.read_text(encoding="utf-8")
        return argv + ["-c", "developer_instructions=" + json.dumps(rules, ensure_ascii=False), "-"]

    def complete(self, prompt: str) -> str:
        if not isinstance(prompt, str):
            raise TypeError("prompt は文字列でなければならない")
        self.last_usage = self.last_model = None
        with tempfile.TemporaryDirectory(prefix="ai-companion-codex-") as cwd:
            out = Path(cwd) / "last-message.txt"
            done = self._run(self.argv(str(out)), prompt, cwd)
            usage = _codex_usage(done.stdout)
            if done.returncode != 0:
                blob = done.stderr.decode("utf-8", "replace") + "\n" + _codex_error_text(done.stdout)
                if is_usage_limit(blob):
                    self._fail("UsageLimit", "codex_usage_limit", usage)
                self._fail("Exit", f"codex_exit_{done.returncode}", usage)
            try:
                text = out.read_text(encoding="utf-8")
            except OSError:
                text = ""
        self.last_model = self.model
        self.last_usage = usage
        if not text.strip():
            self._fail("NoResponse", "codex_no_response", usage)
        return text.strip()


def _codex_error_text(stdout: bytes) -> str:
    """JSONL のうち type に error / turn.failed を含むイベントの文字列だけを連結する（判定専用 保存しない）。"""
    parts: list[str] = []

    def walk(v: object) -> None:
        if isinstance(v, str):
            parts.append(v)
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)

    for line in stdout.split(b"\n"):
        try:
            event = json.loads(line)
        except ValueError:
            continue
        kind = event.get("type") if isinstance(event, dict) else None
        if isinstance(kind, str) and ("error" in kind or "turn.failed" in kind):
            walk(event)
    return "\n".join(parts)


def _codex_usage(stdout: bytes) -> tuple[int, int] | None:
    """JSONL の最後の usage（input_tokens / output_tokens）。無ければ None（呼び出し側が文字数÷3で推定）。"""
    found = None
    for line in stdout.split(b"\n"):
        try:
            event = json.loads(line)
        except ValueError:
            continue
        u = event.get("usage") if isinstance(event, dict) else None
        if isinstance(u, dict):
            i, o = _int(u.get("input_tokens")), _int(u.get("output_tokens"))
            if i or o:
                found = (i, o)
    return found


def make(name: str, model: str, effort: str | None, *, rules_path: Path | None = None):
    cls = {"claude": ClaudeProvider, "codex": CodexProvider}[name]
    return cls(model, effort=effort, **({"rules_path": rules_path} if rules_path else {}))
