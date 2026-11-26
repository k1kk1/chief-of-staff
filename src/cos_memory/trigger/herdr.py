"""herdr の読み取り専用の連携（詳細設計 §3.1・§7.1 の 5）。

使うのは `herdr agent list`（読み取り）だけ。send-keys・prompt・start など開発セッションを操作するサブコマンドは使わない。
herdr の呼出は 10 秒でタイムアウトし 失敗しても discover は続行する（補助情報）。
`tokens`・`agent explain` の画面の文字列は収集しない。
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
from dataclasses import dataclass
from typing import Callable

from ..util import normalize_cwd

TIMEOUT_SECONDS = 10.0

# herdr の agent 値 → agent_kind（開発機の agent list は claude を確認 codex は未確認）
AGENT_KIND_MAP = {
    "claude": "claude_code",
    "claude_code": "claude_code",
    "claude-code": "claude_code",
    "codex": "codex",
}


@dataclass(frozen=True)
class Pane:
    pane_id: str
    agent_kind: str | None
    cwd: str | None  # 正規化済み


def run_agent_list(command: str, timeout: float = TIMEOUT_SECONDS) -> str:
    """`<command> agent list` の標準出力。失敗は OSError・SubprocessError。"""
    proc = subprocess.run(
        [command, "agent", "list"], capture_output=True, text=True, timeout=timeout, check=False,
    )
    if proc.returncode != 0:
        raise OSError(f"{command} agent list が失敗した（終了コード {proc.returncode}）")
    return proc.stdout


def list_panes(command: str, runner: Callable[[str], str] | None = None) -> list[Pane] | None:
    """herdr のペイン一覧。取得できなければ None（呼出側は続行する）。"""
    runner = runner or run_agent_list
    try:
        text = runner(command)
        data = json.loads(text)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    agents = _agents(data)
    if agents is None:
        return None
    panes: list[Pane] = []
    for item in agents:
        if not isinstance(item, dict) or not isinstance(item.get("pane_id"), str):
            continue
        agent = item.get("agent")
        cwd = item.get("cwd") if isinstance(item.get("cwd"), str) else item.get("foreground_cwd")
        panes.append(Pane(
            pane_id=item["pane_id"],
            agent_kind=AGENT_KIND_MAP.get(agent) if isinstance(agent, str) else None,
            cwd=normalize_cwd(cwd),
        ))
    return panes


def _agents(data: object) -> list | None:
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        result = data.get("result")
        if isinstance(result, dict) and isinstance(result.get("agents"), list):
            return result["agents"]
        if isinstance(data.get("agents"), list):
            return data["agents"]
    return None


def apply_panes(conn: sqlite3.Connection, panes: list[Pane]) -> int:
    """sessions.herdr_pane_id を更新する（呼出側のトランザクション内）。変えた件数を返す。

    cwd が一致するペインが 1 つだけのセッションに記録する。同じペインを複数のセッションが主張するときは
    last_seen_at が新しい方だけに残す。ペインのエージェントが入れ替わった旧セッションの herdr_pane_id は消える。
    """
    rows = conn.execute(
        "SELECT session_id, agent_kind, cwd, herdr_pane_id, last_seen_at FROM sessions").fetchall()
    claim: dict[str, tuple[str, str]] = {}  # pane_id -> (last_seen_at, session_id) の最大
    wanted: dict[str, str] = {}             # session_id -> pane_id
    for row in rows:
        session_cwd = normalize_cwd(row["cwd"])
        if session_cwd is None:
            continue
        matches = [p for p in panes if p.agent_kind == row["agent_kind"] and p.cwd == session_cwd]
        if len(matches) != 1:
            continue
        pane_id = matches[0].pane_id
        key = (row["last_seen_at"], row["session_id"])
        if pane_id not in claim or key > claim[pane_id]:
            claim[pane_id] = key
    for pane_id, (_, session_id) in claim.items():
        wanted[session_id] = pane_id

    changed = 0
    for row in rows:
        new = wanted.get(row["session_id"])
        if new != row["herdr_pane_id"]:
            conn.execute("UPDATE sessions SET herdr_pane_id = ? WHERE session_id = ?", (new, row["session_id"]))
            changed += 1
    return changed
