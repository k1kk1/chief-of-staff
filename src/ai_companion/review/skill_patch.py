"""skill_patch の完全な基底入力と候補を扱う純粋な境界（詳細設計 §10.3）。"""

from __future__ import annotations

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


def make_skill_patch_context(
    target_id: str,
    base_version: int,
    base_text: str,
    prompt: str,
    *,
    max_input_tokens: int,
) -> SkillPatchContext | None:
    """完全な基底全文を含む入力を作る。取得不能・上限超過なら None（Provider 呼出禁止）。"""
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
    """完全な候補を保持する。長すぎる候補は切り詰めず拒否する。"""
    if not isinstance(candidate_text, str) or len(candidate_text) > MAX_SKILL_CHARS:
        raise ValueError("skill_patch 候補は完全な 8,000 文字以内の文字列でなければならない")
    return SkillPatchCandidate(context.target_id, context.base_version, candidate_text)
