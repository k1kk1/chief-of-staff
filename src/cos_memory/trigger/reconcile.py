"""定期照合（C01 / F-01 詳細設計 §7.1・§7.5）：ログの発見・セッションと project の解決・隔離。

許可 project に解決できないソースは取り込まない（要件 D-03・BD-12）。
走査（ファイルの読み取り）は DB を書かずに行い DB の更新は最後の短い書き込みトランザクションにまとめる。
discover は cwd の抽出のため許可外のログも先頭から走査する（本文は保存しない 保存の対象は許可 project のみ §7.5）。
"""

from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from ..adapters import get_adapter
from ..adapters.base import Adapter
from ..config import Config
from ..ingest import read_window
from ..store.db import write_transaction
from .. import project_merge
from ..util import make_item_key, make_session_id, make_source_id, normalize_cwd, now_iso
from . import herdr

SCAN_WINDOW = 8 * 1024 * 1024


# --- 列挙 --------------------------------------------------------------------------------------

def list_source_files(cfg: Config) -> list[tuple[str, str]]:
    """sources.*.root 配下を globs の各パターンで列挙する（JSONL でないファイルは globs に一致しない）。"""
    found: set[tuple[str, str]] = set()
    for src in cfg.sources:
        if not src.enabled:
            continue
        root = Path(src.root)
        if not root.is_dir():
            continue
        for pattern in src.globs:
            for path in sorted(root.glob(pattern)):
                try:
                    if path.is_file():
                        found.add((src.agent_kind, str(path)))
                except OSError:
                    continue
    return sorted(found)


# --- 走査 --------------------------------------------------------------------------------------

@dataclass
class ScanTask:
    source_id: str
    kind: str
    path: str
    start: int = 0                  # 走査の開始位置（前回の byte_end・設定の projects が変わったときは 0）
    prior_records: int = 0
    prior_kinds: int = 0
    known_id: str | None = None     # 前回までに見つけたネイティブのセッション ID


@dataclass
class ScanResult:
    source_id: str
    outcome: str                    # resolved / unresolved / no_id
    native_id: str | None = None
    session_id: str | None = None
    project_id: str | None = None
    cwd: str | None = None
    session_exists: bool = False
    format_version: str | None = None
    records: int = 0                # 走査したレコード数（累計）
    cwd_kinds: int = 0              # cwd の種類数（再開したときは走査ごとの種類数の合計）
    end: int = 0                    # 走査した位置（完全な行の末尾）


LookupSession = Callable[[str, str], "sqlite3.Row | None"]


def session_lookup(conn: sqlite3.Connection) -> LookupSession:
    def lookup(agent_kind: str, native_id: str):
        return conn.execute(
            "SELECT session_id, project_id, cwd FROM sessions WHERE agent_kind = ? AND native_session_id = ?",
            (agent_kind, native_id)).fetchone()
    return lookup


def current_project_id(cfg: Config, session: "sqlite3.Row | dict") -> str | None:
    """セッションが現設定で属する project の id（cwd を現設定で再解決する）。許可外なら None（m-2）。

    cwd が無いセッションは 保存済みの project_id が現設定に残っているときだけ その id。
    """
    cwd = session["cwd"]
    if cwd:
        resolved = cfg.resolve_project(cwd)
        return resolved[0].id if resolved else None
    stored = session["project_id"]
    if stored in cfg.project_ids() or (cfg.access == "full" and stored.startswith("log-")):
        return stored
    return None


def _reject_constant(name: str):
    raise ValueError(name)


