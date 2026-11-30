"""learn：triage 済みの judge job を Provider へ渡し 検証した memory 候補を保存・公開する（AIDD-042）。

v0 は judge と review を分けず 1 回の呼出で review の契約（learn_none を含む）を返させる。
公開は review.pipeline.process_next_review → finish_review_job の自動公開に任せる。
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
import unicodedata
from contextlib import closing
from dataclasses import dataclass, field
from math import ceil
from pathlib import Path

from .config import Config
from .review.pipeline import InputTooLarge, process_next_review
from .review.skill_patch import SkillPatchInputTooLarge
from .review.provider import Provider, ProviderError, ProviderUsageLimit
from .review.validate import InvalidReviewResponse, validate_response
from .store.db import connect, write_transaction
from .store.review_jobs import (ReviewJob, StaleSkillPatch, prepare_skill_patch_context,
                                requeue_after_usage_limit, save_skill_patch_candidate)
from .util import local_day_start_utc, now_iso, sha256_hex


@dataclass
class LearnReport:
    published: int = 0
    no_learn: int = 0
    failed: int = 0
    duplicate: int = 0
    processed: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    elapsed_ms: int = 0
    stopped: str = "limit"        # limit / idle / budget / usage_limit / provider_error
    failures: dict = field(default_factory=dict)   # 種別（例外のクラス名）→ 件数


def estimate_tokens(text: str) -> int:
    """文字数 ÷ 3（詳細設計 §10.1）。"""
    return ceil(len(text) / 3)


DUPLICATE_RESPONSE = '{"action":"learn_none","proposals":[],"needs_evidence":[]}'
PUBLISHED_MAX_ITEMS = 20
EXTRA_DUPLICATE_JOBS = 50       # モデルを呼ばない重複 job を 1 回の learn で処理する上限（limit に加える）
MAX_PROVIDER_ERRORS = 3         # 実行役の失敗がこの回数続いたら障害とみなして停止する
_FENCE = re.compile(r"\A```(?:json)?[ \t]*\r?\n(?P<body>.*)\n[ \t]*```\Z", re.S)
_CONTENT_KEYS = ("utterances", "final_report", "attempts")


class _Measured:
    """Provider の応答時間とトークンを 1 呼出ごとに記録する。本文は保持しない。"""

    def __init__(self, inner: Provider):
        self.inner = inner
        self.reset()

    def reset(self) -> None:
        self.elapsed_ms, self.input_tokens, self.output_tokens, self.called = 0, 0, 0, False
        self.error_kind: str | None = None
        self.usage_limit = False
        self.duplicate = False        # 同じ要約が処理済み: Provider を呼ばず learn_none を返す

    def origin(self) -> tuple[str | None, str | None, str | None]:
        """公開する版へ残す（実行役名, モデル名, effort）。実際のモデルが分かればそれ 無ければ要求したモデル。"""
        inner = self.inner
        return (getattr(inner, "name", None),
                getattr(inner, "last_model", None) or getattr(inner, "model", None),
                getattr(inner, "effort", None))

    def complete(self, prompt: str) -> str:
        if self.duplicate:
            return DUPLICATE_RESPONSE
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


def run_chat_learn(db_path: Path | str, cfg: Config, provider: Provider, redactor, *,
                   log_id: str, start_seq: int, end_seq: int, retry_request_id: int | None = None) -> LearnReport:
    """Learn one ready inclusive chat interval without creating or reading a digest row."""
    from .chat.segment import interval_id, render_segment
    report = LearnReport()
    interval = interval_id(log_id, start_seq, end_seq)
    with closing(connect(db_path, create=False)) as conn:
        rendered = render_segment(conn, log_id, start_seq, end_seq)
        if rendered is None:
            report.stopped = "waiting_fold"
            return report
        log = conn.execute("SELECT project FROM logs WHERE log_id=?", (log_id,)).fetchone()
        if log is None or not log["project"]:
            report.failed = 1
            report.stopped = "invalid_project"
            return report
        project_id = log["project"]
        if retry_request_id is None:
            conn.execute("""INSERT OR IGNORE INTO chat_learn_jobs
                (log_id,start_seq,end_seq,state,created_at) VALUES (?,?,?,'queued',?)""",
                         (log_id, start_seq, end_seq, now_iso()))
        row = conn.execute("SELECT job_id FROM chat_learn_jobs WHERE log_id=? AND start_seq=? AND end_seq=?",
                           (log_id, start_seq, end_seq)).fetchone()
        if row is None:
            report.failed, report.stopped = 1, 'invalid_retry_source'
            return report
        job_id = row[0]
        if retry_request_id is not None:
            from .chat.requeue import valid_request
            if not valid_request(conn, retry_request_id, job_id):
                report.failed, report.stopped = 1, 'invalid_retry_source'
                return report
        elif conn.execute("SELECT state FROM chat_learn_jobs WHERE job_id=?", (job_id,)).fetchone()[0] == "completed":
            report.stopped = "idle"
            return report
        input_text = (f"project_id: {project_id}\nlog_id: {log_id}\ninterval: [{start_seq},{end_seq}]\n"
                      f"chat_tree:\n{rendered}\n")
        if estimate_tokens(input_text) > cfg.review.review_max_input_tokens:
            report.failed = 1
            report.stopped = "input_limit"
            return report
        input_text = revoked_section(conn, project_id, input_text, cfg.review.review_max_input_tokens)
        input_text = published_section(conn, project_id, input_text, cfg.review.review_max_input_tokens)
        patch_bases = {}
        skill_rows = conn.execute(
            """SELECT s.skill_id,v.version,v.content FROM skills s JOIN skill_versions v USING(skill_id)
               WHERE s.scope=? AND v.status='published' ORDER BY v.created_at DESC,s.skill_id LIMIT ?""",
            (project_id, PUBLISHED_MAX_ITEMS)).fetchall()
        for skill in skill_rows:
            try:
                context = prepare_skill_patch_context(
                    conn, target_id=skill["skill_id"],
                    prompt=input_text + f"\nExisting skill update target: {skill['skill_id']} v{skill['version']}",
                    max_input_tokens=cfg.review.review_max_input_tokens)
            except SkillPatchInputTooLarge:
                continue
            if context.base_version == skill["version"] and context.base_text == skill["content"]:
                input_text = context.prompt
                patch_bases[skill["skill_id"]] = (context.base_version, context.base_text)
    with closing(connect(db_path, create=False)) as conn:
        if tokens_used_today(conn, cfg.timezone) >= cfg.review.daily_token_budget:
            report.stopped = "budget"
            return report
    measured = _Measured(provider)
    try:
        raw = measured.complete(input_text)
        result = validate_response(strip_code_fence(raw), digest_id=interval, project_id=project_id,
                                   input_text=input_text, max_input_tokens=cfg.review.review_max_input_tokens)
        for proposal in result.proposals:
            if proposal.type == "memory" and proposal.target_id is not None:
                raise InvalidReviewResponse("unsupported_proposal")
            if proposal.type == "skill_new":
                _validate_skill_candidate(proposal.candidate_text)
            elif proposal.type == "skill_patch":
                base = patch_bases.get(proposal.target_id)
                if base is None:
                    raise InvalidReviewResponse("skill_patch_base_missing")
                _validate_skill_candidate(proposal.candidate_text)
                from .review.skill_patch import SkillPatchContext, make_skill_patch_candidate
                try:
                    make_skill_patch_candidate(SkillPatchContext(proposal.target_id, base[0], base[1], ""),
                                               proposal.candidate_text)
                except ValueError:
                    raise InvalidReviewResponse("invalid_skill_patch") from None
        report.processed = 1
        report.input_tokens, report.output_tokens, report.elapsed_ms = measured.input_tokens, measured.output_tokens, measured.elapsed_ms
        with closing(connect(db_path, create=False)) as conn, write_transaction(conn):
            if retry_request_id is None:
                conn.execute("UPDATE chat_learn_jobs SET state='completed',result=? WHERE job_id=?",
                             (result.action, job_id))
            else:
                from .chat.requeue import valid_request
                if not valid_request(conn, retry_request_id, job_id):
                    raise ValueError('retry source changed')
            for proposal in result.proposals:
                candidate_norm = normalize_statement(proposal.candidate_text) if proposal.type == "memory" else proposal.candidate_text
                existing = None
                if proposal.type == "memory":
                    existing = next((row for row in conn.execute(
                        "SELECT memory_id,statement FROM memory_entries WHERE scope=? AND status='published'", (project_id,))
                        if normalize_statement(row["statement"]) == candidate_norm), None)
                proposal_id = "chat-proposal:" + sha256_hex(f"{interval}|{proposal.type}|{proposal.target_id or ''}|{proposal.candidate_text}")[:16]
                if existing:
                    conn.execute("INSERT OR IGNORE INTO chat_learn_proposals VALUES (?,?,?,NULL,?,?,?,'duplicate',?)",
                                 (proposal_id, job_id, existing[0], project_id, proposal.summary, proposal.candidate_text, now_iso()))
                    report.duplicate += 1
                    continue
                from .store.knowledge import publish_chat_candidate
                status, kid, version = publish_chat_candidate(
                    conn, proposal=proposal, project_id=project_id, log_id=log_id,
                    start_seq=start_seq, end_seq=end_seq, redactor=redactor,
                    provider=measured.origin()[0], model=measured.origin()[1], effort=measured.origin()[2],
                    expected_base_version=patch_bases.get(proposal.target_id, (None,))[0]
                    if proposal.type == "skill_patch" else None)
                if status == "duplicate":
                    report.duplicate += 1
                elif status == "approved":
                    report.published += 1
                else:
                    report.failed += 1
                    report.failures[status] = report.failures.get(status, 0) + 1
                conn.execute("INSERT OR IGNORE INTO chat_learn_proposals VALUES (?,?,?,?,?,?,?,?,?)",
                             (proposal_id, job_id, kid, version, project_id, proposal.summary,
                              proposal.candidate_text, status, now_iso()))
            if retry_request_id is None:
                _record_conn(conn, "learn", f"chat-job:{job_id}", report.input_tokens, report.output_tokens,
                             0, report.elapsed_ms)
            else:
                from .chat.requeue import finish
                finish(conn, retry_request_id, 'failed' if report.failed else 'completed',
                       json.dumps({'action': result.action, 'published': report.published,
                                   'duplicate': report.duplicate, 'failed': report.failed}, separators=(',', ':')),
                       report.input_tokens, report.output_tokens, 0, report.elapsed_ms)
        report.no_learn = int(not result.proposals)
        report.stopped = "limit"
    except Exception as exc:
        usage_limit = isinstance(exc, ProviderUsageLimit)
        report.failed = 0 if usage_limit else 1
        if not usage_limit:
            report.failures[type(exc).__name__] = 1
        report.stopped = "usage_limit" if usage_limit else ("provider_error" if isinstance(exc, ProviderError) else "validation_error")
        with closing(connect(db_path, create=False)) as conn, write_transaction(conn):
            if retry_request_id is None:
                conn.execute("UPDATE chat_learn_jobs SET state=?,result=? WHERE log_id=? AND start_seq=? AND end_seq=?",
                             ("queued" if usage_limit else "failed", type(exc).__name__, log_id, start_seq, end_seq))
                _record_conn(conn, "learn", f"chat-job:{job_id}:{'usage_limit' if usage_limit else 'failed'}",
                             measured.input_tokens, measured.output_tokens, 0 if usage_limit else 1, measured.elapsed_ms)
            else:
                from .chat.requeue import finish
                finish(conn, retry_request_id, 'usage_limit' if usage_limit else 'failed', type(exc).__name__,
                       measured.input_tokens, measured.output_tokens, 0 if usage_limit else 1, measured.elapsed_ms,
                       complete=not usage_limit)
    return report


def run_chat_candidate_learn(db_path: Path | str, cfg: Config, provider: Provider, redactor, *,
                            candidate_id: str, log_id: str, message_ids: list[str] | tuple[str, ...],
                            start_seq: int, end_seq: int, rendered_view: str,
                            view_candidate_id: str, view_message_ids_hash: str,
                            retry_request_id: int | None = None) -> LearnReport:
    """Learn from an already rendered, exact triage candidate (caller owns rendering)."""
    from .chat.segment import MAX_SEGMENT_CHARS, ensure_schema
    from .chat.candidate_view import ensure_schema as ensure_candidate_view_schema
    if (not isinstance(candidate_id, str) or not candidate_id or not isinstance(message_ids, (list, tuple))
            or not message_ids or any(not isinstance(item, str) or not item for item in message_ids)
            or len(set(message_ids)) != len(message_ids) or not isinstance(rendered_view, str)
            or len(rendered_view) > MAX_SEGMENT_CHARS or start_seq < 0 or end_seq < start_seq
            or view_candidate_id != candidate_id):
        raise ValueError("invalid chat candidate")
    report = LearnReport()
    job_key = "candidate-job:" + sha256_hex(candidate_id)
    with closing(connect(db_path, create=False)) as conn:
        ensure_schema(conn)
        ensure_candidate_view_schema(conn)
        project = conn.execute("SELECT project FROM logs WHERE log_id=?", (log_id,)).fetchone()
        encoded_ids = json.dumps(list(message_ids), ensure_ascii=False, separators=(",", ":"))
        identities_hash = sha256_hex(encoded_ids)
        candidate = conn.execute("SELECT * FROM chat_triage_candidates WHERE candidate_id=?",
                                 (candidate_id,)).fetchone()
        if retry_request_id is not None:
            from .chat.requeue import request_snapshot
            snapshot = request_snapshot(conn, retry_request_id)
            candidate = snapshot.get('candidate') if snapshot else None
            if candidate is not None and candidate.get('candidate_id') != candidate_id:
                candidate = None
        try:
            view_record = conn.execute("SELECT candidate_id,message_ids_hash,rendered_view_hash,source_content_hash FROM chat_candidate_views WHERE candidate_id=?",
                                       (candidate_id,)).fetchone()
        except sqlite3.Error:
            view_record = None
        current_view_hash = sha256_hex(rendered_view)
        id_marks = ",".join("?" for _ in message_ids)
        current_rows = conn.execute(f"""SELECT m.source_uid,b.body FROM messages m
            JOIN message_bodies b ON b.body_id=m.body_id WHERE m.log_id=? AND m.source_id=?
            AND m.seq BETWEEN ? AND ? AND m.source_uid IN ({id_marks}) ORDER BY m.seq""",
            (log_id, candidate["source_id"] if candidate is not None else "", start_seq, end_seq, *message_ids)).fetchall()
        current_ids = [row["source_uid"] for row in current_rows]
        current_content_hash = sha256_hex(json.dumps([row["body"] for row in current_rows], ensure_ascii=False, separators=(",", ":")))
        if (project is None or not project[0] or candidate is None or candidate["log_id"] != log_id
                or int(candidate["start_seq"]) != start_seq or int(candidate["end_seq"]) != end_seq
                or not candidate["source_id"] or candidate["message_ids_json"] != encoded_ids
                or candidate["message_ids_hash"] != identities_hash
                or current_ids != list(message_ids) or view_message_ids_hash != identities_hash
                or view_record is None or view_record["candidate_id"] != candidate_id
                or view_record["message_ids_hash"] != identities_hash
                or view_record["rendered_view_hash"] != current_view_hash
                or view_record["source_content_hash"] != current_content_hash):
            report.failed, report.stopped = 1, "invalid_candidate"
            return report
        if retry_request_id is None:
            conn.execute("INSERT OR IGNORE INTO chat_learn_jobs(log_id,start_seq,end_seq,state,created_at) VALUES(?,0,0,'queued',?)",
                         (job_key, now_iso()))
        row = conn.execute("SELECT job_id FROM chat_learn_jobs WHERE log_id=? AND start_seq=0 AND end_seq=0", (job_key,)).fetchone()
        if row is None:
            report.failed, report.stopped = 1, 'invalid_retry_source'
            return report
        job_id = row[0]
        if retry_request_id is not None:
            from .chat.requeue import valid_request
            if not valid_request(conn, retry_request_id, job_id):
                report.failed, report.stopped = 1, 'invalid_retry_source'
                return report
        elif conn.execute("SELECT state FROM chat_learn_jobs WHERE job_id=?", (job_id,)).fetchone()[0] == "completed":
            report.stopped = "idle"
            return report
        evidence = fingerprint = None
        if retry_request_id is None:
            from .chat.requeue import ensure_schema as ensure_retry_schema, make_snapshot, binding
            ensure_retry_schema(conn)
            job = conn.execute('SELECT * FROM chat_learn_jobs WHERE job_id=?', (job_id,)).fetchone()
            evidence = make_snapshot(conn, job, candidate_override=dict(candidate))
            fingerprint = binding(conn, job, candidate_override=dict(candidate))
        input_text = f"project_id: {project[0]}\ncandidate_id: {candidate_id}\nmessage_ids: {json.dumps(list(message_ids),ensure_ascii=False)}\nchat_view:\n{rendered_view}\n"
        if estimate_tokens(input_text) > cfg.review.review_max_input_tokens:
            report.failed, report.stopped = 1, "input_limit"
            return report
        input_text = revoked_section(conn, project[0], input_text, cfg.review.review_max_input_tokens)
        input_text = published_section(conn, project[0], input_text, cfg.review.review_max_input_tokens)
    with closing(connect(db_path, create=False)) as conn:
        if tokens_used_today(conn, cfg.timezone) >= cfg.review.daily_token_budget:
            report.stopped = "budget"
            return report
    measured = _Measured(provider)
    try:
        result = validate_response(strip_code_fence(measured.complete(input_text)), digest_id=candidate_id,
                                   project_id=project[0], input_text=input_text,
                                   max_input_tokens=cfg.review.review_max_input_tokens)
        for proposal in result.proposals:
            if proposal.type == "memory" and proposal.target_id is not None:
                raise InvalidReviewResponse("unsupported_proposal")
            if proposal.type in ("skill_new", "skill_patch"):
                _validate_skill_candidate(proposal.candidate_text)
        with closing(connect(db_path, create=False)) as conn, write_transaction(conn):
            if retry_request_id is None:
                conn.execute("UPDATE chat_learn_jobs SET state='completed',result=? WHERE job_id=?", (result.action, job_id))
            else:
                from .chat.requeue import valid_request
                if not valid_request(conn, retry_request_id, job_id):
                    raise ValueError('retry source changed')
            for proposal in result.proposals:
                proposal_id = "chat-proposal:" + sha256_hex(f"{candidate_id}|{proposal.type}|{proposal.target_id or ''}|{proposal.candidate_text}")[:16]
                from .store.knowledge import publish_chat_candidate
                status, kid, version = publish_chat_candidate(
                    conn, proposal=proposal, project_id=project[0], log_id=log_id, start_seq=start_seq, end_seq=end_seq,
                    redactor=redactor, provider=measured.origin()[0], model=measured.origin()[1], effort=measured.origin()[2],
                    candidate_id=candidate_id, message_ids=message_ids)
                conn.execute("INSERT OR IGNORE INTO chat_learn_proposals VALUES (?,?,?,?,?,?,?,?,?)",
                             (proposal_id,job_id,kid,version,project[0],proposal.summary,proposal.candidate_text,status,now_iso()))
                report.published += status == "approved"
                report.duplicate += status == "duplicate"
                report.failed += status not in ("approved", "duplicate")
            report.processed = 1
            report.no_learn = int(not result.proposals)
            report.input_tokens, report.output_tokens, report.elapsed_ms = measured.input_tokens, measured.output_tokens, measured.elapsed_ms
            if retry_request_id is None:
                _record_conn(conn, "learn", f"candidate:{candidate_id}", measured.input_tokens, measured.output_tokens, 0, measured.elapsed_ms)
                from .chat.requeue import capture_candidate_evidence
                capture_candidate_evidence(conn, job_id, conn.execute('SELECT last_insert_rowid()').fetchone()[0], evidence, fingerprint)
            else:
                from .chat.requeue import finish
                finish(conn, retry_request_id, 'failed' if report.failed else 'completed',
                       json.dumps({'action': result.action, 'published': report.published,
                                   'duplicate': report.duplicate, 'failed': report.failed}, separators=(',', ':')),
                       measured.input_tokens, measured.output_tokens, 0, measured.elapsed_ms)
        report.stopped = "limit"
    except Exception as exc:
        usage_limit = isinstance(exc, ProviderUsageLimit)
        report.failed = 0 if usage_limit and retry_request_id is not None else 1
        if report.failed:
            report.failures[type(exc).__name__] = 1
        report.stopped = 'usage_limit' if usage_limit and retry_request_id is not None else ("provider_error" if isinstance(exc, ProviderError) else "validation_error")
        report.input_tokens, report.output_tokens, report.elapsed_ms = measured.input_tokens, measured.output_tokens, measured.elapsed_ms
        with closing(connect(db_path, create=False)) as conn, write_transaction(conn):
            if retry_request_id is None:
                conn.execute("UPDATE chat_learn_jobs SET state='failed',result=? WHERE job_id=?", (type(exc).__name__,job_id))
                _record_conn(conn, "learn", f"candidate:{candidate_id}:failed", measured.input_tokens,
                             measured.output_tokens, 1, measured.elapsed_ms)
                from .chat.requeue import capture_candidate_evidence
                capture_candidate_evidence(conn, job_id, conn.execute('SELECT last_insert_rowid()').fetchone()[0], evidence, fingerprint)
            else:
                from .chat.requeue import finish
                finish(conn, retry_request_id, 'usage_limit' if usage_limit else 'failed', type(exc).__name__,
                       measured.input_tokens, measured.output_tokens, 0 if usage_limit else 1, measured.elapsed_ms,
                       complete=not usage_limit)
    return report


def _record_conn(conn, kind: str, ref: str, inp: int, out: int, retries: int, elapsed_ms: int) -> None:
    conn.execute("""INSERT INTO audit_metrics(job_kind,job_ref,input_tokens,output_tokens,retries,elapsed_ms,cpu_ms,recorded_at)
        VALUES (?,?,?,?,?,?,NULL,?)""", (kind, ref, inp, out, retries, elapsed_ms, now_iso()))


REVOKED_MAX_ITEMS = 5
REVOKED_MAX_CHARS = 300


def _flat(text: object) -> str:
    return " ".join(str(text or "").split())[:REVOKED_MAX_CHARS]


def revoked_section(conn, project_id: str, base: str, max_input_tokens: int) -> str:
    """取り消し済みの知識（文と最新の理由）を新しい順に最大5件 入力へ加える節。

    digest を優先し 上限（max_input_tokens）を超える分は後ろの項目から減らす。
    """
    rows = conn.execute(
        """SELECT m.statement AS text, a.note, a.approval_id FROM approvals a JOIN memory_entries m ON m.memory_id=a.knowledge_id
           WHERE a.action='revoke' AND m.scope=? AND m.status='revoked'
             AND m.version=(SELECT MAX(version) FROM memory_entries WHERE memory_id=m.memory_id)
             AND a.approval_id=(SELECT MAX(approval_id) FROM approvals WHERE knowledge_id=m.memory_id AND action='revoke')
           UNION ALL
           SELECT s.name AS text, a.note, a.approval_id FROM approvals a JOIN skills s ON s.skill_id=a.knowledge_id
           WHERE a.action='revoke' AND s.scope=?
             AND EXISTS (SELECT 1 FROM skill_versions v WHERE v.skill_id=s.skill_id AND v.status='revoked'
                         AND v.version=(SELECT MAX(version) FROM skill_versions WHERE skill_id=s.skill_id))
             AND a.approval_id=(SELECT MAX(approval_id) FROM approvals WHERE knowledge_id=s.skill_id AND action='revoke')
           ORDER BY approval_id DESC LIMIT ?""", (project_id, project_id, REVOKED_MAX_ITEMS)).fetchall()
    header = "\nrevoked_knowledge: 利用者が誤りとして取り消した知識 同じ内容を再び提案しない\n"
    text = base
    for index, row in enumerate(rows):
        item = f"- knowledge: {_flat(row['text'])}\n  reason: {_flat(row['note'])}\n"
        candidate = text + (header if index == 0 else "") + item
        if estimate_tokens(candidate) > max_input_tokens:
            break
        text = candidate
    return text


def published_section(conn, project_id: str, base: str, max_input_tokens: int) -> str:
    """公開中の project knowledge を新しい順に最大20件入力へ加える。"""
    memories = conn.execute(
        """SELECT statement AS text, created_at FROM memory_entries WHERE scope=? AND status='published'
           ORDER BY created_at DESC, memory_id LIMIT ?""", (project_id, PUBLISHED_MAX_ITEMS)).fetchall()
    skills = conn.execute(
        """SELECT s.name AS text, v.created_at FROM skills s JOIN skill_versions v USING(skill_id)
           WHERE s.scope=? AND v.status='published' ORDER BY v.created_at DESC,s.skill_id LIMIT ?""",
        (project_id, PUBLISHED_MAX_ITEMS)).fetchall()
    rows = sorted([*memories, *skills], key=lambda row: row["created_at"], reverse=True)[:PUBLISHED_MAX_ITEMS]
    header = "\npublished_knowledge: 公開済み。同じ意味の内容を再び提案しない\n"
    text = base
    for index, row in enumerate(rows):
        candidate = text + (header if index == 0 else "") + f"- {_flat(row['text'])}\n"
        if estimate_tokens(candidate) > max_input_tokens:
            break
        text = candidate
    return text


def content_key(safe_digest: str) -> str | None:
    """発話・最終報告・操作から作る内容キー。3項目が空・旧形式・JSON でない要約は None（除外の対象外）。"""
    try:
        data = json.loads(safe_digest)
    except (TypeError, ValueError):
        return None
    if not isinstance(data, dict) or not any(k in data for k in ("utterances", "final_report")):
        return None
    view = {k: data.get(k) for k in _CONTENT_KEYS}
    if not any(view.values()):
        return None
    return sha256_hex(json.dumps(view, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def strip_code_fence(raw: str) -> str:
    """全体を囲むコードフェンスだけを外す（中身の検証は validate_response のまま）。"""
    match = _FENCE.match(raw.strip())
    return match.group("body") if match else raw


def has_completed_duplicate(conn, project_id: str, digest_id: str, key: str) -> bool:
    """同じ project の別 digest で 同じ内容キーの job がすでに completed か。"""
    rows = conn.execute(
        """SELECT DISTINCT d.safe_digest FROM digests d JOIN review_jobs j ON j.digest_id=d.digest_id
           WHERE d.project_id=? AND d.digest_id<>? AND j.state='completed'""", (project_id, digest_id)).fetchall()
    return any(content_key(r["safe_digest"]) == key for r in rows)


def _validate_skill_candidate(text: str) -> None:
    from .distribute import validate_skill
    try:
        validate_skill(text)
    except ValueError:
        raise InvalidReviewResponse("invalid_skill_format") from None


def normalize_statement(text: object) -> str:
    """NFKC・連続空白を1つ・前後の空白と末尾の句点（。 .）を除く。"""
    out = " ".join(unicodedata.normalize("NFKC", str(text or "")).split())
    return out.rstrip("。.").strip()


def tokens_used_today(conn, timezone_name: str) -> int:
    """利用者の 1 日（timezone の 0:00 以降）の learn のトークン合計。"""
    row = conn.execute(
        """SELECT COALESCE(SUM(COALESCE(input_tokens,0)+COALESCE(output_tokens,0)),0) FROM audit_metrics
           WHERE job_kind IN ('learn','ct_summary') AND recorded_at >= ?""", (local_day_start_utc(timezone_name, now_iso()),)).fetchone()
    return int(row[0])


def _record(db_path, kind: str, ref: str, inp: int, out: int, retries: int, elapsed_ms: int) -> None:
    with closing(connect(db_path, create=False)) as conn, write_transaction(conn):
        conn.execute(
            """INSERT INTO audit_metrics(job_kind,job_ref,input_tokens,output_tokens,retries,elapsed_ms,cpu_ms,recorded_at)
               VALUES (?,?,?,?,?,?,NULL,?)""", (kind, ref, inp, out, retries, elapsed_ms, now_iso()))


def run_learn(db_path: Path | str, cfg: Config, provider: Provider, redactor, *, limit: int = 5,
              chat_interval: tuple[str, int, int] | None = None, retry_request_id: int | None = None) -> LearnReport:
    """既定は旧digest job。chat_interval 指定時は新chat区間経路だけを実行する。"""
    if chat_interval is not None:
        if len(chat_interval) != 3:
            raise ValueError("chat_interval must be (log_id,start_seq,end_seq)")
        return run_chat_learn(db_path, cfg, provider, redactor, log_id=chat_interval[0],
                              start_seq=chat_interval[1], end_seq=chat_interval[2], retry_request_id=retry_request_id)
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
            key = content_key(row["safe_digest"])
            if key and has_completed_duplicate(conn, row["project_id"], job.digest_id, key):
                measured.duplicate = True
                text = f"project_id: {row['project_id']}\ndigest_id: {job.digest_id}\n"
                ctx.update(digest_id=job.digest_id, project_id=row["project_id"], text=text)
                return text
            text = build_input(job.digest_id, row["project_id"], row["safe_digest"])
            if estimate_tokens(text) > max_input:
                raise InputTooLarge()
            text = revoked_section(conn, row["project_id"], text, max_input)
            text = published_section(conn, row["project_id"], text, max_input)
            patch_bases = {}
            skill_rows = conn.execute(
                """SELECT s.skill_id, v.version, v.content FROM skills s JOIN skill_versions v USING(skill_id)
                   WHERE s.scope=? AND v.status='published' ORDER BY v.created_at DESC,s.skill_id LIMIT ?""",
                (row["project_id"], PUBLISHED_MAX_ITEMS)).fetchall()
            for skill in skill_rows:
                try:
                    candidate = prepare_skill_patch_context(
                        conn, target_id=skill["skill_id"],
                        prompt=text + f"\\nExisting skill update target: {skill['skill_id']} v{skill['version']}",
                        max_input_tokens=max_input)
                except SkillPatchInputTooLarge:
                    continue
                if candidate.base_version != skill["version"] or candidate.base_text != skill["content"]:
                    continue
                if estimate_tokens(candidate.prompt) <= max_input:
                    text = candidate.prompt
                    patch_bases[skill["skill_id"]] = (skill["version"], skill["content"])
        ctx.update(digest_id=job.digest_id, project_id=row["project_id"], text=text,
                   patch_bases=patch_bases if 'patch_bases' in locals() else {})
        return text

    def validate(raw: str):
        result = validate_response(strip_code_fence(raw), digest_id=ctx["digest_id"], project_id=ctx["project_id"],
                                   input_text=ctx["text"], max_input_tokens=max_input)
        for proposal in result.proposals:
            if proposal.scope != ctx["project_id"]:
                raise InvalidReviewResponse("unsupported_proposal")
            if proposal.type == "memory":
                if proposal.target_id is not None:
                    raise InvalidReviewResponse("unsupported_proposal")
            elif proposal.type == "skill_new":
                _validate_skill_candidate(proposal.candidate_text)
            elif proposal.type == "skill_patch":
                base = ctx.get("patch_bases", {}).get(proposal.target_id)
                if base is None:
                    raise InvalidReviewResponse("skill_patch_base_missing")
                _validate_skill_candidate(proposal.candidate_text)
                from .review.skill_patch import (SkillPatchContext, SkillPatchInputTooLarge,
                                                 make_skill_patch_candidate)
                try:
                    make_skill_patch_candidate(SkillPatchContext(proposal.target_id, base[0], base[1], ""),
                                               proposal.candidate_text)
                except ValueError:
                    raise InvalidReviewResponse("invalid_skill_patch") from None
            else:
                raise InvalidReviewResponse("unsupported_proposal")
        return result

    def persist(conn, job: ReviewJob, result) -> None:
        seen = {normalize_statement(r["statement"]) for r in conn.execute(
            "SELECT statement FROM memory_entries WHERE scope=? AND status='published'", (ctx["project_id"],))}
        ctx["dups"] = ctx["new"] = 0
        for p in result.proposals:
            norm = normalize_statement(p.candidate_text)
            if p.type == "memory" and norm in seen:
                ctx["dups"] += 1
                continue
            if p.type == "memory":
                seen.add(norm)
            ctx["new"] += 1
            if p.type == "skill_patch":
                base_version, _ = ctx["patch_bases"][p.target_id]
                save_skill_patch_candidate(
                    conn, job_id=job.job_id, target_id=p.target_id, base_version=base_version,
                    candidate_text=p.candidate_text, scope=p.scope, summary=p.summary,
                    evidence_refs=(job.digest_id,), redactor=redactor, uncertainties=p.uncertainties)
                continue
            proposal_id = "proposal:" + sha256_hex(f"{job.idempotency_key}|{p.type}|{p.target_id or ''}|{p.candidate_text}")[:16]
            target_id = p.target_id
            if p.type == "skill_new":
                target_id = "skill-" + sha256_hex(f"{job.idempotency_key}|{p.candidate_text}")[:16]
            evidence = json.dumps({"digest_id": job.digest_id, "evidence_refs": [job.digest_id]},
                                  ensure_ascii=False, separators=(",", ":"))
            conn.execute(
                """INSERT INTO knowledge_proposals
                   (proposal_id, job_id, type, target_id, base_version, scope, summary, candidate_text, evidence_json, uncertainties, state, created_at)
                   VALUES (?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, 'draft', ?)
                   ON CONFLICT(proposal_id) DO NOTHING""",
                (proposal_id, job.job_id, p.type, target_id, p.scope, p.summary, p.candidate_text, evidence,
                 json.dumps(list(p.uncertainties), ensure_ascii=False), now_iso()))

    budget = cfg.review.daily_token_budget
    budget_exempt = getattr(provider, "name", None) == "apple-fm"
    audit_kind = "apple_fm_learn" if budget_exempt else "learn"
    model_calls = provider_errors = 0
    failed_job_ids: set[int] = set()
    while model_calls < limit and report.processed < limit + EXTRA_DUPLICATE_JOBS:
        with closing(connect(db_path, create=False)) as conn:
            if not budget_exempt and tokens_used_today(conn, cfg.timezone) >= budget:
                report.stopped = "budget"
                break
        measured.reset()
        ctx.clear()
        result = process_next_review(db_path, measured, prompt_for, validate, persist,
                                     nice=cfg.nice, redactor=redactor, origin=measured.origin,
                                     exclude_job_ids=frozenset(failed_job_ids))
        if result.state in ("idle", "pending"):
            report.stopped = "idle"
            break
        if measured.usage_limit and result.job_id:
            with closing(connect(db_path, create=False)) as conn:
                requeue_after_usage_limit(conn, result.job_id, error_code=measured.error_kind)
            report.input_tokens += measured.input_tokens
            report.output_tokens += measured.output_tokens
            _record(db_path, audit_kind, f"job:{result.job_id}:usage_limit", measured.input_tokens,
                    measured.output_tokens, 0, measured.elapsed_ms)
            report.stopped = "usage_limit"
            break
        report.processed += 1
        if measured.called:
            model_calls += 1
        outcome = "failed"
        if result.state == "completed" and measured.duplicate:
            outcome = "duplicate"
            report.duplicate += 1
        elif result.state == "completed":
            if result.value.proposals:
                with closing(connect(db_path, create=False)) as conn:
                    approved = conn.execute(
                        "SELECT COUNT(*) FROM knowledge_proposals WHERE job_id=? AND state='approved'",
                        (result.job_id,)).fetchone()[0]
                dups = ctx.get("dups", 0)
                outcome = "published" if approved else ("duplicate" if dups and not ctx.get("new") else "failed")
                report.published += approved
                report.duplicate += dups
            else:
                outcome = "no_learn"
        if outcome == "no_learn":
            report.no_learn += 1
        elif outcome == "failed":
            if result.job_id is not None:
                failed_job_ids.add(result.job_id)
            report.failed += 1
            kind = measured.error_kind or ("validation" if result.state == "quarantined" else result.state)
            report.failures[kind] = report.failures.get(kind, 0) + 1
        report.input_tokens += measured.input_tokens
        report.output_tokens += measured.output_tokens
        _record(db_path, audit_kind, f"job:{result.job_id}:{outcome}", measured.input_tokens,
                measured.output_tokens, 0 if outcome != "failed" else 1, measured.elapsed_ms)
        if measured.called:
            provider_errors = provider_errors + 1 if measured.error_kind else 0
        if provider_errors >= MAX_PROVIDER_ERRORS:
            report.stopped = "provider_error"
            break
    report.elapsed_ms = int((time.monotonic() - started) * 1000)
    _record(db_path, "apple_fm_learn_run" if budget_exempt else "learn_run",
            f"published={report.published} no_learn={report.no_learn} failed={report.failed}"
            f" duplicate={report.duplicate}",
            report.input_tokens, report.output_tokens, 0, report.elapsed_ms)
    return report
