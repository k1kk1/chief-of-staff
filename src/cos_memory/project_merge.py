"""フルアクセスで分かれた project の会話と知識を 後から登録した project へまとめ直す。

消すデータは無い。付け替えるのは sessions・digests の project_id と 知識の scope だけで 元の project 行は残す。
知識の scope は 元の project にセッションが残っていないときだけ動かす（別の project の会話が混ざるのを防ぐ）。
"""
from __future__ import annotations

import sqlite3

from .config import Config


class MergeError(ValueError):
    pass


def _move_scope(conn: sqlite3.Connection, old: str, new: str) -> int:
    moved = 0
    for table in ("memory_entries", "skills", "knowledge_proposals"):
        moved += conn.execute(f"UPDATE {table} SET scope = ? WHERE scope = ?", (new, old)).rowcount
    conn.execute("DELETE FROM projections WHERE project_id = ?", (old,))
    if moved:
        revision = conn.execute("SELECT COALESCE(MAX(approval_id),0) FROM approvals").fetchone()[0]
        conn.execute(
            "INSERT OR REPLACE INTO projections(target_id,project_id,agent_kind,knowledge_revision,content_hash,state,applied_at)"
            " VALUES(?,?,?,?,?,'planned',NULL)", (new + "|all", new, "all", revision, ""))
    return moved


def _absorb(conn: sqlite3.Connection, old: str, new: str, session_ids: list[str]) -> None:
    conn.executemany("UPDATE digests SET project_id = ? WHERE session_id = ? AND project_id = ?",
                     [(new, sid, old) for sid in session_ids])
    if conn.execute("SELECT 1 FROM sessions WHERE project_id = ? LIMIT 1", (old,)).fetchone() is None:
        conn.execute("UPDATE digests SET project_id = ? WHERE project_id = ?", (new, old))
        _move_scope(conn, old, new)


def absorb_moved(conn: sqlite3.Connection, cfg: Config, before: dict[str, str], after: dict[str, str]) -> int:
    """discover が付け替えたセッション（before=元の project, after=先）のうち 未登録 project から登録 project への分を統合する。

    付け替え済みのセッションを数えて返す。呼出側のトランザクション内で使う。
    """
    registered = set(cfg.project_ids())
    groups: dict[tuple[str, str], list[str]] = {}
    for session_id, old in before.items():
        new = after.get(session_id)
        if new in registered and old not in registered:
            groups.setdefault((old, new), []).append(session_id)
    for (old, new), session_ids in groups.items():
        _absorb(conn, old, new, session_ids)
    return sum(len(v) for v in groups.values())


def merge_log_project(conn: sqlite3.Connection, cfg: Config, source: str, target: str) -> int:
    """cwd が無いログごとの project（log-…）を 登録 project へまとめる。付け替えたセッション数を返す。"""
    if target not in cfg.project_ids():
        raise MergeError(f"統合先が登録 project ではない: {target}")
    if not source.startswith("log-") or source in cfg.project_ids():
        raise MergeError("統合元は未登録の log- project だけ指定できる")
    if conn.execute("SELECT 1 FROM projects WHERE project_id = ?", (source,)).fetchone() is None:
        raise MergeError(f"統合元の project が見つからない: {source}")
    rows = conn.execute("SELECT session_id FROM sessions WHERE project_id = ?", (source,)).fetchall()
    ids = [r["session_id"] for r in rows]
    conn.execute("UPDATE sessions SET project_id = ? WHERE project_id = ?", (target, source))
    _absorb(conn, source, target, ids)
    return len(ids)
