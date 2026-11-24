"""learn：triage 済みの judge job を Provider へ渡し 検証した memory 候補を保存・公開する（AIDD-042）。

v0 は judge と review を分けず 1 回の呼出で review の契約（learn_none を含む）を返させる。
公開は orchestrator.process_next_review → finish_review_job の自動公開に任せる。
"""

from __future__ import annotations

import json
import time
from contextlib import closing
from dataclasses import dataclass, field
from math import ceil
from pathlib import Path

from .config import Config
from .orchestrator import process_next_review
from .review.provider import Provider, ProviderError, ProviderUsageLimit
from .review.validate import InvalidReviewResponse, validate_response
from .store.db import connect, write_transaction
from .store.review_jobs import ReviewJob, requeue_after_usage_limit
from .util import now_iso, sha256_hex


class InputTooLarge(ValueError):
    """digest の入力が review_max_input_tokens を超える（Provider は呼ばない）。"""


@dataclass
class LearnReport:
    published: int = 0
    no_learn: int = 0
    failed: int = 0
    processed: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    elapsed_ms: int = 0
    stopped: str = "limit"        # limit / idle / budget / usage_limit
    failures: dict = field(default_factory=dict)   # 種別（例外のクラス名）→ 件数


def estimate_tokens(text: str) -> int:
    """文字数 ÷ 3（詳細設計 §10.1）。"""
    return ceil(len(text) / 3)


class _Measured:
    """Provider の応答時間とトークンを 1 呼出ごとに記録する。本文は保持しない。"""

    def __init__(self, inner: Provider):
        self.inner = inner
        self.reset()

    def reset(self) -> None:
        self.elapsed_ms, self.input_tokens, self.output_tokens, self.called = 0, 0, 0, False
        self.error_kind: str | None = None
        self.usage_limit = False

    def origin(self) -> tuple[str | None, str | None, str | None]:
        """公開する版へ残す（実行役名, モデル名, effort）。実際のモデルが分かればそれ 無ければ要求したモデル。"""
        inner = self.inner
        return (getattr(inner, "name", None),
                getattr(inner, "last_model", None) or getattr(inner, "model", None),
                getattr(inner, "effort", None))

    def complete(self, prompt: str) -> str:
        self.called = True
        start = time.monotonic()
        self.input_tokens = estimate_tokens(prompt)
        try:
            raw = self.inner.complete(prompt)
        except ProviderError as exc:  # 応答がない失敗は実行役の usage があればその値 なければ 0
            self.error_kind = type(exc).__name__
            self.usage_limit = isinstance(exc, ProviderUsageLimit)
            self.input_tokens, self.output_tokens = exc.usage or (0, 0)
            raise
        finally:
            self.elapsed_ms = int((time.monotonic() - start) * 1000)
        usage = getattr(self.inner, "last_usage", None)
        self.input_tokens, self.output_tokens = usage if usage else (self.input_tokens, estimate_tokens(raw))
        return raw


_MODEL_KEYS = ("utterances", "final_report", "attempts", "outcome", "failed_count")


def build_input(digest_id: str, project_id: str, safe_digest: str) -> str:
    try:
        data = json.loads(safe_digest)
    except (TypeError, ValueError):
        data = None
    if isinstance(data, dict):
        view = {k: data[k] for k in _MODEL_KEYS if k in data}
        safe_digest = json.dumps(view, ensure_ascii=False, separators=(",", ":"))
    return f"project_id: {project_id}\ndigest_id: {digest_id}\ndigest:\n{safe_digest}\n"


REVOKED_MAX_ITEMS = 5
REVOKED_MAX_CHARS = 300


def _flat(text: object) -> str:
    return " ".join(str(text or "").split())[:REVOKED_MAX_CHARS]


def revoked_section(conn, project_id: str, base: str, max_input_tokens: int) -> str:
    """取り消し済みの知識（文と最新の理由）を新しい順に最大5件 入力へ加える節。

    digest を優先し 上限（max_input_tokens）を超える分は後ろの項目から減らす。
    """
    rows = conn.execute(
        """SELECT m.statement, a.note FROM approvals a JOIN memory_entries m ON m.memory_id=a.knowledge_id
           WHERE a.action='revoke' AND m.scope=? AND m.status='revoked'
             AND m.version=(SELECT MAX(version) FROM memory_entries WHERE memory_id=m.memory_id)
             AND a.approval_id=(SELECT MAX(approval_id) FROM approvals WHERE knowledge_id=m.memory_id AND action='revoke')
           ORDER BY a.approval_id DESC LIMIT ?""", (project_id, REVOKED_MAX_ITEMS)).fetchall()
    header = "\nrevoked_knowledge: 利用者が誤りとして取り消した知識 同じ内容を再び提案しない\n"
    text = base
    for index, row in enumerate(rows):
        item = f"- statement: {_flat(row['statement'])}\n  reason: {_flat(row['note'])}\n"
        candidate = text + (header if index == 0 else "") + item
        if estimate_tokens(candidate) > max_input_tokens:
            break
        text = candidate
    return text


def tokens_used_today(conn) -> int:
    row = conn.execute(
        """SELECT COALESCE(SUM(COALESCE(input_tokens,0)+COALESCE(output_tokens,0)),0) FROM audit_metrics
           WHERE job_kind='learn' AND recorded_at >= ?""", (now_iso()[:10],)).fetchone()
    return int(row[0])