def scan_source(cfg: Config, adapter: Adapter, task: ScanTask, lookup: LookupSession) -> ScanResult | None:
    """ソースを先頭（または前回の位置）から走査して セッションと project を決める（§7.1 の 3）。

    ネイティブのセッション ID：最初に値を持つレコードの値 無ければファイル名の UUID。
    project：cwd を持つレコードの cwd を順に projects.paths と照合し 最初に解決できた cwd で確定する（DD-05）。
    同じネイティブ ID のセッションが既にあるときは その project を維持する。ファイルを開けなければ None。
    """
    try:
        fd = os.open(task.path, os.O_RDONLY)
    except OSError:
        return None
    try:
        size = os.fstat(fd).st_size
        start, prior_records, prior_kinds, native_id = task.start, task.prior_records, task.prior_kinds, task.known_id
        if start > size:  # 縮んだ（作り直された）→ 先頭から
            start, prior_records, prior_kinds, native_id = 0, 0, 0, None
        existing = lookup(task.kind, native_id) if native_id else None
        project = None
        project_cwd: str | None = None
        records = 0
        cwds: set[str] = set()
        version: str | None = None
        pos = start
        done = False
        while not done:
            window = read_window(fd, pos, size, SCAN_WINDOW, cfg.ingest.max_line_bytes)
            if window.end == pos:
                break
            for raw in window.lines:
                pos = raw.end
                if raw.data is None:
                    continue
                try:
                    record = json.loads(raw.data.decode("utf-8"), parse_constant=_reject_constant)
                except (UnicodeDecodeError, ValueError, RecursionError):
                    continue  # 解析できない行は飛ばす
                if not isinstance(record, dict):
                    continue
                records += 1
                try:
                    info = adapter.scan_record(record)
                except Exception:  # noqa: BLE001 毒入りの1レコードは飛ばす（m-3）
                    continue
                if version is None and info.version:
                    version = info.version
                if native_id is None and info.native_id:
                    native_id = info.native_id
                    existing = lookup(task.kind, native_id)
                norm = normalize_cwd(info.cwd) if info.cwd else None
                if norm:
                    cwds.add(norm)
                    if project is None:
                        resolved = cfg.resolve_project(info.cwd)
                        if resolved:
                            project, project_cwd = resolved
                if native_id is not None and (project is not None or existing is not None):
                    done = True
                    break
        if native_id is None:  # どのレコードにも ID が無い → ファイル名の UUID（サブエージェントは親ディレクトリ名）
            native_id = adapter.fallback_session_id(task.path)
            existing = lookup(task.kind, native_id) if native_id else None
    finally:
        os.close(fd)

    result = ScanResult(
        source_id=task.source_id, outcome="unresolved", native_id=native_id, format_version=version,
        records=prior_records + records, cwd_kinds=prior_kinds + len(cwds), end=pos,
    )
    if project is None and not cwds and prior_kinds == 0 and native_id is not None and existing is None:
        project = cfg.log_project(task.kind, native_id)   # cwd が無い → ログの安定 ID ごとの project（full のみ）
    if existing is not None:
        current = current_project_id(cfg, existing)   # 既存セッションの cwd を現設定で再解決する（m-2）
        if current is not None:  # 同じネイティブ ID のセッションが既にある → 現設定で属する project
            result.outcome = "resolved"
            result.session_id, result.project_id = existing["session_id"], current
            result.cwd, result.session_exists = existing["cwd"], True
        # 許可 project から外れている → 解決できないソースとして隔離
    elif project is not None:
        if native_id is None:
            result.outcome = "no_id"  # どちらも取れなければ quarantine（unknown_format）
        else:
            result.outcome = "resolved"
            result.session_id = make_session_id(task.kind, native_id)
            result.project_id, result.cwd = project.id, project_cwd
    return result


# --- discover ---------------------------------------------------------------------------------

@dataclass
class DiscoverReport:
    found: int = 0
    new: int = 0
    resolved: int = 0
    unresolved: int = 0       # この回に解決できなかった（隔離中）ソース
    cwd_missing: int = 0      # cwd が無く project を推測できなかったソース
    merged: int = 0           # 後から登録した project へまとめ直した会話
    no_id: int = 0
    reverted: int = 0         # 設定から project を外したため unresolved_project へ戻したソース
    missing: int = 0
    restored: int = 0
    herdr: str = "off"        # off / ok / unavailable
    herdr_changed: int = 0
    errors: int = 0


