"""status と実行ログ（C10 詳細設計 §12）。本文は表示しない（ID・件数・時刻だけ）。

P1 で表示する項目（§12.1）
- ソースの件数（状態別）・隔離中のソース数（unresolved_project）
- セッション数（project 別）・イベント数（kind 別 現行の parser_version だけ §7.5）
- 最終取込時刻・未処理バイト数（ファイルサイズと committed_offset の差の合計）
- 隔離件数（理由別 未解消のみ）・保存しなかった件数（ingest_stats の種別別）
- parser_version が現行と異なる世代の数（再取込が要るもの）
"""

from __future__ import annotations

import os
import sqlite3
from collections import Counter
from datetime import datetime
from pathlib import Path

from .adapters import ADAPTERS, parser_version_for
from .config import Config, Paths
from .ingest import judge_generation, latest_watermark


class UnknownProject(LookupError):
    """--project に指定された ID が設定に無い。"""


def collect_status(conn: sqlite3.Connection, cfg: Config, project_id: str | None = None) -> dict:
    if project_id is not None and project_id not in cfg.project_ids():
        raise UnknownProject(project_id)
    versions = {kind: parser_version_for(kind) for kind in ADAPTERS}
    scoped = project_id is not None
    scope_sql = " AND s.project_id = ?" if scoped else ""
    scope_args: tuple = (project_id,) if scoped else ()

    # ソース（project 指定のときは解決済みのソースだけ）
    if scoped:
        source_rows = conn.execute(
            "SELECT ls.* FROM log_sources ls JOIN sessions s ON s.session_id = ls.session_id WHERE s.project_id = ?",
            (project_id,)).fetchall()
    else:
        source_rows = conn.execute("SELECT * FROM log_sources").fetchall()
    sources = Counter(r["availability"] for r in source_rows)
    unresolved_sources = None
    if not scoped:
        unresolved_sources = conn.execute(
            "SELECT COUNT(DISTINCT source_id) AS n FROM quarantine"
            " WHERE reason = 'unresolved_project' AND resolved_at IS NULL").fetchone()["n"]

    sessions = Counter()
    for r in conn.execute(
            "SELECT s.project_id AS p, COUNT(*) AS n FROM sessions s WHERE 1 = 1" + scope_sql + " GROUP BY s.project_id",
            scope_args):
        sessions[r["p"]] = r["n"]

    version_filter = " OR ".join("(s.agent_kind = ? AND e.parser_version = ?)" for _ in versions)
    version_args: list = [x for kind, v in versions.items() for x in (kind, v)]
    events = Counter()
    for r in conn.execute(
            "SELECT e.kind AS k, COUNT(*) AS n FROM events e JOIN sessions s ON s.session_id = e.session_id"
            f" WHERE ({version_filter}){scope_sql} GROUP BY e.kind", (*version_args, *scope_args)):
        events[r["k"]] = r["n"]

    stats_filter = " OR ".join("(ls.agent_kind = ? AND i.parser_version = ?)" for _ in versions)
    stats = Counter()
    stats_join = " JOIN sessions s ON s.session_id = ls.session_id" if scoped else ""
    for r in conn.execute(
            "SELECT i.name AS name, SUM(i.count) AS n FROM ingest_stats i JOIN log_sources ls ON ls.source_id = i.source_id"
            f"{stats_join} WHERE ({stats_filter}){scope_sql} GROUP BY i.name", (*version_args, *scope_args)):
        stats[r["name"]] = r["n"]

    quarantine = Counter()
    quarantine_join = (" JOIN log_sources ls ON ls.source_id = q.source_id"
                       " JOIN sessions s ON s.session_id = ls.session_id") if scoped else ""
    for r in conn.execute(
            f"SELECT q.reason AS reason, COUNT(*) AS n FROM quarantine q{quarantine_join}"
            f" WHERE q.resolved_at IS NULL{scope_sql} GROUP BY q.reason", scope_args):
        quarantine[r["reason"]] = r["n"]

    last_ingest = conn.execute(
        "SELECT MAX(w.updated_at) AS t FROM watermarks w"
        + (" JOIN log_sources ls ON ls.source_id = w.source_id JOIN sessions s ON s.session_id = ls.session_id"
           " WHERE s.project_id = ?" if scoped else ""), scope_args).fetchone()["t"]

    pending = 0
    stale = 0
    for src in source_rows:
        if src["session_id"] is None or src["availability"] in ("discovered", "quarantined"):
            continue
        wm = latest_watermark(conn, src["source_id"])
        if wm is not None and wm["parser_version"] != versions.get(src["agent_kind"]):
            stale += 1
        pending += _pending_bytes(src["path"], wm)

    return {
        "project": project_id,
        "sources": dict(sources),
        "sources_unresolved_project": unresolved_sources,
        "sessions": dict(sessions),
        "events": dict(events),
        "last_ingest_at": last_ingest,
        "pending_bytes": pending,
        "quarantine": dict(quarantine),
        "ingest_stats": dict(stats),
        "stale_generations": stale,
    }


