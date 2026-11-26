"""再処理（replay 詳細設計 §7.4・§7.5）：生ログから取込を見直す。

既存の events は変更も削除もしない（不変）。位置（committed_offset）と世代は進めない（新しい追記は ingest の役割）。
  1. 隔離項目の再評価：quarantine のうち resolved_at が NULL のものを 現行のパーサと設定で再評価する
  2. 再取込：watermarks.parser_version が現行と異なる世代だけ 先頭から committed_offset までを現行のパーサで再処理する
     （event_id に parser_version が入るため 旧い events は残る）1 世代を 1 トランザクションで処理する
"""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass

from .adapters import get_adapter, parser_version_for
from .config import Config
from .ingest import (
    RawLine, convert_lines, eligible_sources, insert_rows, judge_generation, latest_watermark, pread_full, read_window,
)
from .normalize.redact import Redactor
from .store.db import write_transaction
from .trigger import reconcile
from .util import now_iso


class SourceNotFound(LookupError):
    """指定の source_id が log_sources に無い。"""


@dataclass
class ReplayReport:
    quarantine_checked: int = 0      # 再評価した未解消の隔離項目
    quarantine_resolved: int = 0     # 解消できた隔離項目
    sources_resolved: int = 0        # unresolved_project を解決して active にしたソース
    generations_reingested: int = 0
    generations_skipped: int = 0     # 生ログが現存しない世代（旧世代・作り直されたファイル）
    events_added: int = 0

    def merge(self, other: "ReplayReport") -> None:
        for name in self.__dataclass_fields__:
            setattr(self, name, getattr(self, name) + getattr(other, name))


def replay_source(
    conn: sqlite3.Connection, cfg: Config, redactor: Redactor, source_id: str, from_generation: int | None = None,
) -> ReplayReport:
    src = conn.execute("SELECT * FROM log_sources WHERE source_id = ?", (source_id,)).fetchone()
    if src is None:
        raise SourceNotFound(source_id)
    report = ReplayReport()
    _reevaluate_quarantine(conn, cfg, redactor, src, from_generation, report)
    src = conn.execute("SELECT * FROM log_sources WHERE source_id = ?", (source_id,)).fetchone()
    _reingest_source(conn, cfg, redactor, src, from_generation, report)
    return report


def reingest_stale(conn: sqlite3.Connection, cfg: Config, redactor: Redactor) -> ReplayReport:
    """run が ingest の前に行う再取込（2）：parser_version が現行と異なる世代をもつ全ソース。"""
    report = ReplayReport()
    for src in eligible_sources(conn, cfg):
        _reingest_source(conn, cfg, redactor, src, None, report)
    return report


# --- 1. 隔離項目の再評価 -----------------------------------------------------------------------

def _reevaluate_quarantine(
    conn: sqlite3.Connection, cfg: Config, redactor: Redactor, src: sqlite3.Row,
    from_generation: int | None, report: ReplayReport,
) -> None:
    source_id = src["source_id"]
    rows = conn.execute(
        "SELECT * FROM quarantine WHERE source_id = ? AND resolved_at IS NULL ORDER BY item_id", (source_id,)).fetchall()
    if not rows:
        return
    report.quarantine_checked += len(rows)

    # ソース単位の隔離（unresolved_project・ID が取れない）：discover と同じ判定
    if any(r["byte_start"] is None for r in rows):
        result = reconcile.scan_source(
            cfg, get_adapter(src["agent_kind"]), reconcile.ScanTask(source_id, src["agent_kind"], src["path"]),
            reconcile.session_lookup(conn))
        if result is not None:
            with write_transaction(conn):
                now = now_iso()
                reconcile.sync_projects(conn, cfg, now)      # 設定へ足した project が sessions の外部キーになる
                reconcile.apply_results(conn, [result], now)
            if result.outcome == "resolved":
                report.sources_resolved += 1
                report.quarantine_resolved += sum(1 for r in rows if r["byte_start"] is None)

    # バイト範囲をもつ隔離：該当するバイト範囲を再読して変換する
    ranged = [r for r in rows if r["byte_start"] is not None
              and (from_generation is None or (r["generation"] or 0) >= from_generation)]
    src = conn.execute("SELECT * FROM log_sources WHERE source_id = ?", (source_id,)).fetchone()
    if not ranged or src["session_id"] is None:
        return
    wm = latest_watermark(conn, source_id)
    if wm is None:
        return
    try:
        fd = os.open(src["path"], os.O_RDONLY)
    except OSError:
        return
    try:
        if judge_generation(fd, os.fstat(fd), wm) is not None:
            return  # 生ログが別の世代になっている
        parser_version = parser_version_for(src["agent_kind"])
        for row in ranged:
            if row["generation"] != wm["generation"] or row["byte_end"] > wm["committed_offset"]:
                continue
            data = pread_full(fd, row["byte_end"] - row["byte_start"], row["byte_start"])
            body = data[:-1] if data.endswith(b"\n") else data
            size = len(body)
            raw = RawLine(row["byte_start"], row["byte_end"],
                          None if size > cfg.ingest.max_line_bytes else body, size)
            converted = convert_lines(
                [raw], adapter=get_adapter(src["agent_kind"]), source_id=source_id, session_id=src["session_id"],
                generation=row["generation"], parser_version=parser_version, redactor=redactor, ingest_cfg=cfg.ingest)
            if any(q.item_key == row["item_key"] for q in converted.quarantines):
                continue  # 同じ理由で変換できない → 未解消のまま
            with write_transaction(conn):
                # 再取込が続く世代は 2 で件数を数え直すため ここでは件数を足さない
                added, _ = insert_rows(
                    conn, converted, source_id=source_id, generation=row["generation"], parser_version=parser_version,
                    add_stats=wm["parser_version"] == parser_version)
                conn.execute("UPDATE quarantine SET resolved_at = ? WHERE item_id = ?", (now_iso(), row["item_id"]))
            report.events_added += added
            report.quarantine_resolved += 1
    finally:
        os.close(fd)


