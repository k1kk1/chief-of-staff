"""人が明示起動する知識不採用判定の注入境界。"""
from __future__ import annotations

import json
import sqlite3
from typing import Protocol

from ..store.knowledge import exclude
from ..store.db import write_transaction


class RejectJudge(Protocol):
    def judge(self, *, target_id: str, version: int, content: str) -> object: ...


class InvalidJudgement(ValueError):
    """判定器の返却が契約に適合しない。"""


def _published(conn: sqlite3.Connection, target_id: str):
    rows = conn.execute(
        "SELECT version, statement AS content FROM memory_entries WHERE memory_id=? AND status='published' "
        "UNION ALL SELECT version, content FROM skill_versions WHERE skill_id=? AND status='published'",
        (target_id, target_id),
    ).fetchall()
    return rows[0] if len(rows) == 1 else None


def _validate(raw: object, target_id: str, version: int) -> dict:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            raise InvalidJudgement("判定結果はJSON objectでなければならない") from None
    if not isinstance(raw, dict) or set(raw) != {"target_id", "version", "decision", "reason"}:
        raise InvalidJudgement("判定結果の構造が不正")
    if raw["target_id"] != target_id or type(raw["version"]) is not int or raw["version"] != version:
        raise InvalidJudgement("判定結果の対象が一致しない")
    if raw["decision"] not in ("exclude", "keep"):
        raise InvalidJudgement("decisionが不正")
    reason = raw["reason"]
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 500:
        raise InvalidJudgement("reasonが不正")
    return raw


def judge_knowledge(conn: sqlite3.Connection, target_id: str, judge: RejectJudge | None = None, *, started: bool = False, actor: str = "human-ai") -> str:
    """未起動なら判定器を呼ばず no-op。起動後の失敗・競合はDBを変更しない。"""
    if not started:
        return "not_started"
    if judge is None:
        return "unavailable"
    row = _published(conn, target_id)
    if row is None:
        return "stale"
    version, content = int(row["version"]), row["content"]
    try:
        result = _validate(judge.judge(target_id=target_id, version=version, content=content), target_id, version)
    except Exception:
        return "failed"
    if result["decision"] == "keep":
        return "kept"
    try:
        with write_transaction(conn):
            current = _published(conn, target_id)
            if current is None or int(current["version"]) != version:
                return "stale"
            exclude(conn, target_id, actor=actor, reason=result["reason"])
    except Exception:
        return "failed"
    return "excluded"
