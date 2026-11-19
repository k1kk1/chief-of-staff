"""増分取込（C03 / F-02 詳細設計 §7.3・§7.5）。

読み取り：committed_offset から最大 max_read_bytes まで読み 最後の改行より後ろは書きかけとして進めない。
行ごとに JSON として解析 → アダプタで共通イベントへ変換（§7.2）→ 秘匿化（§8.1）→ 本文の切り詰め → 一括確定（BD-03）。
replay（§7.4）も同じ変換（convert_lines）と保存（insert_rows）を使う。
"""

from __future__ import annotations

import json
import os
import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Iterable

from .adapters import get_adapter, parser_version_for
from .adapters.base import Adapter
from .config import Config, IngestDef
from .normalize.events import (
    ARGS_SUMMARY_MAX_CHARS, BODY_KEYS, EVENT_SCHEMA_VERSION, EventRow, Line, QuarantineRow,
)
from .normalize.redact import MAX_HITS_PER_EVENT, Redactor
from .store.db import write_transaction
from .util import (
    clean_str, make_event_id, make_item_key, make_ref, now_iso, safe_name, sha256_hex, truncate_bytes, truncate_chars,
)

HEAD_MAX = 4096          # head_len = min(4096, committed_offset)
SCAN_CHUNK = 1 << 20     # 巨大行の次の改行を探すときの読み取り単位


# --- 行の読み取り ---------------------------------------------------------------------------

@dataclass(frozen=True)
class RawLine:
    start: int
    end: int                 # 改行の直後
    data: bytes | None       # 改行を含まない本文 上限超（oversize）は None
    size: int                # 本文のバイト数（改行を含まない）


@dataclass
class Window:
    lines: list[RawLine]
    end: int                 # 消費した位置（完全な行の末尾）
    data: bytes = b""        # 読んだバイト列そのもの（offset から）head_hash を窓と同じバイトから出すため


def pread_full(fd: int, n: int, offset: int) -> bytes:
    chunks: list[bytes] = []
    got = 0
    while got < n:
        chunk = os.pread(fd, n - got, offset + got)
        if not chunk:
            break
        chunks.append(chunk)
        got += len(chunk)
    return b"".join(chunks)


def find_newline(fd: int, start: int, file_size: int) -> int | None:
    """start 以降で最初の改行の位置（file_size まで）。無ければ None（書きかけの行）。"""
    pos = start
    while pos < file_size:
        chunk = pread_full(fd, min(SCAN_CHUNK, file_size - pos), pos)
        if not chunk:
            return None
        index = chunk.find(b"\n")
        if index >= 0:
            return pos + index
        pos += len(chunk)
    return None


def read_window(fd: int, offset: int, file_size: int, limit: int, max_line_bytes: int) -> Window:
    """offset から最大 limit バイトを読み 改行で終わる完全な行だけを返す（§7.3 読み取り 1〜3 §7.5 巨大行）。"""
    n = min(limit, max(0, file_size - offset))
    data = pread_full(fd, n, offset)
    lines: list[RawLine] = []
    pos = 0
    while True:
        nl = data.find(b"\n", pos)
        if nl < 0:
            break
        size = nl - pos
        body = None if size > max_line_bytes else data[pos:nl]
        lines.append(RawLine(offset + pos, offset + nl + 1, body, size))
        pos = nl + 1
    end = offset + pos
    if pos == 0 and len(data) >= max_line_bytes:
        # 窓内に改行が無く窓長が max_line_bytes 以上の行：oversize として次の改行まで読み飛ばす（§7.5）
        nl = find_newline(fd, offset + len(data), file_size)
        if nl is not None:
            lines.append(RawLine(offset, nl + 1, None, nl - offset))
            end = nl + 1
    return Window(lines, end, data)


# --- 世代の判定 -------------------------------------------------------------------------------

def judge_generation(fd: int, st: os.stat_result, wm: sqlite3.Row | None) -> str | None:
    """新しい世代なら理由 同じ世代なら None（基本設計 F-02 の 1 / §7.3）。

    次のいずれかで新しい世代：ino が変わった（dev は補助で使わない）・先頭 head_len バイトの sha256 が head_hash と異なる・
    ファイルサイズが committed_offset より小さい。
    """
    if wm is None:
        return "first"
    if str(st.st_ino) != wm["ino"]:
        return "ino"
    if st.st_size < wm["committed_offset"]:
        return "shrunk"
    head_len = wm["head_len"]
    if head_len > 0:
        head = pread_full(fd, head_len, 0)
        if len(head) < head_len or sha256_hex(head) != wm["head_hash"]:
            return "head"
    return None


def latest_watermark(conn: sqlite3.Connection, source_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM watermarks WHERE source_id = ? ORDER BY generation DESC LIMIT 1", (source_id,)
    ).fetchone()