# --- 2. 再取込 ----------------------------------------------------------------------------------

def _reingest_source(
    conn: sqlite3.Connection, cfg: Config, redactor: Redactor, src: sqlite3.Row,
    from_generation: int | None, report: ReplayReport,
) -> None:
    if src["session_id"] is None:
        return  # 解決前のソースは再取込の対象外
    source_id = src["source_id"]
    parser_version = parser_version_for(src["agent_kind"])
    stale = conn.execute(
        "SELECT * FROM watermarks WHERE source_id = ? AND parser_version != ? AND generation >= ? ORDER BY generation",
        (source_id, parser_version, from_generation or 0)).fetchall()
    if not stale:
        return
    latest = latest_watermark(conn, source_id)
    try:
        fd = os.open(src["path"], os.O_RDONLY)
    except OSError:
        report.generations_skipped += len(stale)
        return
    try:
        st = os.fstat(fd)
        for wm in stale:
            # ファイルに残っているのは最新の世代だけ。旧世代・作り直されたファイルの生ログは再処理できない
            if latest is None or wm["generation"] != latest["generation"] or judge_generation(fd, st, wm) is not None:
                report.generations_skipped += 1
                continue
            report.events_added += _reingest_generation(conn, cfg, redactor, src, wm, fd, parser_version)
            report.generations_reingested += 1
    finally:
        os.close(fd)


def _reingest_generation(
    conn: sqlite3.Connection, cfg: Config, redactor: Redactor, src: sqlite3.Row, wm: sqlite3.Row, fd: int,
    parser_version: str,
) -> int:
    """1 世代を 1 トランザクションで再処理する（中断時は全体が戻り ingest_stats の二重加算を防ぐ §7.5）。"""
    source_id, generation = src["source_id"], wm["generation"]
    committed = wm["committed_offset"]
    produced: set[str] = set()
    added = 0
    with write_transaction(conn):
        old_open = conn.execute(
            "SELECT item_id, item_key FROM quarantine WHERE source_id = ? AND generation = ?"
            " AND byte_start IS NOT NULL AND resolved_at IS NULL", (source_id, generation)).fetchall()
        conn.execute("DELETE FROM ingest_stats WHERE source_id = ? AND generation = ? AND parser_version = ?",
                     (source_id, generation, parser_version))
        offset = 0
        while offset < committed:
            window = read_window(fd, offset, committed, cfg.ingest.max_read_bytes, cfg.ingest.max_line_bytes)
            if window.end <= offset:
                raise RuntimeError("再取込が進まない")  # 確定済みの範囲は完全な行だけのため通常は起きない
            converted = convert_lines(
                window.lines, adapter=get_adapter(src["agent_kind"]), source_id=source_id,
                session_id=src["session_id"], generation=generation, parser_version=parser_version,
                redactor=redactor, ingest_cfg=cfg.ingest)
            inserted, _ = insert_rows(
                conn, converted, source_id=source_id, generation=generation, parser_version=parser_version)
            added += inserted
            produced.update(q.item_key for q in converted.quarantines)
            offset = window.end
        now = now_iso()
        for item in old_open:  # 現行のパーサでは同じ理由で隔離されなくなった項目は解消
            if item["item_key"] not in produced:
                conn.execute("UPDATE quarantine SET resolved_at = ? WHERE item_id = ?", (now, item["item_id"]))
        conn.execute(
            "UPDATE watermarks SET parser_version = ?, updated_at = ? WHERE source_id = ? AND generation = ?",
            (parser_version, now, source_id, generation))
    return added
