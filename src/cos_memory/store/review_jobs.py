"""Review job の lease・retry と lease fencing（詳細設計 §10.2）。"""

from __future__ import annotations

import secrets
import sqlite3
import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from math import ceil
from typing import Callable

from .db import write_transaction
from ..util import now_iso, sha256_hex

MAX_SKILL_CHARS = 8000
MAX_ATTEMPTS = 5
DAY_SECONDS = 86400
MAX_RETRY_DAYS = 7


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


@dataclass(frozen=True)
class ReviewJob:
    job_id: int
    idempotency_key: str
    digest_id: str
    tier: str
    priority: int
    attempt: int
    lease_token: str
    lease_until: str


class StaleSkillPatch(Exception):
    """保存時の基底 skill 版がレビュー開始時から変わっている。"""


class CandidateSensitiveData(Exception):
    """候補の再秘匿化で検出があり、保存できない。"""


class InvalidEvidenceRefs(Exception):
    """根拠参照がレビュー入力の digest と一致しない。"""


@dataclass(frozen=True)
class SkillVersion:
    version: int
    content: str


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


def save_skill_patch_candidate(
    conn: sqlite3.Connection,
    *,
    job_id: int,
    target_id: str,
    base_version: int,
    candidate_text: str,
    scope: str,
    summary: str,
    evidence_refs: tuple[str, ...],
    redactor,
    uncertainties: tuple[str, ...] = (),
    created_at: str | None = None,
) -> str:
    """finish_review_job の transaction 内で版を再確認し候補を正規 store 保存する。"""
    if not conn.in_transaction:
        raise RuntimeError("skill_patch 候補は review job の書込 transaction 内で保存する")
    if not isinstance(candidate_text, str) or len(candidate_text) > 8000:
        raise ValueError("skill_patch 候補は切り詰めず 8,000 文字以内でなければならない")
    safe_text, hits = redactor.redact_text(candidate_text)
    if hits or safe_text != candidate_text:
        raise CandidateSensitiveData()
    if not target_id or not isinstance(base_version, int) or isinstance(base_version, bool):
        raise ValueError("skill_patch の target_id と base_version が不正")
    if not isinstance(summary, str) or len(summary) > 80:
        raise ValueError("skill_patch summary は 80 文字以内でなければならない")
    current = read_current_skill(conn, target_id)
    if current is None or current.version != base_version:
        raise StaleSkillPatch(target_id)
    job = conn.execute(
        """SELECT r.idempotency_key, d.project_id, d.digest_id FROM review_jobs AS r
           JOIN digests AS d ON d.digest_id=r.digest_id WHERE r.job_id=?""", (job_id,)
    ).fetchone()
    if job is None:
        raise ValueError("review job が見つからない")
    if evidence_refs != (job["digest_id"],):
        raise InvalidEvidenceRefs()
    if scope not in (job["project_id"], "global"):
        raise ValueError("skill_patch scope が digest の project と一致しない")
    proposal_id = "proposal:" + sha256_hex(
        f"{job['idempotency_key']}|propose_patch|{target_id}|{candidate_text}"
    )[:16]
    evidence = json.dumps({"digest_id": job["digest_id"], "evidence_refs": list(evidence_refs)},
                          ensure_ascii=False, separators=(",", ":"))
    # Scope eligibility is checked by publish_proposal; uncertain global proposals
    # enter safety quarantine there, never a human pre-approval queue.
    state = "draft"
    conn.execute(
        """INSERT INTO knowledge_proposals
           (proposal_id, job_id, type, target_id, base_version, scope, summary, candidate_text,
            evidence_json, uncertainties, state, created_at)
           VALUES (?, ?, 'skill_patch', ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(proposal_id) DO NOTHING""",
        (proposal_id, job_id, target_id, base_version, scope, summary, candidate_text, evidence,
         json.dumps(list(uncertainties), ensure_ascii=False), state, created_at or now_iso()),
    )
    return proposal_id


def _plus_seconds(timestamp: str, seconds: int) -> str:
    value = datetime.fromisoformat(timestamp.replace("Z", "+00:00")) + timedelta(seconds=seconds)
    return value.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _row_to_job(row: sqlite3.Row) -> ReviewJob:
    return ReviewJob(row["job_id"], row["idempotency_key"], row["digest_id"], row["tier"], row["priority"],
                     row["attempt"], row["lease_token"], row["lease_until"])


def claim_review_job(
    conn: sqlite3.Connection,
    *,
    now: str | None = None,
    lease_seconds: int = 600,
    token_factory: Callable[[], str] = lambda: secrets.token_hex(24),
    exclude_job_ids: frozenset[int] = frozenset(),
) -> ReviewJob | None:
    """期限到来 retry/queued または期限切れ lease を1件だけ原子的に claim する。"""
    now = now or now_iso()
    if lease_seconds < 1:
        raise ValueError("lease_seconds は 1 以上でなければならない")
    lease_until = _plus_seconds(now, lease_seconds)
    token = token_factory()
    with write_transaction(conn):
        excluded = sorted(exclude_job_ids)
        exclusion = " AND job_id NOT IN (" + ",".join("?" for _ in excluded) + ")" if excluded else ""
        row = conn.execute(
            """SELECT job_id FROM review_jobs
               WHERE (state='queued'
                  OR (state='retry_wait' AND (next_attempt_at IS NULL OR next_attempt_at <= ?))
                  OR (state='leased' AND lease_until <= ?))""" + exclusion +
            " ORDER BY priority DESC, created_at, job_id LIMIT 1",
            (now, now, *excluded),
        ).fetchone()
        if row is None:
            return None
        job_id = int(row["job_id"])
        changed = conn.execute(
            """UPDATE review_jobs
               SET state='leased', lease_token=?, lease_until=?, next_attempt_at=NULL, updated_at=?
               WHERE job_id=? AND (
                 state='queued'
                 OR (state='retry_wait' AND (next_attempt_at IS NULL OR next_attempt_at <= ?))
                 OR (state='leased' AND lease_until <= ?)
               )""",
            (token, lease_until, now, job_id, now, now),
        ).rowcount
        if changed != 1:
            return None
        claimed = conn.execute("SELECT * FROM review_jobs WHERE job_id=?", (job_id,)).fetchone()
        return _row_to_job(claimed)


def renew_review_lease(
    conn: sqlite3.Connection, job: ReviewJob, *, now: str | None = None, lease_seconds: int = 600
) -> bool:
    """現行・未期限切れ lease だけを延長する。"""
    now = now or now_iso()
    with write_transaction(conn):
        changed = conn.execute(
            """UPDATE review_jobs SET lease_until=?, updated_at=?
               WHERE job_id=? AND state='leased' AND lease_token=? AND lease_until > ?""",
            (_plus_seconds(now, lease_seconds), now, job.job_id, job.lease_token, now),
        ).rowcount
        return changed == 1


def finish_review_job(
    conn: sqlite3.Connection,
    job: ReviewJob,
    persist: Callable[[sqlite3.Connection], None],
    *,
    now: str | None = None,
    redactor=None,
    origin: tuple[str | None, str | None, str | None] | None = None,
) -> bool:
    """現行 token を再確認し、候補保存・自動公開・completed 遷移を同一 transaction にする。"""
    now = now or now_iso()
    with write_transaction(conn):
        current = conn.execute(
            "SELECT 1 FROM review_jobs WHERE job_id=? AND state='leased' AND lease_token=? AND lease_until > ?",
            (job.job_id, job.lease_token, now),
        ).fetchone()
        if current is None:
            return False
        persist(conn)
        proposals = conn.execute("SELECT proposal_id FROM knowledge_proposals WHERE job_id=? AND state='draft'", (job.job_id,)).fetchall()
        if proposals and redactor is None:
            raise RuntimeError("candidate publication requires injected Redactor")
        if proposals:
            from .knowledge import publish_proposal
            for proposal in proposals:
                publish_proposal(conn, proposal["proposal_id"], redactor=redactor, at=now,
                                 provider=origin[0] if origin else None, model=origin[1] if origin else None,
                                 effort=origin[2] if origin else None)
        changed = conn.execute(
            """UPDATE review_jobs SET state='completed', result='completed', error=NULL,
                      lease_token=NULL, lease_until=NULL, next_attempt_at=NULL, updated_at=?
               WHERE job_id=? AND state='leased' AND lease_token=? AND lease_until > ?""",
            (now, job.job_id, job.lease_token, now),
        ).rowcount
        if changed != 1:
            raise RuntimeError("review lease が保存中に失効した")
        return True


def fail_review_job(
    conn: sqlite3.Connection,
    job: ReviewJob,
    *,
    error_code: str,
    now: str | None = None,
    max_attempts: int = MAX_ATTEMPTS,
    quarantine: bool = True,
) -> str | None:
    """現行 token の失敗だけを retry_wait/quarantined へ遷移させる。

    quarantine=False（実行役の失敗）は隔離せず max_attempts 回目から 1 日 → 最大 7 日の間隔で再試行を続ける。
    """
    now = now or now_iso()
    with write_transaction(conn):
        row = conn.execute(
            "SELECT attempt FROM review_jobs WHERE job_id=? AND state='leased' AND lease_token=? AND lease_until > ?",
            (job.job_id, job.lease_token, now),
        ).fetchone()
        if row is None:
            return None
        attempt = int(row["attempt"]) + 1
        if attempt >= max_attempts and quarantine:
            state, retry_at = "quarantined", None
        elif attempt >= max_attempts:
            days = min(2 ** min(attempt - max_attempts, MAX_RETRY_DAYS), MAX_RETRY_DAYS)
            state, retry_at = "retry_wait", _plus_seconds(now, DAY_SECONDS * days)
        else:
            state, retry_at = "retry_wait", _plus_seconds(now, 60 * (2 ** attempt))
        conn.execute(
            """UPDATE review_jobs SET state=?, attempt=?, next_attempt_at=?, lease_token=NULL, lease_until=NULL,
                      error=?, updated_at=? WHERE job_id=? AND state='leased' AND lease_token=?""",
            (state, attempt, retry_at, error_code[:128], now, job.job_id, job.lease_token),
        )
        return state


def requeue_after_usage_limit(conn: sqlite3.Connection, job_id: str, *, error_code: str = "PiUsageLimit") -> bool:
    """利用上限で失敗した job を queued に戻し 試行回数を1減らす（上限は job の失敗ではない）。"""
    with write_transaction(conn):
        cur = conn.execute(
            """UPDATE review_jobs SET state='queued', attempt=MAX(attempt-1, 0), next_attempt_at=NULL, error=NULL,
                      lease_token=NULL, lease_until=NULL, updated_at=?
               WHERE job_id=? AND state IN ('retry_wait','quarantined') AND error=?""",
            (now_iso(), job_id, error_code))
        return cur.rowcount == 1


def quarantine_review_job(
    conn: sqlite3.Connection, job: ReviewJob, *, error_code: str, now: str | None = None
) -> bool:
    """現行 lease の回復不能な入力を本文なしの理由コードで quarantine する。"""
    now = now or now_iso()
    with write_transaction(conn):
        changed = conn.execute(
            """UPDATE review_jobs SET state='quarantined', error=?, lease_token=NULL, lease_until=NULL,
                      next_attempt_at=NULL, updated_at=?
               WHERE job_id=? AND state='leased' AND lease_token=? AND lease_until > ?""",
            (error_code[:128], now, job.job_id, job.lease_token, now),
        ).rowcount
        return changed == 1