# --- 変換（アダプタ → 秘匿化 → 切り詰め）---------------------------------------------------------

@dataclass
class Converted:
    events: list[EventRow] = field(default_factory=list)
    quarantines: list[QuarantineRow] = field(default_factory=list)
    stats: Counter = field(default_factory=Counter)
    format_version: str | None = None


def _reject_constant(name: str) -> Any:
    raise ValueError(f"JSON として不正な定数: {name}")


def _dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _clean(value: Any) -> Any:
    if isinstance(value, str):
        return clean_str(value)
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_clean(v) for v in value]
    return value


def _quarantine_row(source_id: str, generation: int, start: int, end: int, reason: str, meta: dict | None) -> QuarantineRow:
    return QuarantineRow(
        item_key=make_item_key(source_id, generation, start, end, reason),
        source_id=source_id, generation=generation, byte_start=start, byte_end=end, reason=reason,
        safe_meta=None if meta is None else _dumps(meta),
    )


def convert_lines(
    raw_lines: Iterable[RawLine],
    *,
    adapter: Adapter,
    source_id: str,
    session_id: str,
    generation: int,
    parser_version: str,
    redactor: Redactor,
    ingest_cfg: IngestDef,
) -> Converted:
    """完全な行の並びを 1 バッチとして変換する（アダプタの状態はこのバッチの中だけ）。"""
    result = Converted()
    adapter.begin_batch()
    for raw in raw_lines:
        if raw.data is None:  # 上限超の行：解析せず 位置とバイト数だけ記録
            result.quarantines.append(
                _quarantine_row(source_id, generation, raw.start, raw.end, "oversize", {"bytes": raw.size}))
            continue
        if not raw.data.strip():
            continue  # 空行はレコードではない
        try:
            record = json.loads(raw.data.decode("utf-8"), parse_constant=_reject_constant)
        except (UnicodeDecodeError, ValueError, RecursionError):
            result.quarantines.append(
                _quarantine_row(source_id, generation, raw.start, raw.end, "parse_error", {"bytes": raw.size}))
            continue
        line = Line(raw.start, raw.end, record, make_ref(source_id, generation, raw.start, raw.end))
        try:
            out = adapter.convert(line)
        except Exception as exc:  # noqa: BLE001 毒入りの1行を隔離して続ける（例外の型名だけ残す m-3）
            result.quarantines.append(_quarantine_row(
                source_id, generation, raw.start, raw.end, "unknown_format", {"type": safe_name(type(exc).__name__)}))
            continue
        result.stats.update(out.stats)
        if out.format_version:
            result.format_version = out.format_version
        for q in out.quarantines:
            result.quarantines.append(
                _quarantine_row(source_id, generation, raw.start, raw.end, q.reason, q.safe_meta))
        for ordinal, draft in enumerate(out.events):
            try:
                payload, hits = _finalize_payload(draft.kind, draft.payload, redactor, ingest_cfg)
            except Exception as exc:  # noqa: BLE001
                result.quarantines.append(_quarantine_row(
                    source_id, generation, raw.start, raw.end, "unknown_format",
                    {"type": safe_name(type(exc).__name__)}))
                continue
            if payload is None:  # 検出が多いイベントは保存せず隔離（redaction_overflow 件数だけ）
                result.quarantines.append(_quarantine_row(
                    source_id, generation, raw.start, raw.end, "redaction_overflow",
                    {"kind": draft.kind, "hits": hits}))
                continue
            result.events.append(EventRow(
                event_id=make_event_id(source_id, generation, raw.start, raw.end, parser_version, ordinal),
                session_id=session_id, source_id=source_id, generation=generation,
                byte_start=raw.start, byte_end=raw.end, kind=draft.kind, occurred_at=draft.occurred_at,
                safe_payload=_dumps(payload), redaction_hits=hits,
                schema_version=EVENT_SCHEMA_VERSION, parser_version=parser_version,
            ))
    result.stats.update(adapter.end_batch())
    return result


def _finalize_payload(kind: str, payload: dict, redactor: Redactor, ingest_cfg: IngestDef) -> tuple[dict | None, int]:
    """秘匿化（保存前に必ず適用）→ 本文の切り詰め。検出が上限を超えたら (None, 検出数)。"""
    redacted, hits = redactor.redact_payload(_clean(payload), MAX_HITS_PER_EVENT)
    if hits > MAX_HITS_PER_EVENT:
        return None, hits
    if kind == "tool_call" and isinstance(redacted.get("args_summary"), str):
        redacted["args_summary"], _ = truncate_chars(redacted["args_summary"], ARGS_SUMMARY_MAX_CHARS)
    body_key = BODY_KEYS.get(kind)
    if body_key is not None:
        value = redacted.get(body_key)
        truncated = False
        if isinstance(value, str):
            redacted[body_key], truncated = truncate_bytes(value, ingest_cfg.max_body_bytes)
        redacted["truncated"] = truncated
    return redacted, hits


