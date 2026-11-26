"""Hermes の DB の読み取り（CT-DD-02）。依存するのは DB の表の列だけで、Hermes のコードは使わない。

読み取り専用の URI（mode=ro）と query_only で開く。書き込み・チェックポイントを起こさない。
"""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from ..normalize.redact import MAX_HITS_PER_EVENT, Redactor
from ..util import to_utc_iso

# 圧縮の要約・再掲の本文の接頭辞（CT-DD-02「取り込む単位と重複の扱い」）
COMPACTION_PREFIXES = ("[CONTEXT COMPACTION", "[PRIOR CONTEXT", "[STILL IN PROGRESS", "[Your active tas")
REQUIRED_COLUMNS = ("id", "session_id", "role", "content", "timestamp", "message_uid")
CHUNK = 400


class SourceUnavailable(Exception):
    """入力 DB を開けない・ロックされている（今回は諦め 次回に再試行 終了コード 0）。"""


class SourceFormatError(Exception):
    """入力 DB に必要な列が無い（終了コード 1）。"""


def source_key(path: Path | str) -> str:
    """`hdb:` + 入力 DB の実パスの sha256 先頭16文字。"""
    real = os.path.realpath(os.path.expanduser(str(path)))
    return "hdb:" + hashlib.sha256(real.encode("utf-8", "surrogatepass")).hexdigest()[:16]