def _record(db_path, kind: str, ref: str, inp: int, out: int, retries: int, elapsed_ms: int) -> None:
    with closing(connect(db_path, create=False)) as conn, write_transaction(conn):
        conn.execute(
            """INSERT INTO audit_metrics(job_kind,job_ref,input_tokens,output_tokens,retries,elapsed_ms,cpu_ms,recorded_at)
               VALUES (?,?,?,?,?,?,NULL,?)""", (kind, ref, inp, out, retries, elapsed_ms, now_iso()))


def run_learn(db_path: Path | str, cfg: Config, provider: Provider, redactor, *, limit: int = 5) -> LearnReport:
    """最大 limit 件の job を順に処理する。Provider の失敗・不正応答では知識を作らず次へ進む。"""
    report = LearnReport()
    measured = _Measured(provider)
    ctx: dict = {}
    max_input = cfg.review.review_max_input_tokens
    started = time.monotonic()

    def prompt_for(job: ReviewJob) -> str:
        with closing(connect(db_path, create=False)) as conn:
            row = conn.execute("SELECT project_id, safe_digest FROM digests WHERE digest_id=?",
                               (job.digest_id,)).fetchone()
            if row is None or not row["project_id"]:
                raise ValueError("digest が無いか project が未解決")
            text = build_input(job.digest_id, row["project_id"], row["safe_digest"])
            if estimate_tokens(text) > max_input:
                raise InputTooLarge()
            text = revoked_section(conn, row["project_id"], text, max_input)
        ctx.update(digest_id=job.digest_id, project_id=row["project_id"], text=text)
        return text

    def validate(raw: str):
        result = validate_response(raw, digest_id=ctx["digest_id"], project_id=ctx["project_id"],
                                   input_text=ctx["text"], max_input_tokens=max_input)
        for proposal in result.proposals:     # v0 は project の memory だけ
            if proposal.type != "memory" or proposal.scope != ctx["project_id"] or proposal.target_id is not None:
                raise InvalidReviewResponse("unsupported_proposal")
        return result

    def persist(conn, job: ReviewJob, result) -> None:
        for p in result.proposals:
            proposal_id = "proposal:" + sha256_hex(f"{job.idempotency_key}|propose_memory||{p.candidate_text}")[:16]
            evidence = json.dumps({"digest_id": job.digest_id, "evidence_refs": [job.digest_id]},
                                  ensure_ascii=False, separators=(",", ":"))
            conn.execute(
                """INSERT INTO knowledge_proposals
                   (proposal_id, job_id, type, scope, summary, candidate_text, evidence_json, uncertainties, state, created_at)
                   VALUES (?, ?, 'memory', ?, ?, ?, ?, ?, 'draft', ?)
                   ON CONFLICT(proposal_id) DO NOTHING""",
                (proposal_id, job.job_id, p.scope, p.summary, p.candidate_text, evidence,
                 json.dumps(list(p.uncertainties), ensure_ascii=False), now_iso()))

    budget = cfg.review.daily_token_budget
    for _ in range(limit):
        with closing(connect(db_path, create=False)) as conn:
            if tokens_used_today(conn) >= budget:
                report.stopped = "budget"
                break
        measured.reset()
        ctx.clear()
        result = process_next_review(db_path, measured, prompt_for, validate, persist,
                                     nice=cfg.nice, redactor=redactor, origin=measured.origin)
        if result.state in ("idle", "pending"):
            report.stopped = "idle"
            break
        if measured.usage_limit and result.job_id:
            with closing(connect(db_path, create=False)) as conn:
                requeue_after_usage_limit(conn, result.job_id, error_code=measured.error_kind)
            report.input_tokens += measured.input_tokens
            report.output_tokens += measured.output_tokens
            _record(db_path, "learn", f"job:{result.job_id}:usage_limit", measured.input_tokens,
                    measured.output_tokens, 0, measured.elapsed_ms)
            report.stopped = "usage_limit"
            break
        report.processed += 1
        outcome = "failed"
        if result.state == "completed":
            if result.value.proposals:
                with closing(connect(db_path, create=False)) as conn:
                    approved = conn.execute(
                        "SELECT COUNT(*) FROM knowledge_proposals WHERE job_id=? AND state='approved'",
                        (result.job_id,)).fetchone()[0]
                outcome = "published" if approved else "failed"
                if approved:
                    report.published += approved
            else:
                outcome = "no_learn"
        if outcome == "no_learn":
            report.no_learn += 1
        elif outcome == "failed":
            report.failed += 1
            kind = measured.error_kind or ("validation" if result.state == "quarantined" else result.state)
            report.failures[kind] = report.failures.get(kind, 0) + 1
        report.input_tokens += measured.input_tokens
        report.output_tokens += measured.output_tokens
        _record(db_path, "learn", f"job:{result.job_id}:{outcome}", measured.input_tokens,
                measured.output_tokens, 0 if outcome != "failed" else 1, measured.elapsed_ms)
    report.elapsed_ms = int((time.monotonic() - started) * 1000)
    _record(db_path, "learn_run",
            f"published={report.published} no_learn={report.no_learn} failed={report.failed}",
            report.input_tokens, report.output_tokens, 0, report.elapsed_ms)
    return report
