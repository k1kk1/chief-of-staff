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


def _looks_like_json(text: str) -> bool:
    return text[:1] in ("{", "[")


def parse_line(stdout: str) -> str:
    """fm の標準出力から1行要約を取り出す。条件外は AppleFmRejected。"""
    text = stdout.strip()
    if text[:1] == "{":
        try:
            data = json.loads(text)
        except ValueError:
            raise AppleFmRejected("JSON 形の出力を解釈できない") from None
        line = data.get("line") if isinstance(data, dict) else None
        if not isinstance(line, str):
            raise AppleFmRejected("line が文字列でない")
        text = line.strip()
    if not text:
        raise AppleFmRejected("空の出力")
    if "\n" in text or "\r" in text:
        raise AppleFmRejected("複数行の出力")
    if _looks_like_json(text):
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
        except OSError as exc:
            raise AppleFmError(f"fm を起動できない: {exc}") from exc
    if proc.returncode != 0:
        raise AppleFmError(f"fm respond が終了コード {proc.returncode}")
    return parse_line(proc.stdout)