def _meta_get(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def discover(
    conn: sqlite3.Connection, cfg: Config, *, herdr_runner: Callable[[str], str] | None = None,
) -> DiscoverReport:
    report = DiscoverReport()
    now = now_iso()

    # ---- A. 読み取り（DB は書かない）----
    listing = list_source_files(cfg)
    report.found = len(listing)
    rows_by_path = {r["path"]: r for r in conn.execute("SELECT * FROM log_sources")}
    unresolved_rows = {
        r["source_id"]: r for r in conn.execute(
            "SELECT * FROM quarantine WHERE reason = 'unresolved_project' AND resolved_at IS NULL")}
    session_rows = conn.execute("SELECT session_id, project_id, cwd FROM sessions").fetchall()
    desired = {r["session_id"]: current_project_id(cfg, r) for r in session_rows}
    reassign = {r["session_id"]: desired[r["session_id"]] for r in session_rows
                if desired[r["session_id"]] is not None and desired[r["session_id"]] != r["project_id"]}
    reset = _meta_get(conn, "projects_hash") != cfg.projects_hash()  # 設定の projects が変わった → 先頭から

    new_sources: list[tuple[str, str, str]] = []
    tasks: list[ScanTask] = []
    reverted_ids: set[str] = set()
    listed = set()
    for kind, path in listing:
        listed.add(path)
        source_id = make_source_id(kind, path)
        row = rows_by_path.get(path)
        if row is None:
            new_sources.append((source_id, kind, path))
            tasks.append(ScanTask(source_id, kind, path))
        elif row["availability"] == "discovered":
            tasks.append(ScanTask(source_id, kind, path))
        elif row["availability"] == "quarantined":
            quarantine = unresolved_rows.get(source_id)
            if quarantine is None:
                continue  # unresolved_project 以外の隔離（ID が取れない）は discover の再評価の対象外
            task = ScanTask(source_id, kind, path)
            if not reset:  # 走査の位置を byte_end に残し 前回より後ろだけを走査する
                meta = _load_meta(quarantine["safe_meta"])
                task.start = quarantine["byte_end"] or 0
                task.prior_records = _int(meta.get("records"))
                task.prior_kinds = _int(meta.get("cwd_kinds"))
                task.known_id = meta.get("native_session_id") if isinstance(meta.get("native_session_id"), str) else None
            tasks.append(task)
        elif row["session_id"] in desired and desired[row["session_id"]] is None:
            # 設定から project を外した → 次の discover で unresolved_project へ戻し 取込を止める（§7.5）
            reverted_ids.add(source_id)
            tasks.append(ScanTask(source_id, kind, path))

    results: list[ScanResult] = []
    lookup = session_lookup(conn)
    for task in tasks:
        try:
            result = scan_source(cfg, get_adapter(task.kind), task, lookup)
        except Exception:  # noqa: BLE001 1 ソースの失敗で他を止めない（m-3）
            result = None
        if result is None:
            report.errors += 1
            continue
        results.append(result)

    enabled = cfg.enabled_kinds()
    gone = [r for r in rows_by_path.values()
            if r["agent_kind"] in enabled and r["path"] not in listed
            and r["availability"] == "active" and not os.path.exists(r["path"])]
    back = [r for r in rows_by_path.values() if r["path"] in listed and r["availability"] == "missing"]

    panes = None
    if cfg.herdr.enabled:
        panes = herdr.list_panes(cfg.herdr.command, herdr_runner)
        report.herdr = "ok" if panes is not None else "unavailable"

    # ---- B. 書き込み（短いトランザクション）----
    with write_transaction(conn):
        sync_projects(conn, cfg, now)
        if cfg.access == "full":
            dynamic = {r.project_id: r.cwd for r in results if r.outcome == "resolved" and r.project_id
                       and not any(p.id == r.project_id for p in cfg.projects)}
            for project_id, cwd in dynamic.items():
                root = cfg.resolve_project(cwd)[0].paths[0] if cwd else None
                paths_json = json.dumps([root] if root else [])
                prior = conn.execute("SELECT paths_json FROM projects WHERE project_id=?", (project_id,)).fetchone()
                if prior is not None and prior["paths_json"] != paths_json:
                    report.errors += 1
                    for result in results:
                        if result.project_id == project_id:
                            result.outcome = "unresolved"
                            result.project_id = None
                            result.session_id = None
                    continue
                conn.execute(
                    "INSERT INTO projects (project_id, paths_json, scope, created_at) VALUES (?, ?, 'project', ?)"
                    " ON CONFLICT(project_id) DO UPDATE SET paths_json=excluded.paths_json",
                    (project_id, paths_json, now))
        moved = {r["session_id"]: r["project_id"] for r in session_rows if r["session_id"] in reassign}
        for session_id, project_id in reassign.items():   # 同じ cwd を許可する別 id へ付け替え（m-2）
            conn.execute("UPDATE sessions SET project_id = ? WHERE session_id = ?", (project_id, session_id))
        report.merged += project_merge.absorb_moved(conn, cfg, moved, reassign)
        for source_id, kind, path in new_sources:
            conn.execute(
                "INSERT OR IGNORE INTO log_sources (source_id, agent_kind, path, availability)"
                " VALUES (?, ?, ?, 'discovered')", (source_id, kind, path))
        report.new = len(new_sources)
        apply_results(conn, results, now, report, reverted_ids)
        for row in gone:
            conn.execute("UPDATE log_sources SET availability = 'missing' WHERE source_id = ?", (row["source_id"],))
        report.missing = len(gone)
        for row in back:
            conn.execute("UPDATE log_sources SET availability = ? WHERE source_id = ?",
                         ("active" if row["session_id"] else "discovered", row["source_id"]))
        report.restored = len(back)
        if not report.errors:  # 走査エラーがある回は更新しない（次回も先頭から再評価する m-4）
            conn.execute(
                "INSERT INTO meta (key, value) VALUES ('projects_hash', ?)"
                " ON CONFLICT(key) DO UPDATE SET value = excluded.value", (cfg.projects_hash(),))
        if panes is not None:
            report.herdr_changed = herdr.apply_panes(conn, panes)
    return report


def sync_projects(conn: sqlite3.Connection, cfg: Config, now: str) -> None:
    """設定の projects を projects 表へ反映する（呼出側のトランザクション内）。設定から外した project の行は削除しない（§7.5）。"""
    for project in cfg.projects:
        conn.execute(
            "INSERT INTO projects (project_id, paths_json, scope, created_at) VALUES (?, ?, ?, ?)"
            " ON CONFLICT(project_id) DO UPDATE SET paths_json = excluded.paths_json, scope = excluded.scope",
            (project.id, json.dumps(list(project.paths), ensure_ascii=False), project.scope, now))


def apply_results(
    conn: sqlite3.Connection, results: list[ScanResult], now: str, report: DiscoverReport | None = None,
    reverted_ids: frozenset[str] | set[str] = frozenset(),
) -> None:
    """走査の結果を DB へ反映する（呼出側のトランザクション内）。"""
    for r in results:
        if r.outcome == "resolved":
            if r.session_exists:
                conn.execute("UPDATE sessions SET last_seen_at = ?, project_id = ? WHERE session_id = ?",
                             (now, r.project_id, r.session_id))
            else:
                kind = conn.execute("SELECT agent_kind FROM log_sources WHERE source_id = ?", (r.source_id,)).fetchone()
                conn.execute(
                    "INSERT INTO sessions (session_id, agent_kind, native_session_id, project_id, cwd, status,"
                    " first_seen_at, last_seen_at) VALUES (?, ?, ?, ?, ?, 'active', ?, ?)"
                    " ON CONFLICT(session_id) DO UPDATE SET last_seen_at = excluded.last_seen_at",
                    (r.session_id, kind["agent_kind"], r.native_id, r.project_id, r.cwd, now, now))
            conn.execute(
                "UPDATE log_sources SET session_id = ?, availability = 'active',"
                " format_version = COALESCE(?, format_version) WHERE source_id = ?",
                (r.session_id, r.format_version, r.source_id))
            # 解消の記録：対応する quarantine（ソース単位）に resolved_at を設定（status は未解消だけを数える §7.5）
            conn.execute(
                "UPDATE quarantine SET resolved_at = ? WHERE source_id = ? AND byte_start IS NULL AND resolved_at IS NULL",
                (now, r.source_id))
            if report:
                report.resolved += 1
        else:
            reason, meta = (
                ("unresolved_project",
                 {"records": r.records, "cwd_kinds": r.cwd_kinds, "native_session_id": r.native_id})
                if r.outcome == "unresolved"
                else ("unknown_format", {"type": "session", "missing": ["native_session_id"]})
            )
            conn.execute("UPDATE log_sources SET availability = 'quarantined', session_id = NULL WHERE source_id = ?",
                         (r.source_id,))
            conn.execute(
                "INSERT INTO quarantine (item_key, source_id, generation, byte_start, byte_end, reason, safe_meta,"
                " created_at) VALUES (?, ?, NULL, NULL, ?, ?, ?, ?)"
                " ON CONFLICT(item_key) DO UPDATE SET byte_end = excluded.byte_end, safe_meta = excluded.safe_meta,"
                " resolved_at = NULL",
                (make_item_key(r.source_id, None, None, None, reason), r.source_id, r.end, reason,
                 json.dumps(meta, ensure_ascii=False, sort_keys=True, separators=(",", ":")), now))
            if report:
                if r.outcome == "no_id":
                    report.no_id += 1
                else:
                    report.unresolved += 1
                    if r.cwd_kinds == 0 and report:
                        report.cwd_missing += 1
                    if r.source_id in reverted_ids:
                        report.reverted += 1


def _load_meta(text: str | None) -> dict:
    try:
        data = json.loads(text) if text else {}
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _int(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0
