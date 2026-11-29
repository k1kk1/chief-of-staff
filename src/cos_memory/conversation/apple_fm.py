"""Apple Foundation Models の単発呼出 adapter（AIDD-093 初段）。

`/usr/bin/fm respond` を1件ごとに subprocess で呼び、1行の要約文字列を返す。
fallback・機能設定・日次上限は呼び出し側の責務で、ここでは失敗を例外で返すだけにする。
`--schema` で `{"line": string}` の1行文字列を要求する。出力の実形式は実機で未確認のため、
JSON オブジェクトなら `line` を取り、そうでなければ本文をそのまま1行候補として検査する。
"""

from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path

from ..review.provider import ProviderError

FM_PATH = "/usr/bin/fm"
DEFAULT_TIMEOUT = 60.0

# `fm schema object --name Summary --string line` が出力する schema と同じ形（1行文字列）
LINE_SCHEMA = {
    "additionalProperties": False,
    "required": ["line"],
    "x-order": ["line"],
    "title": "Summary",
    "type": "object",
    "properties": {"line": {"type": "string"}},
}


class AppleFmError(Exception):
    """Apple FM の呼出失敗（fallback の判定対象は該当1件のみ）。"""


class AppleFmTimeout(AppleFmError):
    """件別 timeout 超過。"""


class AppleFmRejected(AppleFmError):
    """出力が1行文字列の条件を満たさない（空・複数行・JSON 形）。"""


class AppleFmUnavailable(AppleFmError):
    """Apple FM executable could not be started."""


class AppleFmExit(AppleFmError):
    """Apple FM subprocess returned a failure code."""


def _plain_bracketed_prefix(text: str) -> bool:
    """明示的な [label]/ {label} と後続要約からなる通常文か判定する。"""
    if text[:1] not in ("{", "["):
        return False
    close = "}" if text[0] == "{" else "]"
    end = text.find(close, 1)
    return end > 1 and bool(text[end + 1 :].strip())


def _looks_like_json(text: str) -> bool:
    return text[:1] in ("{", "[")


def parse_line(stdout: str) -> str:
    """fm の標準出力から1行要約を取り出す。条件外は AppleFmRejected。"""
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
    """1件を要約して1行文字列を返す。失敗・timeout は AppleFmError 系の例外。"""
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
    """Apple FM が失敗し fallback の実行役を使いたいが 日次上限に達している。"""


class AppleFmProvider:
    """build_tree 用の Provider。Apple FM は日次トークン上限の対象外。"""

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
    """Apple FM を先に呼び 失敗・timeout の該当1件だけ fallback の実行役（既定 luna）へ回す。

    name / model / effort / last_usage は直前の呼出で実際に使った実行役のもの。
    budget_exempt は Apple FM 側の呼出に日次上限を掛けないことを build に伝える。
    fallback は fallback_gate()（build が日次上限で束縛する）が真のときだけ呼ぶ。
    """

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
