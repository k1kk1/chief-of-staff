"""start codex：公開中の project 知識を Codex の developer_instructions として渡す（AIDD-043）。

利用者の設定・AGENTS.md・CLAUDE.md・~/.codex は書き換えない。-c は起動中の 1 回限りの上書き。
"""

from __future__ import annotations

import json
import sqlite3

from .config import Config, ConfigError

KEY = "developer_instructions"


def resolve_project(cfg: Config, project: str | None, cwd: str) -> str:
    """--project があれば許可 project に含まれることを確かめ 無ければ cwd から決める。"""
    if project:
        if project not in cfg.project_ids():
            raise ConfigError(f"許可 project に無い: {project}")
        return project
    hit = cfg.resolve_project(cwd)
    if hit is None:
        raise ConfigError("cwd から project を決められない（--project を指定するか config の paths を確認する）")
    return hit[0].id


def published_items(conn: sqlite3.Connection, project_id: str) -> list[tuple[str, str, str]]:
    """(種別, id, 文または名前)。公開中・tombstone / exclusion 無しの project 知識だけ（distribute.generate と同じ条件）。"""
    items: list[tuple[str, str, str]] = []
    for row in conn.execute(
            """SELECT m.memory_id AS id, m.statement AS text FROM memory_entries m
               WHERE m.scope=? AND m.status='published'
                 AND NOT EXISTS (SELECT 1 FROM knowledge_tombstones t WHERE t.knowledge_id=m.memory_id)
                 AND NOT EXISTS (SELECT 1 FROM knowledge_exclusions e WHERE e.knowledge_id=m.memory_id)
               ORDER BY m.memory_id""", (project_id,)):
        items.append(("memory", row["id"], row["text"]))
    for row in conn.execute(
            """SELECT s.skill_id AS id, s.name AS text FROM skills s
               JOIN skill_versions v ON v.skill_id=s.skill_id AND v.status='published'
               WHERE s.scope=?
                 AND NOT EXISTS (SELECT 1 FROM knowledge_tombstones t WHERE t.knowledge_id=s.skill_id)
                 AND NOT EXISTS (SELECT 1 FROM knowledge_exclusions e WHERE e.knowledge_id=s.skill_id)
               ORDER BY s.skill_id""", (project_id,)):
        items.append(("skill", row["id"], row["text"]))
    return items


def origin_labels(conn: sqlite3.Connection, items: list[tuple[str, str, str]]) -> dict[str, str]:
    """知識 ID → 'manual' / 'auto'（現在公開中の版）。行が無ければ auto。"""
    out: dict[str, str] = {}
    for _kind, kid, _text in items:
        row = conn.execute(
            """SELECT o.origin FROM knowledge_origins o
               WHERE o.knowledge_id=? AND o.version=(
                 SELECT MAX(version) FROM (SELECT version FROM memory_entries WHERE memory_id=? AND status='published'
                   UNION ALL SELECT version FROM skill_versions WHERE skill_id=? AND status='published'))""",
            (kid, kid, kid)).fetchone()
        out[kid] = row["origin"] if row else "auto"
    return out


MAX_UNCERTAINTIES = 3
MAX_UNCERTAINTY_CHARS = 150


def parse_uncertainties(raw: object) -> list[str]:
    """JSON の文字列配列から 空白を整えた文字列だけを最大 3 点・各 150 文字で返す。壊れた値は空。"""
    try:
        data = json.loads(raw) if isinstance(raw, (str, bytes)) else None
    except (ValueError, TypeError):
        return []
    if not isinstance(data, list):
        return []
    out: list[str] = []
    for v in data:
        if not isinstance(v, str):
            continue
        t = " ".join(v.split())
        if t:
            out.append(t[:MAX_UNCERTAINTY_CHARS])
        if len(out) >= MAX_UNCERTAINTIES:
            break
    return out


def uncertainty_labels(conn: sqlite3.Connection, items: list[tuple[str, str, str]]) -> dict[str, list[str]]:
    """知識 ID → 現在公開中の版を公開した proposal の不確かな点（無ければ キーなし）。rollback の版は対象外。"""
    out: dict[str, list[str]] = {}
    for _kind, kid, _text in items:
        row = conn.execute(
            """SELECT p.uncertainties FROM approvals a JOIN knowledge_proposals p ON p.proposal_id=a.proposal_id
               WHERE a.action='approve' AND a.knowledge_id=? AND a.to_version=(
                 SELECT MAX(version) FROM (SELECT version FROM memory_entries WHERE memory_id=? AND status='published'
                   UNION ALL SELECT version FROM skill_versions WHERE skill_id=? AND status='published'))
               ORDER BY a.approval_id DESC LIMIT 1""", (kid, kid, kid)).fetchone()
        found = parse_uncertainties(row["uncertainties"]) if row else []
        if found:
            out[kid] = found
    return out


def build_instructions(project_id: str, items: list[tuple[str, str, str]], origins: dict[str, str] | None = None,
                       uncertainties: dict[str, list[str]] | None = None) -> str:
    lines = [
        f"以下は project「{project_id}」で公開中の知識（過去の作業から学習したもの）。",
        "利用者の現在の指示とリポジトリの規則を常に優先する。",
        "誤りがあれば利用者が `ai_companion knowledge revoke <id> --reason <理由>` で取り消せる。",
        "",
    ]
    for kind, kid, text in items:
        label = "手動" if (origins or {}).get(kid) == "manual" else "自動"
        lines.append(f"- [{kind} {kid} {label}] " + " ".join(str(text).split()))
        for u in (uncertainties or {}).get(kid, [])[:MAX_UNCERTAINTIES]:
            lines.append(f"  未確認: {u[:MAX_UNCERTAINTY_CHARS]}")
    return "\n".join(lines) + "\n"


def toml_string(text: str) -> str:
    """TOML の基本文字列へ。json.dumps は制御文字を \\uXXXX にするので足りないのは DEL だけ。"""
    safe = text.encode("utf-8", "replace").decode("utf-8")
    return json.dumps(safe, ensure_ascii=False).replace("\x7f", "\\u007f")


def codex_argv(instructions: str | None, extra: list[str]) -> list[str]:
    argv = ["codex"]
    if instructions:
        argv += ["-c", f"{KEY}={toml_string(instructions)}"]
    return argv + list(extra)
