"""Skill patch context 準備・候補生成と文字数チェック。"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from math import ceil

MAX_SKILL_CHARS = 8000


class SkillPatchBaseUnavailable(Exception):
    """基底版が読めず、次回の再試行で復旧する可能性がある。"""


class SkillPatchInputTooLarge(Exception):
    """完全な基底入力が固定上限を超え、再試行で解消しない。"""


@dataclass(frozen=True)
class SkillPatchContext:
    target_id: str
    base_version: int
    base_text: str
    prompt: str


@dataclass(frozen=True)
class SkillPatchCandidate:
    target_id: str
    base_version: int
    candidate_text: str


@dataclass(frozen=True)
class SkillVersion:
    version: int
    content: str


def make_skill_patch_context(
    target_id: str,
    base_version: int,
    base_text: str,
    prompt: str,
    *,
    max_input_tokens: int,
) -> SkillPatchContext | None:
    if not isinstance(target_id, str) or not target_id.strip():
        return None
    if not isinstance(base_version, int) or isinstance(base_version, bool) or base_version < 1:
        return None
    if not isinstance(base_text, str) or len(base_text) > MAX_SKILL_CHARS or not isinstance(prompt, str):
        return None
    if isinstance(max_input_tokens, bool) or not isinstance(max_input_tokens, int) or max_input_tokens < 1:
        return None
    full_prompt = f"{prompt}\n\n[skill_patch base: {target_id} version {base_version}]\n{base_text}"
    if ceil(len(full_prompt) / 3) > max_input_tokens:
        return None
    return SkillPatchContext(target_id, base_version, base_text, full_prompt)


def make_skill_patch_candidate(context: SkillPatchContext, candidate_text: str) -> SkillPatchCandidate:
    if not isinstance(candidate_text, str) or len(candidate_text) > MAX_SKILL_CHARS:
        raise ValueError("skill_patch 候補は完全な 8,000 文字以内の文字列でなければならない")
    return SkillPatchCandidate(context.target_id, context.base_version, candidate_text)


def read_current_skill(conn: sqlite3.Connection, skill_id: str) -> SkillVersion | None:
    """現行 published 版と全文を正規 store から読む。"""
    row = conn.execute(
        """SELECT sv.version, sv.content FROM skill_versions AS sv
           JOIN skills AS s ON s.skill_id=sv.skill_id
           WHERE sv.skill_id=? AND sv.status='published'
           ORDER BY sv.version DESC LIMIT 1""",
        (skill_id,),
    ).fetchone()
    return None if row is None else SkillVersion(int(row["version"]), row["content"])


def prepare_skill_patch_context(
    conn: sqlite3.Connection, *, target_id: str, prompt: str, max_input_tokens: int
):
    """現行 published 版を読む read-before-call API。失敗種別ごとの処置は呼出側で行う。"""
    base = read_current_skill(conn, target_id)
    if base is None:
        raise SkillPatchBaseUnavailable(target_id)
    if len(base.content) > MAX_SKILL_CHARS:
        raise SkillPatchInputTooLarge("skill base exceeds fixed character limit")
    context = make_skill_patch_context(target_id, base.version, base.content, prompt,
                                       max_input_tokens=max_input_tokens)
    if context is None:
        raise SkillPatchInputTooLarge("complete skill patch input exceeds configured token limit")
    return context