# --- 保存 ---------------------------------------------------------------------------------------

_EVENT_SQL = (
    "INSERT INTO events (event_id, session_id, source_id, generation, byte_start, byte_end, kind, occurred_at,"
    " safe_payload, redaction_hits, schema_version, parser_version)"
    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(event_id) DO NOTHING"
)
_QUARANTINE_SQL = (
    "INSERT INTO quarantine (item_key, source_id, generation, byte_start, byte_end, reason, safe_meta, created_at)"
    " VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(item_key) DO NOTHING"
)
_STATS_SQL = (
    "INSERT INTO ingest_stats (source_id, generation, parser_version, name, count) VALUES (?, ?, ?, ?, ?)"
    " ON CONFLICT(source_id, generation, parser_version, name) DO UPDATE SET count = count + excluded.count"
)


def insert_rows(
    conn: sqlite3.Connection, converted: Converted, *, source_id: str, generation: int, parser_version: str,
    add_stats: bool = True,
) -> tuple[int, int]:
    """events・quarantine・ingest_stats を保存する（呼出側のトランザクション内）。重複は無視する。

    戻り値は (追加した events の数, 追加した quarantine の数)。event_id・item_key 以外の制約違反は例外（全体を戻す）。
    """
    before = conn.total_changes
    conn.executemany(_EVENT_SQL, [
        (e.event_id, e.session_id, e.source_id, e.generation, e.byte_start, e.byte_end, e.kind, e.occurred_at,
         e.safe_payload, e.redaction_hits, e.schema_version, e.parser_version) for e in converted.events])
    inserted_events = conn.total_changes - before

    now = now_iso()
    before = conn.total_changes
    conn.executemany(_QUARANTINE_SQL, [
        (q.item_key, q.source_id, q.generation, q.byte_start, q.byte_end, q.reason, q.safe_meta, now)
        for q in converted.quarantines])
    inserted_quarantine = conn.total_changes - before

    if add_stats and converted.stats:
        conn.executemany(_STATS_SQL, [
            (source_id, generation, parser_version, name, count)
            for name, count in sorted(converted.stats.items()) if count > 0])
    return inserted_events, inserted_quarantine


# --- 取込 -----------------------------------------------------------------------------------------

@dataclass
class SourceReport:
    source_id: str
    status: str = "ok"            # ok / unchanged / stale / missing / no_progress / error
    generation: int | None = None
    new_generation: bool = False
    lines: int = 0
    events: int = 0
    quarantined: int = 0
    stats: int = 0
    bytes: int = 0
    error: str | None = None


@dataclass
class IngestReport:
    sources: list[SourceReport] = field(default_factory=list)

    @property
    def errors(self) -> int:
        return sum(1 for s in self.sources if s.status == "error")

    def total(self, name: str) -> int:
        return sum(getattr(s, name) for s in self.sources)

    def count_status(self, status: str) -> int:
        return sum(1 for s in self.sources if s.status == status)


def eligible_sources(conn: sqlite3.Connection, cfg: Config, source_id: str | None = None) -> list[sqlite3.Row]:
    """取込の対象：セッションに解決済みのソース（missing・rotated は表示用で判定に使わない §7.5）。"""
    kinds = cfg.enabled_kinds()
    if not kinds:
        return []
    marks = ",".join("?" for _ in kinds)
    sql = (
        "SELECT * FROM log_sources WHERE session_id IS NOT NULL"
        " AND availability NOT IN ('discovered', 'quarantined')"
        f" AND agent_kind IN ({marks})"
    )
    params: list[Any] = list(kinds)
    projects = cfg.project_ids()   # 設定から外した project のセッションは取り込まない（m-1）
    if not projects:
        return []
    sql += " AND session_id NOT IN (SELECT session_id FROM sessions WHERE project_id NOT IN (" + ",".join("?" for _ in projects) + "))"
    params.extend(projects)
    if source_id is not None:
        sql += " AND source_id = ?"
        params.append(source_id)
    return conn.execute(sql + " ORDER BY path", params).fetchall()


def run_ingest(
    conn: sqlite3.Connection, cfg: Config, redactor: Redactor, *,
    source_id: str | None = None, max_bytes: int | None = None,
) -> IngestReport:
    """対象のソースを順に取り込む。1 ソースの例外で他のソースを止めない（最後に report.errors で終了コード 1）。"""
    report = IngestReport()
    for src in eligible_sources(conn, cfg, source_id):
        try:
            report.sources.append(ingest_source(conn, cfg, redactor, src, max_bytes=max_bytes))
        except Exception as exc:  # noqa: BLE001 例外の種類名だけ残す（本文・パスは残さない）
            report.sources.append(SourceReport(source_id=src["source_id"], status="error", error=type(exc).__name__))
    return report


