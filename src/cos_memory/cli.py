"""COS Memory CLI (6 core commands): chat, learn, knowledge, hook, schedule, backup.

終了コード：0 成功 / 1 想定外のエラー / 2 設定の誤り / 3 ロック中 / 4 予算超過
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import sqlite3
import sys
import traceback
from contextlib import closing
from pathlib import Path
from typing import Callable
import unicodedata

from . import __version__
from .config import Config, ConfigError, Paths, load_config, resolve_paths, validate_home
from .function_select import select_function
from .normalize.redact import Redactor, load_key
from .providers import PROVIDER_NAMES as PROVIDER_CHOICES, resolve_selection
from .store.db import LockBusy, WriterLock, connect, write_transaction
from .store.migrate import SCHEMA_VERSION, SchemaError, current_version, ensure_schema
from .util import now_iso

EXIT_OK, EXIT_ERROR, EXIT_CONFIG, EXIT_LOCKED, EXIT_BUDGET = 0, 1, 2, 3, 4
KEY_BYTES = 32
SETUP_DOC = "docs/orchestrator/cos-orchestrator-setup.md"
_SEARCH_TOKEN = re.compile(r"[a-zA-Z0-9]+|[\u3040-\u30ff\u3400-\u9fff]{2,}")
MAX_UNCERTAINTIES = 3
MAX_UNCERTAINTY_CHARS = 150


class UnknownKnowledge(Exception):
    """存在しない知識 id（設定ではなく指定の誤り 終了コード 2）。"""

    def __str__(self) -> str:
        return f"知識 id {self.args[0]} は無い（cos knowledge list で確認）"


class BackupError(Exception):
    """移行前の控えを作れない（移行しない 終了コード 1）。"""


def _positive_int(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"整数でない: {text!r}") from None
    if value < 1:
        raise argparse.ArgumentTypeError(f"1 以上でなければならない: {value}")
    return value


def _require_home(paths: Paths) -> None:
    validate_home(paths.home)


def _require_config(paths: Paths, *, require_projects: bool = False) -> Config:
    _require_home(paths)
    if not paths.config.is_file():
        raise ConfigError(f"{paths.config} が無い（{SETUP_DOC} を参照して作成してください）")
    return load_config(paths.config, require_projects=require_projects)


def _ensure_redact_key(paths: Paths) -> None:
    if os.path.lexists(paths.redact_key):
        return
    try:
        fd = os.open(paths.redact_key, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        return
    try:
        os.write(fd, secrets.token_bytes(KEY_BYTES))
        os.fsync(fd)
    finally:
        os.close(fd)


def _write_backup(conn, dest: Path) -> None:
    """SQLite backup API で dest（新規 0600）へ控えを作る。既存は上書きしない。"""
    if not dest.parent.is_dir():
        raise ConfigError(f"出力先のディレクトリが無い: {dest.parent}")
    try:
        os.close(os.open(dest, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    except FileExistsError:
        raise ConfigError(f"既に存在する（上書きしない）: {dest}") from None
    out = sqlite3.connect(str(dest))
    try:
        conn.backup(out)
    except BaseException:
        out.close()
        dest.unlink(missing_ok=True)
        raise
    out.close()
    os.chmod(dest, 0o600)


def _backup_before_migration(paths: Paths, conn) -> Path:
    import time
    try:
        if not paths.backups.exists():
            paths.backups.mkdir(mode=0o700)
            os.chmod(paths.backups, 0o700)
        stamp = time.strftime("companion-%Y%m%dT%H%M%SZ", time.gmtime())
        dest = paths.backups / f"{stamp}.sqlite3"
        n = 0
        while dest.exists() or dest.is_symlink():
            n += 1
            dest = paths.backups / f"{stamp}-{n}.sqlite3"
        _write_backup(conn, dest)
    except Exception as exc:  # noqa: BLE001
        raise BackupError(type(exc).__name__) from None
    return dest


def _ensure_schema_with_backup(paths: Paths, conn):
    version = current_version(conn)
    if version is not None and version < SCHEMA_VERSION:
        _backup_before_migration(paths, conn)
    return ensure_schema(conn)


def _init_db_locked(paths: Paths) -> None:
    if paths.db.is_symlink():
        raise ConfigError(f"DB パスがシンボリックリンクのため開かない: {paths.db}")
    conn = connect(paths.db, create=True)
    try:
        os.chmod(paths.db, 0o600)
        ensure_schema(conn)
    finally:
        conn.close()


def _open_db(paths: Paths, *, query_only: bool = False):
    if paths.db.is_symlink():
        raise ConfigError(f"DB パスがシンボリックリンクのため開かない: {paths.db}")
    if not paths.db.exists():
        if query_only:
            with WriterLock(paths.lock):
                if not paths.db.exists():
                    _init_db_locked(paths)
        else:
            _init_db_locked(paths)
    conn = connect(paths.db, query_only=query_only, create=False)
    try:
        if query_only:
            version = current_version(conn)
            if version is None or version < SCHEMA_VERSION:
                conn.close()
                with WriterLock(paths.lock):
                    migrating = connect(paths.db, create=False)
                    try:
                        _ensure_schema_with_backup(paths, migrating)
                    finally:
                        migrating.close()
                conn = connect(paths.db, query_only=True, create=False)
        else:
            _ensure_schema_with_backup(paths, conn)
    except BaseException:
        conn.close()
        raise
    return conn


def _open_db_as_is(paths: Paths):
    if not paths.db.exists():
        with WriterLock(paths.lock):
            if not paths.db.exists():
                _init_db_locked(paths)
    return connect(paths.db, query_only=True, create=False)


def _redactor(paths: Paths) -> Redactor:
    _ensure_redact_key(paths)
    try:
        return Redactor(load_key(paths.redact_key))
    except ValueError as exc:
        raise ConfigError(str(exc)) from None


def _print_kv(label: str, fields: dict) -> None:
    print(f"{label}: " + " ".join(f"{k}={v}" for k, v in fields.items()))


# --- chat (sync | view | mcp) ----------------------------------------------------------------------

def _format_chat_sync_line(results: list[dict]) -> str:
    if not results:
        return "chat sync:"
    parts: list[str] = []
    unchanged = 0
    deferred = 0
    for item in results:
        pending = item.get("pending")
        added = int(item.get("added") or 0)
        if pending is None:
            deferred += 1
        elif added > 0 or pending > 0:
            label = item.get("log_id")
            if not label:
                source_key = item.get("source_key") or ""
                label = source_key.partition(":")[0] or "source"
            parts.append(f"{label}+{added} pending={pending}")
        else:
            unchanged += 1
    if unchanged:
        parts.append(f"unchanged={unchanged}")
    if deferred:
        parts.append(f"deferred={deferred}")
    return "chat sync: " + " ".join(parts)


def cmd_chat_sync(args: argparse.Namespace) -> int:
    del args
    paths = resolve_paths()
    cfg = _require_config(paths, require_projects=False)
    try:
        from .chat.ingest import discover_sources, sync
        from .chat.store import ensure_schema as ensure_chat_schema
        sources = discover_sources(Path.home(), cfg)
        with WriterLock(paths.lock):
            conn = _open_db(paths)
            try:
                ensure_chat_schema(conn)
                redactor = _redactor(paths)
                results = sync(conn, sources, redactor, projects=cfg.projects, time_budget_seconds=2.0,
                               hermes_sources=cfg.conversation.hermes_sources)
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
            finally:
                conn.close()
    except (ValueError, OSError, sqlite3.Error) as exc:
        print(f"chat sync: failed without committing: {type(exc).__name__}", file=sys.stderr)
        return EXIT_ERROR
    print(_format_chat_sync_line(results))
    return EXIT_OK


def cmd_chat_mcp(args: argparse.Namespace) -> int:
    paths = resolve_paths()
    cfg = _require_config(paths, require_projects=False)
    try:
        from .chat.mcp import MemoryMCP, serve
        from .chat.scope_mcp import _LockedServer, open_mcp_db
        conn = open_mcp_db(paths)
        try:
            row = conn.execute("SELECT project FROM logs WHERE log_id=?", (args.log,)).fetchone()
            if row is None:
                raise ValueError("unknown session log")
            project = row["project"] if hasattr(row, "keys") else row[0]
        except BaseException:
            conn.close()
            raise
        access = "full" if cfg.access == "full" else "project"
        server = _LockedServer(MemoryMCP(conn, own_log=args.log, scope=access, project=project), paths.lock)
        try:
            serve(server)  # type: ignore[arg-type]
        finally:
            conn.close()
    except (ValueError, OSError, sqlite3.Error) as exc:
        print(f"chat mcp: failed: {type(exc).__name__}", file=sys.stderr)
        return EXIT_ERROR
    return EXIT_OK


def _chat_summary_callbacks(cfg: Config):
    selected = select_function("ct_summary", cfg)
    local_fm = selected.provider == "apple-fm" and selected.model == "fm/system" and selected.effort in (None, "off")
    state = {"resolved": False, "provider": None}

    def summarize(lines):
        if not state["resolved"]:
            from .review.provider import make_provider
            if local_fm:
                from .chat.apple_fm import AppleFmProvider, FallbackSummaryProvider
                provider = FallbackSummaryProvider(AppleFmProvider(), make_provider("pi", purpose="conversation_summary"))
                provider.fallback_gate = lambda: bool(getattr(summarize, "fallback_allowed", False))
                state["provider"] = provider
            else:
                state["provider"] = make_provider(selected.provider, model=selected.model,
                                                   effort=selected.effort, purpose="conversation_summary")
            state["resolved"] = True
        provider = state["provider"]
        if provider is None:
            from .chat.view import SummaryNotInvoked
            raise SummaryNotInvoked("summary provider unavailable")
        prompt = ("Summarize these adjacent conversation lines in Japanese or their original language. "
                  "Preserve useful facts, be concise, and keep the result within 512 UTF-8 bytes.\n" + "\n".join(lines))
        summarize.last_usage = None
        summarize.last_fm_failure_kind = None
        usage_cleared = True
        for active_provider in (provider, getattr(provider, "primary", None), getattr(provider, "fallback", None)):
            if active_provider is not None:
                try:
                    active_provider.last_usage = None
                except (AttributeError, TypeError):
                    usage_cleared = False
        try:
            response = provider.complete(prompt)
        except Exception:
            summarize.last_usage = getattr(provider, "last_usage", None) if usage_cleared else None
            fm_failure = getattr(provider, "last_fm_failure_kind", None)
            summarize.last_fm_failure_kind = None if fm_failure in (None, "none") else fm_failure
            raise
        usage = getattr(provider, "last_usage", None) if usage_cleared else None
        summarize.last_usage = usage
        summarize.last_fm_failure_kind = getattr(provider, "last_fm_failure_kind", None) or "none"
        usage_tokens = sum(usage) if isinstance(usage, tuple) and len(usage) == 2 and all(
            isinstance(value, int) and not isinstance(value, bool) and value >= 0 for value in usage) else None
        from .chat.view import SummaryResult
        exempt = getattr(provider, "last_exempt", getattr(provider, "budget_exempt", False)) is True
        known = isinstance(getattr(provider, "name", None), str) and bool(provider.name)
        return SummaryResult(response, usage_tokens, provider_known=known, budget_exempt=exempt)

    summarize.budget_exempt = local_fm

    def reserve(lines):
        prompt = ("Summarize these adjacent conversation lines in Japanese or their original language. "
                  "Preserve useful facts, be concise, and keep the result within 512 UTF-8 bytes.\n" + "\n".join(lines))
        return len(prompt.encode("utf-8")) + 512

    return summarize, reserve


def cmd_chat_view(args: argparse.Namespace) -> int:
    paths = resolve_paths()
    cfg = _require_config(paths, require_projects=False)
    try:
        with WriterLock(paths.lock):
            conn = _open_db(paths)
            try:
                from .chat.view import SummaryNotInvoked, build_view
                if conn.execute("SELECT 1 FROM logs WHERE log_id=?", (args.log,)).fetchone() is None:
                    raise ValueError("unknown session log")
                try:
                    summarize, reserve_summary = _chat_summary_callbacks(cfg)
                except Exception:
                    def summarize(_lines):
                        raise SummaryNotInvoked("summary provider unavailable")

                    def reserve_summary(lines):
                        return len("\n".join(lines).encode("utf-8")) + 512
                result = build_view(conn, args.log, args.budget, summarize=summarize,
                                    reserve_tokens=reserve_summary, daily_token_limit=200_000)
                conn.commit()
            finally:
                conn.close()
    except (ValueError, OSError, sqlite3.Error) as exc:
        print(f"chat view: failed: {type(exc).__name__}", file=sys.stderr)
        return EXIT_ERROR
    warning_text = {
        "no_summary_provider_available": "要約Providerが無いため未要約行を表示します",
        "summary_provider_failed": "要約Providerが失敗したため未要約行を表示します",
        "summary_provider_unavailable": "要約Providerが無いため未要約行を表示します",
        "daily_summary_budget_insufficient_for_reservation": "要約日次枠の残量が保守的予約に足りないため未要約行を表示します",
        "actual_summary_usage_exceeded_budget": "実usageが残量を超えたため消費を記録し当日以後の要約を停止しました",
        "failed_summary_usage_unknown_reserved": "失敗時usage不明のため予約量を消費として計上しました",
        "summary_usage_unknown_reserved": "実行役またはusageが不明のため保守的予約を消費として計上しました",
        "summary_usage_estimated_from_utf8_upper_bound": "usage不明の成功をUTF-8 byte上界で見積もり計上しました",
        "summary_usage_local_fm_exempt": "Apple FMは日次サブスクリプション枠から除外し推定usageを別記録しました",
        "summary_usage_bound_unavailable": "安全なusage上界を設定できないため要約を実行しません",
    }
    for warning in sorted(set(result.get("summary_warnings", ()))):
        print("chat view: " + warning_text.get(warning, "要約できないため未要約行を表示します"), file=sys.stderr)
    print(result["text"])
    return EXIT_OK


# --- learn -----------------------------------------------------------------------------------------


def _run_chat_learn_cli(paths: Paths, cfg: Config, provider, redactor: Redactor, limit: int):
    from .chat.candidate_view import build_candidate_view
    from .chat.ingest import discover_sources, sync
    from .chat.requeue import (binding, finish as finish_retry, make_snapshot,
                               pending as pending_retries, request_reason, request_snapshot,
                               source_identity, valid_request)
    from .chat.segment import ensure_schema as ensure_segment_schema, extract_triage_candidates, triage_intervals
    from .chat.store import ensure_schema as ensure_chat_schema
    from .chat.view import MAX_SUMMARY_CALLS_PER_LEARN, SummaryNotInvoked, build_view
    from .learn import LearnReport, run_chat_candidate_learn, run_chat_learn

    conn = _open_db(paths)
    try:
        ensure_chat_schema(conn)
        ensure_segment_schema(conn)
        retry_rows = pending_retries(conn)
        sources = discover_sources(Path.home(), cfg)
        sync_reports = sync(conn, sources, redactor, projects=cfg.projects, time_budget_seconds=2.0,
                            hermes_sources=cfg.conversation.hermes_sources)
        pending_sources = {item["source_key"] for item in sync_reports
                           if item.get("pending") is None or item.get("pending", 0) > 0}
        retry_pending_sources = set(pending_sources)
        visited_sources = {item["source_key"] for item in sync_reports}
        for item in conn.execute("SELECT DISTINCT l.agent,cs.source_path FROM chat_sources cs JOIN logs l ON l.log_id=cs.log_id"):
            key = f"{item['agent']}:{Path(item['source_path']).expanduser().resolve()}"
            if key not in visited_sources:
                pending_sources.add(key)
        conn.commit()
        projects = tuple(project.id for project in cfg.projects)
        if not projects and not retry_rows:
            return LearnReport(stopped="idle")
        placeholders = ",".join("?" for _ in projects)
        logs = conn.execute(
            f"SELECT log_id,total FROM logs WHERE project IN ({placeholders}) AND total>0 ORDER BY updated_at,log_id",
            projects,
        ).fetchall() if projects else []
        if not logs and not retry_rows:
            return LearnReport(stopped="idle")
        retry_map = {(r["log_id"], r["start_seq"], r["end_seq"]): r for r in retry_rows}
        retried, retry_identities = set(), set()
        for saved in conn.execute(
                "SELECT r.request_id,r.state,r.source_binding,r.source_identity,j.* "
                "FROM chat_retry_requests r JOIN chat_learn_jobs j ON j.job_id=r.job_id"):
            snap = request_snapshot(conn, saved["request_id"])
            if not snap or snap.get("project") not in projects:
                continue
            candidate = snap.get("candidate")
            if (make_snapshot(conn, saved, candidate_override=candidate) != snap
                    or binding(conn, saved, candidate_override=candidate) != saved["source_binding"]):
                continue
            retry_identities.add(saved["source_identity"])
            if saved["state"] == "completed":
                retried.add((saved["log_id"], saved["start_seq"], saved["end_seq"]))
        if retry_rows:
            print(f"learn retry: pending={len(retry_rows)} failed_time_unknown={max(r['failed_time_unknown'] for r in retry_rows)}")
        pending = []
        candidates_pending = []
        interval_errors = {}
        sync_pending = 0
        for row in logs:
            candidates, errors = extract_triage_candidates(conn, row["log_id"], cfg.projects, pending_sources=pending_sources)
            for error in errors:
                if error == "triage_chat_sync_pending":
                    sync_pending += 1
                else:
                    interval_errors[error] = interval_errors.get(error, 0) + 1
            for candidate in candidates:
                candidate_key = ("candidate-job:" + hashlib.sha256(candidate["candidate_id"].encode()).hexdigest(), 0, 0)
                interval_key = (row["log_id"], candidate["start_seq"], candidate["end_seq"])
                candidate_retry = retry_map.get(candidate_key)
                interval_retry = retry_map.get(interval_key)
                candidate_identity = source_identity(conn, {"log_id": candidate_key[0], "start_seq": 0, "end_seq": 0}) if retry_identities else None
                identity_done = candidate_identity in retry_identities and not candidate_retry and not interval_retry
                done = identity_done or candidate_key in retried or conn.execute(
                    "SELECT 1 FROM chat_learn_jobs WHERE log_id=? AND start_seq=0 AND end_seq=0 AND state='completed'",
                    (candidate_key[0],)).fetchone()
                if not done and candidate["end_seq"] - candidate["start_seq"] + 1 == len(candidate["message_ids"]):
                    done = interval_key in retried or conn.execute(
                        "SELECT 1 FROM chat_learn_jobs WHERE log_id=? AND start_seq=? AND end_seq=? AND state='completed'",
                        interval_key).fetchone()
                if candidate_retry:
                    if valid_request(conn, candidate_retry["request_id"], candidate_retry["job_id"]):
                        candidates_pending.append((candidate, candidate_retry["request_id"]))
                elif not done and not interval_retry:
                    candidates_pending.append((candidate, None))
            ranges, range_errors = triage_intervals(conn, row["log_id"], cfg.projects, pending_sources=pending_sources)
            for error in range_errors:
                if error == "triage_chat_sync_pending":
                    sync_pending += 1
                else:
                    interval_errors[error] = interval_errors.get(error, 0) + 1
            candidate_ranges = {(c["start_seq"], c["end_seq"]) for c in candidates}
            for start_seq, end_seq in ranges:
                if (start_seq, end_seq) in candidate_ranges:
                    continue
                done = (row["log_id"], start_seq, end_seq) in retried or conn.execute(
                    "SELECT 1 FROM chat_learn_jobs WHERE log_id=? AND start_seq=? AND end_seq=? AND state='completed'",
                    (row["log_id"], start_seq, end_seq)).fetchone()
                retry = retry_map.get((row["log_id"], start_seq, end_seq))
                if not retry and retry_identities:
                    identity = source_identity(conn, {"log_id": row["log_id"], "start_seq": start_seq, "end_seq": end_seq})
                    done = done or identity in retry_identities
                if not retry and not done:
                    pending.append((row["log_id"], start_seq, end_seq, None))

        candidates_pending = [(c, r) for c, r in candidates_pending if r is None]
        retry_work = []
        for req in retry_rows:
            reason = request_reason(conn, req["request_id"], req["job_id"], projects)
            if reason:
                with write_transaction(conn):
                    finish_retry(conn, req["request_id"], "stale", reason, 0, 0, 0, 0)
                print(f"learn retry: request={req['request_id']} stale={reason}")
                interval_errors[reason] = interval_errors.get(reason, 0) + 1
                continue
            snap = request_snapshot(conn, req["request_id"])
            agent = snap["agent"]
            waiting = False
            for source in {item[1] for item in snap["messages"]}:
                source_row = conn.execute("SELECT source_path FROM chat_sources WHERE log_id=? AND source_id=?",
                                          (snap["log_id"], source)).fetchone()
                if source_row and f"{agent}:{Path(source_row[0]).expanduser().resolve()}" in retry_pending_sources:
                    waiting = True
            if waiting:
                sync_pending += 1
                continue
            if snap["candidate"] is not None:
                target = dict(snap["candidate"])
                target["message_ids"] = json.loads(target["message_ids_json"])
                retry_work.append(("candidate", target, req["request_id"]))
            else:
                retry_work.append(("interval", (snap["log_id"], snap["start_seq"], snap["end_seq"]), req["request_id"]))

        report = LearnReport(stopped="waiting_chat_sync" if sync_pending else "limit")
        report.failed = sum(interval_errors.values())
        report.failures.update(interval_errors)
        if not pending and not candidates_pending and not retry_work:
            report.stopped = "interval_error" if interval_errors else ("waiting_chat_sync" if sync_pending else "idle")
            return report
        if provider is None:
            return LearnReport(stopped="provider_unavailable")

        provider_summarize, reserve = _chat_summary_callbacks(cfg)
        summary_calls = 0

        def summarize(lines):
            nonlocal summary_calls
            summarize.last_usage = None
            summarize.last_fm_failure_kind = None
            if provider_summarize is None:
                raise SummaryNotInvoked("summary provider unavailable")
            if summary_calls >= MAX_SUMMARY_CALLS_PER_LEARN:
                summarize.limit_reached = True
                raise SummaryNotInvoked("per-learn summary call limit reached")
            summary_calls += 1
            provider_summarize.fallback_allowed = getattr(summarize, "fallback_allowed", False)
            try:
                result = provider_summarize(lines)
            except Exception:
                summarize.last_usage = getattr(provider_summarize, "last_usage", None)
                fm_failure = getattr(provider_summarize, "last_fm_failure_kind", None)
                summarize.last_fm_failure_kind = None if fm_failure in (None, "none") else fm_failure
                raise
            summarize.last_usage = getattr(provider_summarize, "last_usage", None)
            summarize.last_fm_failure_kind = getattr(provider_summarize, "last_fm_failure_kind", None) or "none"
            return result

        summarize.budget_exempt = getattr(provider_summarize, "budget_exempt", False)
        work = retry_work + [("candidate", c, r) for c, r in candidates_pending] + [
            ("interval", (lid, s, e), r) for lid, s, e, r in pending]
        for kind, target, request_id in work[:limit]:
            try:
                if kind == "candidate":
                    candidate = target
                    view = build_candidate_view(conn, candidate, budget=4000, summarize=summarize,
                                                reserve_tokens=reserve, daily_token_limit=200_000)
                    conn.commit()
                    if "fold_pending" in view.get("warnings", []):
                        report.stopped = "waiting_fold"
                        break
                    item = run_chat_candidate_learn(
                        paths.db, cfg, provider, redactor, candidate_id=view["candidate_id"],
                        log_id=candidate["log_id"], message_ids=candidate["message_ids"],
                        start_seq=candidate["start_seq"], end_seq=candidate["end_seq"],
                        rendered_view=view["text"], view_candidate_id=view["candidate_id"],
                        view_message_ids_hash=view["message_ids_hash"], retry_request_id=request_id)
                else:
                    log_id, start_seq, end_seq = target
                    view_result = build_view(conn, log_id, 4000, summarize=summarize,
                                             reserve_tokens=reserve, daily_token_limit=200_000,
                                             interval=(start_seq, end_seq))
                    if getattr(summarize, "limit_reached", False) or "fold_pending" in view_result.get("summary_warnings", []):
                        report.stopped = "waiting_fold"
                        break
                    conn.commit()
                    item = run_chat_learn(paths.db, cfg, provider, redactor,
                                          log_id=log_id, start_seq=start_seq, end_seq=end_seq,
                                          retry_request_id=request_id)
            except ValueError as exc:
                conn.rollback()
                report.failed += 1
                report.failures[type(exc).__name__] = report.failures.get(type(exc).__name__, 0) + 1
                report.stopped = "validation_error"
                continue
            for field in ("published", "no_learn", "failed", "duplicate", "processed",
                          "input_tokens", "output_tokens", "elapsed_ms"):
                setattr(report, field, getattr(report, field) + getattr(item, field))
            for failure_kind, count in item.failures.items():
                report.failures[failure_kind] = report.failures.get(failure_kind, 0) + count
            if item.stopped not in ("limit", "idle"):
                report.stopped = item.stopped
                if item.stopped in ("budget", "provider_error", "waiting_fold", "usage_limit"):
                    break
        return report
    finally:
        conn.close()


def cmd_learn(args: argparse.Namespace) -> int:
    from .review.provider import make_provider
    from .schedule import write_run_log
    paths = resolve_paths()
    if getattr(args, "preview", False) or getattr(args, "requeue", None) or getattr(args, "since", None) or getattr(args, "evidence_db", None):
        if not (getattr(args, "requeue", None) and getattr(args, "since", None)):
            raise ConfigError("--requeue と --since は併用してください")
        from .chat.requeue_preview import preview
        _require_config(paths, require_projects=False)
        try:
            if args.preview:
                result = preview(paths.db, args.requeue, args.since, getattr(args, "evidence_db", None))
                added = None
            else:
                from .chat.requeue import enqueue
                with WriterLock(paths.lock):
                    with closing(connect(paths.db, create=False)) as conn, write_transaction(conn):
                        result = preview(paths.db, args.requeue, args.since, getattr(args, "evidence_db", None))
                        added = enqueue(conn, result, args.requeue)
        except (ValueError, sqlite3.Error) as exc:
            raise ConfigError(str(exc)) from None
        print(f"learn retry: outcome={args.requeue} since={args.since} matched={result['matched']} "
              f"invalid_source={result['invalid_source']} failed_time_unknown={result['failed_time_unknown']} "
              f"candidate_unrecoverable={result['candidate_unrecoverable']} evidence_mismatch={result['evidence_mismatch']}")
        print("learn retry: プレビューのみ（追加・実行なし）" if added is None else f"learn retry: queued={added}（通常 learn で優先実行）")
        return EXIT_OK

    cfg = _require_config(paths, require_projects=True)
    redactor = _redactor(paths)
    selected = select_function("learn", cfg, provider=getattr(args, "provider", None))
    provider_name = selected.provider
    if provider_name == "fake":
        raise ConfigError("learn は fake に対応しない（fake は試験用）")
    model = getattr(args, "model", None) or selected.model or None
    effort = getattr(args, "effort", None) or selected.effort or None
    if provider_name != "none":
        try:
            model, effort = resolve_selection(provider_name, model, effort)
            provider = make_provider(provider_name, model=model, effort=effort)
        except ValueError as exc:
            raise ConfigError(str(exc)) from None
    else:
        provider = None

    with WriterLock(paths.lock):
        report = _run_chat_learn_cli(paths, cfg, provider, redactor, args.limit)
        print("chat learn: session intervals processed")
        code = EXIT_OK
        if provider is None:
            print("learn: review.provider = none のため実行役は起動しない")
            fields: dict = {"provider": "none"}
        else:
            fields = {"published": report.published, "no_learn": report.no_learn, "failed": report.failed,
                      "duplicate": report.duplicate, "processed": report.processed,
                      "tokens": report.input_tokens + report.output_tokens,
                      "elapsed_ms": report.elapsed_ms, "stopped": report.stopped,
                      "provider": provider.name, "model": provider.model, "effort": provider.effort or "-"}
            if report.failures:
                print("learn: 失敗の種別 " + " ".join(f"{k}={v}" for k, v in sorted(report.failures.items())))
            if report.stopped in ("budget", "provider_unavailable"):
                print("learn: 日次トークン上限または実行役の未設定により停止")
                if report.stopped == "budget":
                    code = EXIT_BUDGET
            if report.stopped == "provider_error":
                code = EXIT_ERROR
            if report.stopped == "usage_limit":
                print(f"learn: {provider.name} の利用上限に達したため停止 この job は失敗に数えない 上限の解除後に learn を再実行すると続きから再開する")
                code = EXIT_BUDGET
    _print_kv("learn", fields)
    write_run_log(paths, cfg.timezone, "learn", fields, code)
    return code


# --- knowledge (list | search | add | revoke) -------------------------------------------------------

def _uncertainty_labels(conn: sqlite3.Connection, items: list[tuple[str, str, str]]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for _kind, kid, _text in items:
        row = conn.execute(
            """SELECT p.uncertainties FROM approvals a JOIN knowledge_proposals p ON p.proposal_id=a.proposal_id
               WHERE a.action='approve' AND a.knowledge_id=? AND a.to_version=(
                 SELECT MAX(version) FROM (SELECT version FROM memory_entries WHERE memory_id=? AND status='published'
                   UNION ALL SELECT version FROM skill_versions WHERE skill_id=? AND status='published'))
               ORDER BY a.approval_id DESC LIMIT 1""", (kid, kid, kid)).fetchone()
        if not row:
            continue
        try:
            data = json.loads(row["uncertainties"]) if isinstance(row["uncertainties"], (str, bytes)) else None
        except (ValueError, TypeError):
            data = None
        if not isinstance(data, list):
            continue
        found = [" ".join(v.split())[:MAX_UNCERTAINTY_CHARS] for v in data if isinstance(v, str) and v.strip()]
        if found:
            out[kid] = found[:MAX_UNCERTAINTIES]
    return out


def _resolve_project(cfg: Config, project: str | None, cwd: str) -> str:
    if project:
        if project not in cfg.project_ids():
            raise ConfigError(f"許可 project に無い: {project}")
        return project
    hit = cfg.resolve_project(cwd)
    if hit is None:
        raise ConfigError("cwd から project を決められない（--project を指定するか memory.toml の [[projects]] を確認する）")
    return hit[0].id


def _search_knowledge(conn: sqlite3.Connection, query: str, project: str | None = None, limit: int = 10):
    words = list(dict.fromkeys(_SEARCH_TOKEN.findall(unicodedata.normalize("NFKC", query).lower())))
    if not words:
        return []
    rows = conn.execute("""SELECT 'memory' kind,m.memory_id id,m.version,m.scope,m.statement text,COALESCE(o.origin,'auto') origin
      FROM memory_entries m LEFT JOIN knowledge_origins o ON o.knowledge_id=m.memory_id AND o.version=m.version WHERE m.status='published'
      UNION ALL SELECT 'skill',s.skill_id,v.version,s.scope,s.name || ' ' || v.content,COALESCE(o.origin,'auto')
      FROM skill_versions v JOIN skills s ON s.skill_id=v.skill_id LEFT JOIN knowledge_origins o ON o.knowledge_id=v.skill_id AND o.version=v.version WHERE v.status='published'""").fetchall()
    out = []
    for r in rows:
        if project is not None and r["scope"] != project:
            continue
        matched = [w for w in words if w in r["text"].lower()]
        if matched:
            out.append((len(matched), r, matched))
    out.sort(key=lambda x: (-x[0], x[1]["scope"], x[1]["id"]))
    return out[:limit]


def cmd_knowledge_search(args: argparse.Namespace) -> int:
    paths = resolve_paths()
    _require_config(paths, require_projects=False)
    conn = _open_db(paths, query_only=True)
    try:
        rows = _search_knowledge(conn, args.query, args.project, args.limit)
    finally:
        conn.close()
    for _, row, matched in rows:
        text = " ".join(str(row["text"]).split())
        print(f"{row['kind']} {row['id']} v{row['version']} scope={row['scope']} matched={','.join(matched)}")
        print(f"  {text}")
    print(f"knowledge search: results={len(rows)}")
    return EXIT_OK


def cmd_knowledge_list(args: argparse.Namespace) -> int:
    paths = resolve_paths()
    _require_config(paths, require_projects=False)
    conn = _open_db(paths, query_only=True)
    try:
        rows = conn.execute(
            """SELECT 'memory' AS kind, m.memory_id AS id, m.version, m.scope, m.statement AS text, p.digest_id,
                      COALESCE(o.origin,'auto') AS origin, o.provider AS provider, o.model AS model, o.effort AS effort
               FROM memory_entries m LEFT JOIN provenance p ON p.knowledge_id=m.memory_id AND p.version=m.version
               LEFT JOIN knowledge_origins o ON o.knowledge_id=m.memory_id AND o.version=m.version
               WHERE m.status='published'
               UNION ALL
               SELECT 'skill', s.skill_id, v.version, s.scope, s.name, p.digest_id, COALESCE(o.origin,'auto'), o.provider, o.model, o.effort
               FROM skill_versions v JOIN skills s ON s.skill_id=v.skill_id
               LEFT JOIN provenance p ON p.knowledge_id=v.skill_id AND p.version=v.version
               LEFT JOIN knowledge_origins o ON o.knowledge_id=v.skill_id AND o.version=v.version
               WHERE v.status='published'
               ORDER BY 4, 2""").fetchall()
        unc = _uncertainty_labels(conn, [(r["kind"], r["id"], r["text"]) for r in rows])
    finally:
        conn.close()
    if getattr(args, "origin", None):
        rows = [r for r in rows if r["origin"] == args.origin]
    for row in rows:
        text = " ".join(str(row["text"]).split())
        label = "手動" if row["origin"] == "manual" else "自動"
        by = "/".join(row[k] or "-" for k in ("provider", "model", "effort")) if row["provider"] or row["model"] or row["effort"] else "-"
        print(f'{row["kind"]} {row["id"]} v{row["version"]} {label} scope={row["scope"]} digest={row["digest_id"] or "-"} by={by}')
        print(f"  {text}")
        for u in unc.get(row["id"], []):
            print(f"  未確認: {u}")
    print(f"knowledge: published={len(rows)}")
    return EXIT_OK


def _origin_field(value: str | None, name: str, redactor: Redactor) -> str | None:
    text = " ".join((value or "").split())
    if not text:
        return None
    if len(text) > 64:
        raise ValueError(f"--{name} は 64 文字までにする")
    if redactor.redact_text(text)[1]:
        raise ValueError(f"--{name} に秘密情報らしい文字列が含まれる")
    return text


def cmd_knowledge_add(args: argparse.Namespace) -> int:
    from .store.knowledge import add_manual
    paths = resolve_paths()
    cfg = _require_config(paths, require_projects=True)
    project_id = _resolve_project(cfg, args.project, os.getcwd())
    redactor = _redactor(paths)
    with WriterLock(paths.lock):
        conn = _open_db(paths)
        try:
            try:
                origin = {k: _origin_field(getattr(args, k), k, redactor) for k in ("provider", "model", "effort")}
                kid, version = add_manual(conn, project_id, args.text, redactor=redactor,
                                          author=" ".join(args.by.split()) or "owner", note=args.note, **origin)
            except ValueError as exc:
                raise ConfigError(str(exc)) from None
        finally:
            conn.close()
    print(f"knowledge add: id={kid} v{version} project={project_id} origin=manual")
    return EXIT_OK


def cmd_knowledge_revoke(args: argparse.Namespace) -> int:
    from .store.knowledge import revoke
    reason = " ".join(args.reason.split())
    if not reason:
        raise ConfigError("--reason は空にできない")
    paths = resolve_paths()
    _require_config(paths, require_projects=False)
    redactor = _redactor(paths)
    reason = redactor.redact_text(reason)[0]
    with WriterLock(paths.lock):
        conn = _open_db(paths)
        try:
            exists = conn.execute("SELECT 1 FROM memory_entries WHERE memory_id=? UNION ALL SELECT 1 FROM skill_versions WHERE skill_id=?",
                                  (args.knowledge_id, args.knowledge_id)).fetchone()
            if exists is None:
                raise UnknownKnowledge(args.knowledge_id)
            live = conn.execute("SELECT 1 FROM memory_entries WHERE memory_id=? AND status='published' UNION ALL SELECT 1 FROM skill_versions WHERE skill_id=? AND status='published'",
                                (args.knowledge_id, args.knowledge_id)).fetchone()
            if live is None:
                raise ConfigError(f"公開中でない（取り消し済みなど）: {args.knowledge_id}")
            revoke(conn, args.knowledge_id, actor="owner", reason=reason)
        finally:
            conn.close()
    print(f"knowledge revoke: id={args.knowledge_id}")
    return EXIT_OK


# --- hook (install | status | uninstall) -----------------------------------------------------------

def _hook_asset() -> Path:
    return Path(__file__).resolve().parent / "chat" / "cos-memory.ts"


def _hook_env() -> dict[str, str]:
    paths = resolve_paths()
    env = {"COS_MEMORY_HOME": str(paths.home)}
    if os.environ.get("COS_HOME"):
        env["COS_HOME"] = os.environ["COS_HOME"]
    if os.environ.get("COS_WORKSPACE"):
        env["COS_WORKSPACE"] = os.environ["COS_WORKSPACE"]
    return env


def _hook_install_command(agent: str = "claude_code", *, project_dir: str | None = None) -> list[str]:
    env_pairs = [f"{k}={v}" for k, v in sorted(_hook_env().items())]
    command = ["env", *env_pairs, sys.executable, "-m", "cos_memory.chat.entry",
               "--hook", "--agent", agent, "--entry-role", "worker", "--memory-scope", "cwd"]
    if project_dir is None:
        command.append("--global-hook")
    return command


def _hook_mcp_spec() -> tuple[str, list[str], dict[str, str]]:
    return sys.executable, ["-m", "cos_memory.chat.scope_mcp", "--scope", "cwd"], _hook_env()


def cmd_hook_install(args: argparse.Namespace) -> int:
    from . import hook_install
    try:
        entry_agent = "codex" if args.agent == "codex" else "claude_code"
        command = _hook_install_command(entry_agent, project_dir=args.project_dir)
        mcp_command, mcp_args, mcp_env = _hook_mcp_spec()
        hook_install.validate_hooks(args.agent, home=Path.home(), project_dir=args.project_dir,
                                    pi_asset=_hook_asset(), hook_command=command)
        mcp_file, mcp_base = hook_install.mcp_target(args.agent, home=Path.home(), project_dir=args.project_dir)
        if args.agent == "codex":
            hook_install.validate_codex_mcp(args.project_dir, home=Path.home(), command=mcp_command,
                                            args=mcp_args, env=mcp_env)
            hook_install.install_codex_mcp(args.project_dir, home=Path.home(), command=mcp_command,
                                           args=mcp_args, env=mcp_env, managed=True)
        else:
            mcp_rel = mcp_file.relative_to(mcp_base).as_posix()
            hook_install.validate_mcp(mcp_base, command=mcp_command, args=mcp_args,
                                      env=mcp_env, mcp_path=mcp_rel)
            hook_install.install_mcp(mcp_base, command=mcp_command, args=mcp_args,
                                     env=mcp_env, mcp_path=mcp_rel)
        path = hook_install.install(args.agent, home=Path.home(), project_dir=args.project_dir,
                                    pi_asset=_hook_asset(), hook_command=command)
    except hook_install.InstallError as exc:
        raise ConfigError(str(exc)) from None
    print(f"hook install: agent={args.agent} path={path} mcp_path={mcp_file} scope=cwd")
    return EXIT_OK


def hook_installed(agent: str, *, home: Path) -> bool | None:
    """Whether the normal-session entry (`cos hook status <agent>` installed=yes) is in place under home.

    None for an agent `cos hook` does not support yet (antigravity). An unreadable or conflicting setting counts
    as not installed. Read-only, for `cos task start|resume` to warn without a subprocess.
    """
    from . import hook_install
    if agent not in ("claude", "codex", "pi"):
        return None
    try:
        return bool(hook_install.inspect_hook(agent, home=home, pi_asset=_hook_asset())["installed"])
    except (hook_install.InstallError, OSError, ValueError):
        return False


def cmd_hook_status(args: argparse.Namespace) -> int:
    from . import hook_install
    try:
        hook_info = hook_install.inspect_hook(args.agent, home=Path.home(),
                                              project_dir=args.project_dir, pi_asset=_hook_asset())
        mcp_info = hook_install.inspect_mcp(args.agent, home=Path.home(),
                                            project_dir=args.project_dir)
    except hook_install.InstallError as exc:
        raise ConfigError(str(exc)) from None
    installed = bool(hook_info["installed"])
    mcp_available = bool(mcp_info["installed"])
    scopes = {s for s in (hook_info.get("scope"), mcp_info.get("scope")) if s}
    scope = None if not scopes else (next(iter(scopes)) if len(scopes) == 1 else "mixed")
    broken_parts = []
    if hook_info.get("missing_executables"):
        broken_parts.append("hook")
    if mcp_info.get("missing_executables"):
        broken_parts.append("mcp")
    parts = [
        f"hook status: agent={args.agent}",
        f"installed={'yes' if installed else 'no'}",
        f"mcp={'yes' if mcp_available else 'no'}",
    ]
    if scope:
        parts.append(f"scope={scope}")
    if broken_parts:
        parts.append(f"broken={','.join(broken_parts)}")
    print(" ".join(parts))
    missing_paths: list[str] = []
    for item in [*hook_info.get("missing_executables", []), *mcp_info.get("missing_executables", [])]:
        if item not in missing_paths:
            missing_paths.append(item)
    if missing_paths:
        print(f"hook status: 実行パス切れ: {', '.join(missing_paths)}（cos hook install {args.agent} で再登録）")
    return EXIT_OK


def cmd_hook_uninstall(args: argparse.Namespace) -> int:
    from . import hook_install
    try:
        entry_agent = "codex" if args.agent == "codex" else "claude_code"
        hook_command = _hook_install_command(entry_agent, project_dir=args.project_dir)
        hook_install.validate_hooks(args.agent, home=Path.home(), project_dir=args.project_dir,
                                    pi_asset=_hook_asset(), hook_command=hook_command)
        hook_install.inspect_mcp(args.agent, home=Path.home(), project_dir=args.project_dir)
        if args.agent == "codex":
            removed_mcp = hook_install.uninstall_codex_mcp(args.project_dir, home=Path.home())
        else:
            mcp_file, mcp_base = hook_install.mcp_target(args.agent, home=Path.home(), project_dir=args.project_dir)
            removed_mcp = hook_install.uninstall_mcp(mcp_base, mcp_path=mcp_file.relative_to(mcp_base).as_posix())
        removed_hook = hook_install.uninstall(args.agent, home=Path.home(), project_dir=args.project_dir,
                                              pi_asset=_hook_asset())
        removed = removed_mcp or removed_hook
    except hook_install.InstallError as exc:
        raise ConfigError(str(exc)) from None
    print(f"hook uninstall: agent={args.agent} removed={'yes' if removed else 'no'} "
          f"hook={'yes' if removed_hook else 'no'} mcp={'yes' if removed_mcp else 'no'}")
    return EXIT_OK


# --- backup & schedule -----------------------------------------------------------------------------

def cmd_backup(args: argparse.Namespace) -> int:
    import time
    paths = resolve_paths()
    _require_config(paths, require_projects=False)
    conn = _open_db_as_is(paths)
    try:
        if args.output:
            dest = Path(args.output).expanduser()
        else:
            if not paths.backups.exists():
                paths.backups.mkdir(mode=0o700)
            dest = paths.backups / time.strftime("companion-%Y%m%dT%H%M%SZ.sqlite3", time.gmtime())
        _write_backup(conn, dest)
    finally:
        conn.close()
    print(f"backup: path={dest} bytes={dest.stat().st_size}")
    return EXIT_OK


def _schedule_int(lo: int, hi: int) -> Callable[[str], int]:
    def parse(text: str) -> int:
        try:
            value = int(text)
        except ValueError:
            raise argparse.ArgumentTypeError(f"整数でない: {text!r}") from None
        if not lo <= value <= hi:
            raise argparse.ArgumentTypeError(f"{lo}〜{hi} でなければならない: {value}")
        return value
    return parse


def cmd_schedule_install(args: argparse.Namespace) -> int:
    from . import schedule
    paths = resolve_paths()
    cfg = _require_config(paths, require_projects=True)
    target = schedule.install(cfg, paths, args.hour, args.minute, args.limit)
    print(f"schedule install: path={target} time={args.hour:02d}:{args.minute:02d} limit={args.limit}")
    return EXIT_OK


def cmd_schedule_uninstall(args: argparse.Namespace) -> int:
    del args
    from . import schedule
    target, removed, _ = schedule.uninstall()
    print(f"schedule uninstall: 削除した: {target}" if removed else f"schedule uninstall: 登録されていない（変更なし）: {target}")
    return EXIT_OK


def cmd_schedule_status(args: argparse.Namespace) -> int:
    del args
    from . import schedule
    paths = resolve_paths()
    cfg = _require_config(paths, require_projects=False)
    for line in schedule.status_lines(cfg, paths):
        print(line)
    return EXIT_OK


def cmd_schedule_run(args: argparse.Namespace) -> int:
    """launchd から呼ぶ入口：DB の控え → chat sync → learn。"""
    from . import schedule
    paths = resolve_paths()
    _require_config(paths, require_projects=True)
    schedule.rotate_log(schedule.log_path(paths))
    conn = _open_db_as_is(paths)
    try:
        if not paths.backups.exists():
            paths.backups.mkdir(mode=0o700)
        dest = paths.backups / schedule.auto_backup_name()
        _write_backup(conn, dest)
    except Exception as exc:  # noqa: BLE001
        print(f"schedule run: 控えに失敗したため learn を実行しない: {type(exc).__name__}", file=sys.stderr)
        return EXIT_ERROR
    finally:
        conn.close()
    removed = schedule.prune_backups(paths.backups)
    print(f"schedule run: backup={dest.name} pruned={len(removed)}")
    chat_sync_code = cmd_chat_sync(argparse.Namespace())
    learn_code = cmd_learn(argparse.Namespace(limit=args.limit, provider=None, model=None, effort=None))
    return learn_code if learn_code != EXIT_OK else chat_sync_code


# --- parser & entrypoint ---------------------------------------------------------------------------

def build_parser(*, prog: str = "cos_memory") -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=prog, description="COS Memory: 会話同期・二分木 view/MCP・学習・知識管理・フック・定期実行・控え")
    parser.add_argument("--version", action="version", version=f"Chief of Staff {__version__}")
    sub = parser.add_subparsers(dest="command", required=True, metavar="<command>")

    chat_parser = sub.add_parser("chat", help="セッション別記憶を扱う (sync | view | mcp)")
    chat_actions = chat_parser.add_subparsers(dest="chat_command", required=True)
    chat_sync = chat_actions.add_parser("sync", help="発見したセッションログを冪等に取り込む")
    chat_sync.set_defaults(func=cmd_chat_sync)
    chat_view = chat_actions.add_parser("view", help="session log の予算内 view を表示する")
    chat_view.add_argument("log", help="session:<agent>:<native-session-id>")
    chat_view.add_argument("--budget", type=_positive_int, default=65536, help="view の UTF-8 byte 予算（既定: 65536）")
    chat_view.set_defaults(func=cmd_chat_view)
    chat_mcp = chat_actions.add_parser("mcp", help="session log の記憶を stdio MCP server として提供する")
    chat_mcp.add_argument("--log", required=True, help="自分の session log ID")
    chat_mcp.set_defaults(func=cmd_chat_mcp)

    p = sub.add_parser("learn", help="会話木の区間 → 実行役 → 検証 → 知識公開")
    p.add_argument("--limit", type=_positive_int, default=5, metavar="N", help="1 回で処理する job の上限（既定 5）")
    p.add_argument("--provider", choices=PROVIDER_CHOICES, help="この 1 回だけ使う実行役")
    p.add_argument("--model", metavar="MODEL", help="この 1 回だけ使うモデル")
    p.add_argument("--effort", metavar="EFFORT", help="この 1 回だけ使う effort")
    p.add_argument("--requeue", choices=("no_learn", "failed"), help="再試行要求を保存（通常 learn で実行）")
    p.add_argument("--evidence-db", type=Path, help="候補証拠の読取専用 SQLite 控え（--requeue と --since が必要）")
    p.add_argument("--since", metavar="ISO8601", help="実行時刻の下限（タイムゾーン必須）")
    p.add_argument("--preview", action="store_true", help="監査のある再試行候補を副作用なく確認")
    p.set_defaults(func=cmd_learn)

    p = sub.add_parser("knowledge", help="公開中の知識を扱う (list | search | add | revoke)")
    ksub = p.add_subparsers(dest="knowledge_command", required=True, metavar="<action>")
    kp = ksub.add_parser("list", help="公開中の知識一覧を表示する")
    kp.add_argument("--origin", choices=("manual", "auto"), help="由来で絞る")
    kp.set_defaults(func=cmd_knowledge_list)
    kp = ksub.add_parser("search", help="公開中の知識を語で検索する")
    kp.add_argument("query")
    kp.add_argument("--project", metavar="ID")
    kp.add_argument("--limit", type=_positive_int, default=10)
    kp.set_defaults(func=cmd_knowledge_search)
    kp = ksub.add_parser("add", help="知識を手動で追加して公開する（300文字まで）")
    kp.add_argument("text", metavar="文", help="知識の文")
    kp.add_argument("--project", metavar="ID", help="project ID（省略時は cwd から決める）")
    kp.add_argument("--by", default="owner", metavar="作成者", help="作成者（既定 owner）")
    kp.add_argument("--note", metavar="根拠", help="根拠・メモ")
    kp.add_argument("--provider", metavar="実行役")
    kp.add_argument("--model", metavar="MODEL")
    kp.add_argument("--effort", metavar="EFFORT")
    kp.set_defaults(func=cmd_knowledge_add)
    kp = ksub.add_parser("revoke", help="公開中の知識を理由付きで取り消す")
    kp.add_argument("knowledge_id", metavar="ID", help="知識 ID（knowledge list で確認）")
    kp.add_argument("--reason", required=True, metavar="理由", help="取り消す理由")
    kp.set_defaults(func=cmd_knowledge_revoke)

    p = sub.add_parser(
        "hook",
        help="最小入口・MCP フックを設定・確認・解除する (install | status | uninstall)",
        description=(
            "claude・codex・pi の通常セッション用入口フックと cos-memory MCP を管理する"
            "（Antigravity は現在未対応で、cos start では .agents/plugins/cos-memory/ を利用）。"
            "省略時は個人設定へ cwd 解決 project scope（--scope cwd、未一致・曖昧時は空で fail-closed）"
            "と worker 入口を登録し、cos start の作業場所設定がある cwd では重複注入を抑止する。"
            "stdio MCP の cwd 解決は起動時 cwd がセッションの cwd と一致することを前提とする"
            "（Codex のセッション外プローブ等は CODEX_HOME で起動するため安全に空を返す）。"
            "個人設定は明示的に実行したときだけ変更する。"
        ),
    )
    hsub = p.add_subparsers(dest="hook_action", required=True, metavar="<action>")
    for name, fn, text in (
        ("install", cmd_hook_install, "通常セッションフックと MCP を設定する"),
        ("status", cmd_hook_status, "通常セッションフックと MCP の状態を表示する（読み取りのみ）"),
        ("uninstall", cmd_hook_uninstall, "通常セッションフックと MCP を解除する"),
    ):
        hp = hsub.add_parser(name, help=text)
        hp.add_argument("agent", choices=("claude", "codex", "pi"))
        hp.add_argument("--project-dir", metavar="PATH", help="project 設定を対象にする（省略時は global 設定）")
        hp.set_defaults(func=fn)

    p = sub.add_parser("schedule", help="毎朝の自動 backup + chat sync + learn を管理する（macOS launchd）")
    schsub = p.add_subparsers(dest="schedule_action", required=True, metavar="<action>")
    sp = schsub.add_parser("install", help="LaunchAgent を登録する")
    sp.add_argument("--hour", type=_schedule_int(0, 23), default=7, metavar="H")
    sp.add_argument("--minute", type=_schedule_int(0, 59), default=0, metavar="M")
    sp.add_argument("--limit", type=_schedule_int(1, 50), default=10, metavar="N")
    sp.set_defaults(func=cmd_schedule_install)
    sp = schsub.add_parser("uninstall", help="自分の LaunchAgent だけを外す")
    sp.set_defaults(func=cmd_schedule_uninstall)
    sp = schsub.add_parser("status", help="登録の有無・時刻・前回の learn の結果を表示する")
    sp.set_defaults(func=cmd_schedule_status)
    sp = schsub.add_parser("run", help="launchd から呼ぶ：backup → chat sync → learn")
    sp.add_argument("--limit", type=_schedule_int(1, 50), default=10, metavar="N")
    sp.set_defaults(func=cmd_schedule_run)

    p = sub.add_parser("backup", help="DB のコピーを作る（SQLite backup API 権限 0600 既存ファイルは上書きしない）")
    p.add_argument("--output", metavar="PATH", help="出力先（既定は backups/ 配下）")
    p.set_defaults(func=cmd_backup)
    return parser


def main(argv: list[str] | None = None, *, prog: str = "cos_memory") -> int:
    parser = build_parser(prog=prog)
    argv = list(sys.argv[1:] if argv is None else argv)
    args = parser.parse_args(argv)
    func: Callable[[argparse.Namespace], int] = args.func
    is_schedule_run = getattr(args, "schedule_action", None) == "run"
    paths = resolve_paths() if is_schedule_run else None
    try:
        code = func(args)
    except ConfigError as exc:
        print(f"設定の誤り: {exc}", file=sys.stderr)
        code = EXIT_CONFIG
    except UnknownKnowledge as exc:
        print(f"指定が見つからない: {exc}", file=sys.stderr)
        code = EXIT_CONFIG
    except LockBusy:
        print("他のプロセスがロック中のため今回は実行しない", file=sys.stderr)
        code = EXIT_LOCKED
    except SchemaError as exc:
        print(f"DB のスキーマ: {exc}", file=sys.stderr)
        code = EXIT_ERROR
    except BackupError as exc:
        print(f"移行前の控えを作れないため移行しない: {exc}", file=sys.stderr)
        code = EXIT_ERROR
    except Exception as exc:  # noqa: BLE001
        print(f"想定外のエラー: {type(exc).__name__}", file=sys.stderr)
        if os.environ.get("COS_MEMORY_DEBUG"):
            traceback.print_exc()
        code = EXIT_ERROR
    if is_schedule_run and paths is not None:
        try:
            validate_home(paths.home)
            from . import schedule
            schedule.record_run(paths, code)
        except (ConfigError, OSError) as exc:
            print(f"schedule run: 結果を記録できない: {type(exc).__name__}", file=sys.stderr)
    return code
