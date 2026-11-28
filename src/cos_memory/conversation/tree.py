"""木のノードの生成（モデルを使わない部分 CT-DD-03）：葉の verbatim・親の concat・ct_work への登録・project の集合。"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass

from .schema import CONV_ID

RULE_VERSION = "v1"     # project の判定規則の版（決定的）
OVERFLOW_LINE = "（秘匿化の検出が多く本文を省略）"
GONE_LINE = "（元の発言なし）"
CHANGED_LINE = "（元の発言が変わった）"
PENDING_LABEL = "未要約"
_NEWLINES = re.compile(r"\r\n|\r|\n")


def normalize_line(text: str) -> str:
    """改行（CRLF・CR・LF）を空白へ置き換える（保存時に1回）。"""
    return _NEWLINES.sub(" ", text)


def byte_len(text: str) -> int:
    return len(text.encode("utf-8", "surrogatepass"))


def truncate_bytes(text: str, limit: int) -> str:
    """UTF-8 で limit バイト以下になるよう 文字の途中で切らずに末尾を落とす。"""
    data = text.encode("utf-8", "surrogatepass")
    if len(data) <= limit:
        return text
    return data[:limit].decode("utf-8", "ignore")


@dataclass
class TreeStats:
    verbatim: int = 0
    pending: int = 0
    concat: int = 0
    omitted: int = 0


def node_exists(conn: sqlite3.Connection, level: int, idx: int, conv_id: str = CONV_ID) -> bool:
    return conn.execute("SELECT 1 FROM ct_nodes WHERE conv_id=? AND level=? AND idx=?", (conv_id, level, idx)).fetchone() is not None


def _insert_node(conn, level, idx, kind, line, reason, now, conv_id: str = CONV_ID) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO ct_nodes (conv_id,level,idx,kind,line,line_bytes,reason,created_at) VALUES (?,?,?,?,?,?,?,?)",
        (conv_id, level, idx, kind, line, byte_len(line), reason, now))


def _queue(conn, level, idx, now, conv_id: str = CONV_ID) -> None:
    conn.execute("INSERT OR IGNORE INTO ct_work (conv_id,level,idx,state,attempts,created_at) VALUES (?,?,?,'ready',0,?)",
                 (conv_id, level, idx, now))


def record_projects(conn, level: int, idx: int, state: str, members: list[str], conv_id: str = CONV_ID) -> None:
    """規則 v1 の判定を追記する（追記専用）。"""
    conn.execute("INSERT OR IGNORE INTO ct_projects (conv_id,level,idx,rule_version,state) VALUES (?,?,?,?,?)",
                 (conv_id, level, idx, RULE_VERSION, state))
    for pid in sorted(set(members)):
        conn.execute("INSERT OR IGNORE INTO ct_project_members (conv_id,level,idx,rule_version,project_id) VALUES (?,?,?,?,?)",
                     (conv_id, level, idx, RULE_VERSION, pid))


def leaf_projects(text: str, projects, has_task_ref: bool, overflow: bool) -> tuple[str, list[str]]:
    """葉の project の集合（規則 v1）。本文に設定済みの project の ID・パスが現れれば set 参照が解決できなければ unknown それ以外 none。"""
    if overflow:
        return "unknown", []
    found = [p.id for p in projects if p.id in text or any(path in text for path in p.paths)]
    if found:
        return "set", found
    return ("unknown", []) if has_task_ref else ("none", [])


def _latest_projects(conn, level: int, idx: int, conv_id: str = CONV_ID) -> tuple[str, set[str]]:
    row = conn.execute("SELECT rule_version,state FROM ct_projects WHERE conv_id=? AND level=? AND idx=? ORDER BY rule_version DESC LIMIT 1",
                       (conv_id, level, idx)).fetchone()
    if row is None:
        return "unknown", set()
    members = {r[0] for r in conn.execute(
        "SELECT project_id FROM ct_project_members WHERE conv_id=? AND level=? AND idx=? AND rule_version=?",
        (conv_id, level, idx, row["rule_version"]))}
    return row["state"], members


def _record_parent_projects(conn, level: int, idx: int, conv_id: str = CONV_ID) -> None:
    """親：子が1つでも unknown なら unknown（判明分は members に残す） それ以外は和集合（全部 none なら none）。"""
    states, members = [], set()
    for child in (2 * idx, 2 * idx + 1):
        state, m = _latest_projects(conn, level - 1, child, conv_id)
        states.append(state)
        members |= m
    if "unknown" in states:
        record_projects(conn, level, idx, "unknown", list(members), conv_id)
    else:
        record_projects(conn, level, idx, "set" if members else "none", list(members), conv_id)


def add_leaf(conn, seq: int, *, kind: str, line: str, reason: str | None, limit: int, now: str, stats: TreeStats, conv_id: str = CONV_ID) -> None:
    """葉 node(0,seq)。要約が要るもの（kind='summary'）はノードを作らず ct_work に ready で入れる。"""
    if kind == "summary":
        _queue(conn, 0, seq, now, conv_id)
        stats.pending += 1
        return
    _insert_node(conn, 0, seq, kind, line, reason, now, conv_id)
    stats.omitted += kind == "omitted"
    stats.verbatim += kind == "verbatim"
    grow_parents(conn, 0, seq, limit, now, stats, conv_id)


def grow_parents(conn, level: int, idx: int, limit: int, now: str, stats: TreeStats, conv_id: str = CONV_ID) -> None:
    """ノードを作った後 兄弟もあれば親を作る（連結が limit 以下なら concat 超なら ct_work）。木全体は走査しない。"""
    while True:
        sibling = idx ^ 1
        rows = {r["idx"]: r["line"] for r in conn.execute(
            "SELECT idx,line FROM ct_nodes WHERE conv_id=? AND level=? AND idx IN (?,?)", (conv_id, level, idx, sibling))}
        if sibling not in rows or idx not in rows:
            return
        parent = (level + 1, idx >> 1)
        if node_exists(conn, *parent, conv_id) or conn.execute(
                "SELECT 1 FROM ct_work WHERE conv_id=? AND level=? AND idx=?", (conv_id, *parent)).fetchone():
            return
        left, right = rows[2 * (idx >> 1)], rows[2 * (idx >> 1) + 1]
        joined = f"{left} {right}"
        if byte_len(joined) > limit:
            _queue(conn, *parent, now, conv_id)
            stats.pending += 1
            return
        _insert_node(conn, *parent, "concat", joined, None, now, conv_id)
        _record_parent_projects(conn, *parent, conv_id)
        stats.concat += 1
        level, idx = parent