def ingest_source(
    conn: sqlite3.Connection, cfg: Config, redactor: Redactor, src: sqlite3.Row, *, max_bytes: int | None = None,
) -> SourceReport:
    source_id = src["source_id"]
    report = SourceReport(source_id=source_id)
    parser_version = parser_version_for(src["agent_kind"])
    try:
        fd = os.open(src["path"], os.O_RDONLY)
    except FileNotFoundError:
        with write_transaction(conn):
            conn.execute("UPDATE log_sources SET availability = 'missing' WHERE source_id = ? AND availability = 'active'",
                         (source_id,))
        report.status = "missing"
        return report
    try:
        st = os.fstat(fd)
        wm = latest_watermark(conn, source_id)
        reason = judge_generation(fd, st, wm)
        if reason is None:
            assert wm is not None
            if wm["parser_version"] != parser_version:  # 世代の parser_version が現行と異なる → run が先に再取込（§7.3）
                report.status = "stale"
                report.generation = wm["generation"]
                return report
            generation, offset = wm["generation"], wm["committed_offset"]
            if st.st_size == offset:  # サイズ・ino・head_hash が前回と同じ → 取込対象から除外（§7.1 の 6）
                _restore_active(conn, src)
                report.status, report.generation = "unchanged", generation
                return report
        else:
            generation = 1 if wm is None else wm["generation"] + 1
            offset = 0
            report.new_generation = True
        report.generation = generation

        limit = max_bytes if max_bytes is not None else cfg.ingest.max_read_bytes
        window = read_window(fd, offset, st.st_size, limit, cfg.ingest.max_line_bytes)
        stuck = not window.lines and st.st_size - offset >= limit   # 窓に完全な行が 1 行も入らない（--max-bytes が小さすぎる）
        if not window.lines and reason is None:  # 書きかけの行だけ（位置を進めない）
            _restore_active(conn, src)
            report.status = "no_progress" if stuck else "unchanged"
            return report

        converted = convert_lines(
            window.lines, adapter=get_adapter(src["agent_kind"]), source_id=source_id, session_id=src["session_id"],
            generation=generation, parser_version=parser_version, redactor=redactor, ingest_cfg=cfg.ingest)
        new_offset = window.end
        head_len = min(HEAD_MAX, new_offset)
        if offset == 0 and head_len <= len(window.data):  # 窓と同じバイトから算出（m-8）
            head = window.data[:head_len]
        else:  # 別に読み直す：読んだ後に差し替え・縮みが無いことを fstat で再検証する
            head = pread_full(fd, head_len, 0) if head_len else b""
            st2 = os.fstat(fd)
            if st2.st_ino != st.st_ino or st2.st_size < new_offset or len(head) < head_len:
                raise OSError("取込中にファイルが変わった")
        head_hash = sha256_hex(head)
        now = now_iso()

        with write_transaction(conn):  # 確定（BD-03）：すべて成功するか すべて戻す
            report.events, report.quarantined = insert_rows(
                conn, converted, source_id=source_id, generation=generation, parser_version=parser_version)
            conn.execute("UPDATE sessions SET last_seen_at = ? WHERE session_id = ?", (now, src["session_id"]))
            conn.execute(
                "UPDATE log_sources SET availability = 'active', format_version = COALESCE(?, format_version)"
                " WHERE source_id = ?", (converted.format_version, source_id))
            conn.execute(
                "INSERT INTO watermarks (source_id, generation, ino, dev, head_len, head_hash, committed_offset,"
                " parser_version, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(source_id, generation) DO UPDATE SET committed_offset = excluded.committed_offset,"
                " head_len = excluded.head_len, head_hash = excluded.head_hash,"
                " parser_version = excluded.parser_version, updated_at = excluded.updated_at",
                (source_id, generation, str(st.st_ino), str(st.st_dev), head_len, head_hash, new_offset,
                 parser_version, now))
        report.lines = len(window.lines)
        report.stats = sum(converted.stats.values())
        report.bytes = new_offset - offset
        if stuck:
            report.status = "no_progress"
        return report
    finally:
        os.close(fd)


def _restore_active(conn: sqlite3.Connection, src: sqlite3.Row) -> None:
    """ファイルが現れたら missing を active へ戻す（表示用の状態）。"""
    if src["availability"] == "missing":
        with write_transaction(conn):
            conn.execute("UPDATE log_sources SET availability = 'active' WHERE source_id = ?", (src["source_id"],))