def _pending_bytes(path: str, wm: sqlite3.Row | None) -> int:
    """ファイルサイズと committed_offset の差（世代が変わっていれば先頭から読むためファイルサイズ全体）。"""
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return 0
    try:
        st = os.fstat(fd)
        if wm is None or judge_generation(fd, st, wm) is not None:
            return st.st_size
        return max(0, st.st_size - wm["committed_offset"])
    finally:
        os.close(fd)


def _pairs(counter: dict) -> str:
    return " ".join(f"{k}={v}" for k, v in sorted(counter.items()))


def _line(label: str, total: int | str, detail: dict | None = None) -> str:
    text = f"{label}: {total}"
    if detail:
        text += f"（{_pairs(detail)}）"
    return text


def render_status(data: dict) -> str:
    lines = ["Chief of Staff status" + (f"（project={data['project']}）" if data["project"] else "")]
    lines.append(_line("ソース", sum(data["sources"].values()), data["sources"]))
    if data["sources_unresolved_project"] is not None:
        lines.append(_line("隔離中のソース（unresolved_project）", data["sources_unresolved_project"]))
    lines.append(_line("セッション", sum(data["sessions"].values()), data["sessions"]))
    lines.append(_line("イベント", sum(data["events"].values()), data["events"]))
    lines.append(_line("最終取込時刻", data["last_ingest_at"] or "なし"))
    lines.append(_line("未処理バイト数", data["pending_bytes"]))
    lines.append(_line("隔離（未解消）", sum(data["quarantine"].values()), data["quarantine"]))
    lines.append(_line("保存しなかった件数", sum(data["ingest_stats"].values()), data["ingest_stats"]))
    lines.append(_line("再取込が要る世代（parser_version が現行と異なる）", data["stale_generations"]))
    return "\n".join(lines)


# --- 実行ログ（§12.2：ID と件数だけ 本文とフルパスは残さない）---------------------------------------

def write_run_log(paths: Paths, timezone_name: str, command: str, fields: dict, exit_code: int) -> None:
    """logs/<日付>.log へ 1 行追記する。失敗してもコマンドは失敗させない。"""
    try:
        try:
            from zoneinfo import ZoneInfo
            now = datetime.now(ZoneInfo(timezone_name))
        except Exception:  # noqa: BLE001 tzdata が無い環境
            now = datetime.now().astimezone()
        paths.logs.mkdir(parents=True, exist_ok=True)
        detail = " ".join(f"{k}={v}" for k, v in fields.items())
        line = f"{now.isoformat(timespec='seconds')} command={command} exit={exit_code} {detail}".rstrip()
        with open(Path(paths.logs) / f"{now.strftime('%Y-%m-%d')}.log", "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass
