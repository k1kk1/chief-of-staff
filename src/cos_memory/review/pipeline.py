"""Provider 呼出・出力検証・正規保存の順序を担う review 境界。"""

from __future__ import annotations

import os
import sqlite3
import threading
from contextlib import closing
from dataclasses import dataclass
from typing import Callable, TypeVar
from pathlib import Path

from .provider import Provider, ProviderError
from .skill_patch import SkillPatchBaseUnavailable, SkillPatchInputTooLarge
from ..store.db import connect
from ..store.review_jobs import (
    ReviewJob,
    CandidateSensitiveData,
    InvalidEvidenceRefs,
    claim_review_job,
    fail_review_job,
    finish_review_job,
    quarantine_review_job,
    renew_review_lease,
    StaleSkillPatch,
)
from ..util import now_iso

T = TypeVar("T")


class InputTooLarge(Exception):
    """The complete input exceeds its configured bound and cannot be retried."""
_nice_lock = threading.Lock()
_nice_applied = False


def _apply_nice_once(nice: int) -> None:
    """適用するプロセス優先度を一度だけ設定する。失敗時は後続呼出で再試行する。"""
    global _nice_applied
    if isinstance(nice, bool) or not isinstance(nice, int) or not 0 <= nice <= 19:
        raise ValueError("nice は 0..19 の整数でなければならない")
    with _nice_lock:
        if not _nice_applied:
            os.nice(nice)
            _nice_applied = True


@dataclass(frozen=True)
class ReviewResult:
    state: str
    raw_text: str | None = None
    value: object | None = None
    job_id: int | None = None


def execute_review(
    provider: Provider | None,
    prompt: str,
    validate: Callable[[str], T],
    save: Callable[[T], object],
    *,
    nice: int,
) -> ReviewResult:
    """Provider の raw text を検証し、成功した値だけを保存コールバックへ渡す。

    DB と job 状態は扱わない。呼出側は save に store の正規書込経路を渡す。
    provider=None は未処理のまま保留し、検証例外は保存せず呼出側へ返す。
    """
    if provider is None:
        return ReviewResult(state="pending")
    _apply_nice_once(nice)
    raw = provider.complete(prompt)
    value = validate(raw)
    save(value)
    return ReviewResult(state="completed", raw_text=raw, value=value)


def process_next_review(
    db_path: Path | str,
    provider: Provider | None,
    prompt_for: Callable[[ReviewJob], str],
    validate: Callable[[str], T],
    persist: Callable[[sqlite3.Connection, ReviewJob, T], None],
    *,
    nice: int,
    redactor=None,
    origin: Callable[[], tuple[str | None, str | None, str | None]] | None = None,
    lease_seconds: int = 600,
    heartbeat_seconds: float = 60,
    exclude_job_ids: frozenset[int] = frozenset(),
) -> ReviewResult:
    """job を1件 claim し、DB transaction 外で Provider を呼び fenced 保存する。

    validate は pure validator とし、ここからの例外は raw response の契約違反として
    quarantine する。prompt/provider/persist 等の例外は retry policy に送る。
    """
    if provider is None:
        return ReviewResult(state="pending")
    if heartbeat_seconds <= 0 or heartbeat_seconds >= lease_seconds:
        raise ValueError("heartbeat_seconds は lease_seconds より短い正数でなければならない")
    with closing(connect(db_path, create=False)) as conn:
        job = claim_review_job(conn, lease_seconds=lease_seconds, exclude_job_ids=exclude_job_ids)
    if job is None:
        return ReviewResult(state="idle")

    stop_heartbeat = threading.Event()
    lease_lost = threading.Event()

    def heartbeat() -> None:
        while not stop_heartbeat.wait(heartbeat_seconds):
            try:
                with closing(connect(db_path, create=False)) as heartbeat_conn:
                    renewed = renew_review_lease(heartbeat_conn, job, lease_seconds=lease_seconds)
            except (OSError, sqlite3.Error):
                renewed = False
            if not renewed:
                lease_lost.set()
                return

    heartbeat_thread = threading.Thread(target=heartbeat, name=f"review-lease-{job.job_id}", daemon=True)
    heartbeat_thread.start()
    raw: str | None = None
    try:
        _apply_nice_once(nice)
        prompt = prompt_for(job)
        raw = provider.complete(prompt)
        if lease_lost.is_set():
            return ReviewResult(state="lease_lost", raw_text=raw, job_id=job.job_id)
        try:
            value = validate(raw)
        except Exception as exc:
            if lease_lost.is_set():
                return ReviewResult(state="lease_lost", raw_text=raw, job_id=job.job_id)
            with closing(connect(db_path, create=False)) as conn:
                quarantined = quarantine_review_job(
                    conn, job, error_code=f"OutputValidation:{type(exc).__name__}"
                )
            return ReviewResult(state="quarantined" if quarantined else "lease_lost",
                                raw_text=raw, job_id=job.job_id)
        if lease_lost.is_set():
            return ReviewResult(state="lease_lost", raw_text=raw, job_id=job.job_id)
        with closing(connect(db_path, create=False)) as conn:
            finished = finish_review_job(conn, job, lambda tx: persist(tx, job, value), redactor=redactor,
                                       origin=origin() if origin else None)
        if not finished:
            return ReviewResult(state="lease_lost", raw_text=raw, job_id=job.job_id)
        return ReviewResult(state="completed", raw_text=raw, value=value, job_id=job.job_id)
    except (CandidateSensitiveData, InvalidEvidenceRefs) as exc:
        with closing(connect(db_path, create=False)) as conn:
            quarantined = quarantine_review_job(conn, job, error_code=type(exc).__name__)
        return ReviewResult(state="quarantined" if quarantined else "lease_lost", job_id=job.job_id)
    except StaleSkillPatch:
        with closing(connect(db_path, create=False)) as conn:
            state = fail_review_job(conn, job, error_code="StaleSkillPatch", quarantine=False)
        return ReviewResult(state=state or "lease_lost", job_id=job.job_id)
    except SkillPatchBaseUnavailable as exc:
        with closing(connect(db_path, create=False)) as conn:
            state = fail_review_job(conn, job, error_code=type(exc).__name__)
        return ReviewResult(state=state or "lease_lost", raw_text=raw, job_id=job.job_id)
    except (SkillPatchInputTooLarge, InputTooLarge) as exc:
        with closing(connect(db_path, create=False)) as conn:
            quarantined = quarantine_review_job(conn, job, error_code=type(exc).__name__)
        return ReviewResult(state="quarantined" if quarantined else "lease_lost", job_id=job.job_id)
    except Exception as exc:
        with closing(connect(db_path, create=False)) as conn:
            state = fail_review_job(conn, job, error_code=type(exc).__name__,
                                    quarantine=not isinstance(exc, ProviderError))
        return ReviewResult(state=state or "lease_lost", raw_text=raw, job_id=job.job_id)
    finally:
        stop_heartbeat.set()
        heartbeat_thread.join(timeout=max(1.0, heartbeat_seconds * 2))