def open_readonly(path: Path | str) -> sqlite3.Connection:
    try:
        conn = sqlite3.connect(f"file:{quote(str(path))}?mode=ro", uri=True, timeout=1.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
        conn.execute("SELECT 1 FROM sqlite_master LIMIT 1")
    except sqlite3.Error as exc:
        raise SourceUnavailable(type(exc).__name__) from None
    return conn


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def iso_from_timestamp(value: object) -> str:
    """Hermes の timestamp（UNIX 秒 または ISO 文字列）を UTC の ISO（ミリ秒・Z）へ。読めなければ 1970 年。"""
    if isinstance(value, str):
        iso = to_utc_iso(value)
        if iso:
            return iso
        try:
            value = float(value)
        except ValueError:
            value = 0.0
    try:
        dt = datetime.fromtimestamp(float(value), timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        dt = datetime.fromtimestamp(0, timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def redact_body(redactor: Redactor, text: str) -> tuple[str, bool]:
    """秘匿化後の本文と、検出が上限を超えたか（超えたら本文は保存しない）。"""
    redacted, hits = redactor.redact_text(text or "", MAX_HITS_PER_EVENT)
    return redacted, hits > MAX_HITS_PER_EVENT


# --- メッセージの読み取り -----------------------------------------------------------------------------

@dataclass(frozen=True)
class Message:
    """message_uid ごとの行の集まり（id の昇順）。"""
    session_id: str
    uid: str
    rows: tuple[sqlite3.Row, ...]


def _columns(conn: sqlite3.Connection) -> set[str]:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(messages)")}
    missing = [c for c in REQUIRED_COLUMNS if c not in cols]
    if missing:
        raise SourceFormatError(f"messages に列が無い: {','.join(missing)}")
    return cols


def _select(cols: set[str]) -> str:
    extra = ", ".join(f"m.{c}" if c in cols else f"NULL AS {c}" for c in ("tool_calls", "_compressed_summary"))
    return (f"SELECT m.id, m.session_id, m.role, m.content, m.timestamp, {extra}, "
            "COALESCE(m.message_uid, 'rowid:' || m.id) AS uid "
            "FROM messages m JOIN sessions s ON s.id = m.session_id")


def table_state(conn: sqlite3.Connection) -> tuple[int, str | None]:
    """(最大の id, 最小の id の行の指紋)。空なら (0, None)。"""
    _columns(conn)
    row = conn.execute("SELECT MAX(id) FROM messages").fetchone()
    if row[0] is None:
        return 0, None
    first = conn.execute("SELECT session_id, message_uid FROM messages ORDER BY id LIMIT 1").fetchone()
    return int(row[0]), f"{first['session_id']}:{first['message_uid']}"


def read_messages(conn: sqlite3.Connection, sources: tuple[str, ...], since_id: int) -> list[Message]:
    """id が since_id より後の行を持つメッセージを、全版の行つきで返す（採用規則を全版で適用するため）。"""
    cols = _columns(conn)
    marks = ",".join("?" * len(sources))
    base = _select(cols) + f" WHERE s.source IN ({marks}) AND m.role IN ('user','assistant')"
    touched = conn.execute(base + " AND m.id > ?", (*sources, since_id)).fetchall()
    keys = {(r["session_id"], r["uid"]) for r in touched}
    sessions = sorted({k[0] for k in keys})
    rows: list[sqlite3.Row] = []
    for i in range(0, len(sessions), CHUNK):
        part = sessions[i:i + CHUNK]
        rows += conn.execute(base + f" AND m.session_id IN ({','.join('?' * len(part))}) ORDER BY m.id",
                             (*sources, *part)).fetchall()
    grouped: dict[tuple[str, str], list[sqlite3.Row]] = {}
    for r in rows:
        key = (r["session_id"], r["uid"])
        if key in keys:
            grouped.setdefault(key, []).append(r)
    return [Message(k[0], k[1], tuple(v)) for k, v in grouped.items()]


def read_versions(conn: sqlite3.Connection, session_id: str, uid: str) -> list[sqlite3.Row]:
    """元の発言の位置（session_id・message_uid）から全版の行を id の昇順で返す（表示用 展開から呼ぶ）。"""
    cols = _columns(conn)
    return conn.execute(_select(cols) + " WHERE m.session_id = ? AND COALESCE(m.message_uid, 'rowid:' || m.id) = ? "
                        "AND m.role IN ('user','assistant') ORDER BY m.id", (session_id, uid)).fetchall()


def is_compaction(row: sqlite3.Row) -> bool:
    if row["_compressed_summary"]:
        return True
    return (row["content"] or "").lstrip().startswith(COMPACTION_PREFIXES)


def adopt(rows) -> tuple[sqlite3.Row | None, int]:
    """採用規則（CT-DD-02）：圧縮・再掲を除き 最初の行を採る。戻り値は (採る行 採らなかった別本文の版の数)。"""
    kept = [r for r in rows if not is_compaction(r)]
    if not kept:
        return None, 0
    first = kept[0]
    ignored = sum(1 for r in kept[1:] if (r["content"] or "") != (first["content"] or ""))
    return first, ignored


# --- 委任・返却の識別（CT-DD-02 提案・要検証）-----------------------------------------------------------

DELEGATE_SCRIPT = "pi-delegate.py"          # 改名前の過去ログ（スクリプトの直接実行）
RETURN_SCRIPT = "pi-task-return.py"
DELEGATE_MODULE = ["-m", "cos_orchestrator.pi_delegate"]
RETURN_MODULE = ["-m", "cos_orchestrator.pi_task_return"]
ORCA_DELEGATE = (("orca", "orchestration", "send"), ("orca", "orchestration", "worker-start"),
                 ("orca", "agent", "launch"))
SEPARATORS = {"&&", "||", ";", "|", "&"}
READ_ONLY_FLAGS = {"--help", "-h"}


def terminal_commands(tool_calls: object) -> list[tuple[int, str]]:
    """tool_calls（JSON 配列の文字列）から terminal 呼び出しの (番号, コマンド) を返す。壊れていれば空。"""
    if isinstance(tool_calls, str):
        try:
            tool_calls = json.loads(tool_calls)
        except ValueError:
            return []
    if not isinstance(tool_calls, list):
        return []
    found = []
    for n, call in enumerate(tool_calls):
        func = call.get("function") if isinstance(call, dict) else None
        if not isinstance(func, dict) or func.get("name") != "terminal":
            continue
        args = func.get("arguments")
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                continue
        command = args.get("command") if isinstance(args, dict) else None
        if isinstance(command, str) and command.strip():
            found.append((n, command))
    return found


def _segments(command: str) -> list[list[str]]:
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:
        return []
    segs: list[list[str]] = [[]]
    for tok in tokens:
        if tok in SEPARATORS:
            segs.append([])
        else:
            segs[-1].append(tok)
    return [s for s in segs if s]


def _strip_prefix(seg: list[str]) -> list[str]:
    """先頭の環境変数の代入・インタプリタ（python）を外す。"""
    i = 0
    while i < len(seg) and "=" in seg[i] and not seg[i].startswith(("-", "/")) and seg[i].split("=")[0].isidentifier():
        i += 1
    seg = seg[i:]
    if seg and Path(seg[0]).name.startswith("python"):
        seg = seg[1:]
    return seg


def classify_command(command: str) -> tuple[str, str] | None:
    """('delegate'|'return', 名前) または None。実行だけを拾い、読むだけ・--help は除く。"""
    for seg in _segments(command):
        seg = _strip_prefix(seg)
        if not seg or READ_ONLY_FLAGS & set(seg):
            continue
        name = Path(seg[0]).name
        if name in ("bash", "sh", "zsh") and len(seg) >= 3 and seg[1] in ("-c", "-lc"):
            inner = classify_command(seg[2])    # bash -lc "…" の中身
            if inner:
                return inner
            continue
        if name == DELEGATE_SCRIPT or seg[:2] == DELEGATE_MODULE:
            return "delegate", "pi-delegate"
        if name == RETURN_SCRIPT or seg[:2] == RETURN_MODULE:
            return "return", "pi-task-return"
        for prefix in ORCA_DELEGATE:
            if tuple(seg[:3]) == prefix:
                return "delegate", " ".join(prefix)
    return None


def task_id_of(command: str) -> str | None:
    import re
    m = re.search(r"--task(?:-id)?(?:=|\s+)([A-Za-z0-9._:\-]+)", command)
    return m.group(1) if m else None
