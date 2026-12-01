"""Apple Foundation Models single-line summary adapter (`/usr/bin/fm respond`)."""
from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path

from ..review.provider import ProviderError

FM_PATH = "/usr/bin/fm"
DEFAULT_TIMEOUT = 60.0

LINE_SCHEMA = {
    "additionalProperties": False,
    "required": ["line"],
    "x-order": ["line"],
    "title": "Summary",
    "type": "object",
    "properties": {"line": {"type": "string"}},
}


class AppleFmError(Exception):
    """Apple FM invocation failure."""


class AppleFmTimeout(AppleFmError):
    """Per-item timeout exceeded."""


class AppleFmRejected(AppleFmError):
    """Output did not satisfy single-line constraints."""


class AppleFmUnavailable(AppleFmError):
    """Apple FM executable could not be started."""


class AppleFmExit(AppleFmError):
    """Apple FM subprocess returned a failure code."""


def _plain_bracketed_prefix(text: str) -> bool:
    if text[:1] not in ("{", "["):
        return False
    close = "}" if text[0] == "{" else "]"
    end = text.find(close, 1)
    return end > 1 and bool(text[end + 1 :].strip())


def _looks_like_json(text: str) -> bool:
    return text[:1] in ("{", "[")


def parse_line(stdout: str) -> str:
    text = stdout.strip()
    plain_prefix = False
    if text[:1] in ("{", "["):
        try:
            data, end = json.JSONDecoder().raw_decode(text)
        except ValueError:
            if not _plain_bracketed_prefix(text):
                raise AppleFmRejected("JSON 形の出力を解釈できない") from None
            plain_prefix = True
        else:
            if text[end:].strip():
                raise AppleFmRejected("JSON の後に余剰テキストがある")
            if text[0] == "[":
                raise AppleFmRejected("JSON 形の出力")
            line = data.get("line") if isinstance(data, dict) else None
            if not isinstance(line, str):
                raise AppleFmRejected("line が文字列でない")
            text = line.strip()
            plain_prefix = _plain_bracketed_prefix(text)
    if not text:
        raise AppleFmRejected("空の出力")
    if "\n" in text or "\r" in text:
        raise AppleFmRejected("複数行の出力")
    if _looks_like_json(text) and not plain_prefix:
        raise AppleFmRejected("JSON 形の1行")
    return text


def summarize_line(
    prompt: str,
    *,
    instructions: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    fm_path: str = FM_PATH,
) -> str:
    with tempfile.TemporaryDirectory(prefix="cos-fm-") as tmp:
        schema = Path(tmp) / "line.schema.json"
        schema.write_text(json.dumps(LINE_SCHEMA), encoding="utf-8")
        cmd = [fm_path, "respond", "--no-stream", "--schema", str(schema)]
        if instructions:
            cmd += ["--instructions", instructions]
        try:
            proc = subprocess.run(
                cmd, input=prompt, capture_output=True, text=True, timeout=timeout, check=False
            )
        except subprocess.TimeoutExpired:
            raise AppleFmTimeout(f"fm respond が {timeout:g} 秒を超えた") from None
        except OSError:
            raise AppleFmUnavailable("fm_unavailable") from None
    if proc.returncode != 0:
        raise AppleFmExit("fm_exit")
    return parse_line(proc.stdout)


class FallbackBudgetExhausted(ProviderError):
    """Apple FM failed and fallback exceeds daily token budget."""


class AppleFmProvider:
    name = "apple-fm"
    model = "fm/system"
    effort = "off"
    last_model = None
    last_usage = None

    def __init__(self, *, timeout: float = DEFAULT_TIMEOUT, fm_path: str = FM_PATH):
        self.timeout, self.fm_path = timeout, fm_path

    def complete(self, prompt: str) -> str:
        return summarize_line(prompt, timeout=self.timeout, fm_path=self.fm_path)


class FallbackSummaryProvider:
    budget_exempt = True

    def __init__(self, primary, fallback):
        self.primary, self.fallback = primary, fallback
        self.fallback_gate = None
        self.last_exempt = True
        self.last_fm_failure_kind = "none"
        self._adopt(primary)

    def _adopt(self, provider) -> None:
        self.name, self.model, self.effort = provider.name, provider.model, provider.effort
        self.last_model = getattr(provider, "last_model", None)
        self.last_usage = getattr(provider, "last_usage", None)

    def complete(self, prompt: str) -> str:
        self.last_exempt = True
        self._adopt(self.primary)
        try:
            result = self.primary.complete(prompt)
            self.last_fm_failure_kind = "none"
            return result
        except AppleFmError as exc:
            self.last_fm_failure_kind = (
                "timeout" if isinstance(exc, AppleFmTimeout) else
                "rejected" if isinstance(exc, AppleFmRejected) else
                "unavailable" if isinstance(exc, AppleFmUnavailable) else "exit")
        if self.fallback_gate is not None and not self.fallback_gate():
            raise FallbackBudgetExhausted("fallback_budget_exhausted")
        self.last_exempt = False
        self._adopt(self.fallback)
        try:
            return self.fallback.complete(prompt)
        finally:
            self._adopt(self.fallback)
