"""コマンドの引数解析と振り分け（詳細設計 §11）。python3 -m cos_memory <command>

各コマンドの説明と利用方法は --help を参照。
終了コード：0 成功（処理対象なしを含む）/ 1 想定外のエラー / 2 設定の誤り / 3 他のプロセスがロック中 / 4 予算超過
run は discover → ingest を実行し、LLM を呼ばない（Provider を初期化しない）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import secrets
import sqlite3
import sys
import traceback
from contextlib import closing
from pathlib import Path
from typing import Callable

from . import __version__
from .config import CONFIG_TEMPLATE, ConfigError, Paths, load_config, resolve_paths, validate_home
from .diagnostics import UnknownProject, collect_status, render_status, write_run_log
from .ingest import IngestReport, eligible_sources, run_ingest
from .store.digests import triage_events
from .normalize.redact import Redactor, load_key
from .function_select import select_function
from .providers import PROVIDER_NAMES as PROVIDER_CHOICES, resolve_selection
from .replay import SourceNotFound, reingest_stale, replay_source
from .util import clean_str, now_iso, truncate_chars
from .store.db import LockBusy, WriterLock, append_hint, connect, write_transaction
from .store.migrate import SCHEMA_VERSION, SchemaError, current_version, ensure_schema
from .trigger.reconcile import discover

EXIT_OK, EXIT_ERROR, EXIT_CONFIG, EXIT_LOCKED, EXIT_BUDGET = 0, 1, 2, 3, 4

KEY_BYTES = 32
HERDR_PREFIXES = ("workspace", "worktree", "tab", "pane", "layout")


# --- 共通の準備 -----------------------------------------------------------------------------------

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


class UnknownKnowledge(Exception):
    """存在しない知識 id（設定ではなく指定の誤り 終了コード 2）。"""

    def __str__(self) -> str:
        return f"知識 id {self.args[0]} は無い（cos knowledge list で確認）"


class BackupError(Exception):
    """移行前の控えを作れない（移行しない 終了コード 1）。"""


def _backup_before_migration(paths: Paths, conn) -> Path:
    """移行の前に backups/companion-<日時>.sqlite3 を作る（backups が無ければ 0700 で作る 同じ名前があっても上書きしない）。"""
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
    except Exception as exc:  # noqa: BLE001 控えが無ければ移行しない
        raise BackupError(type(exc).__name__) from None
    return dest


def _ensure_schema_with_backup(paths: Paths, conn):
    """古い版（初期化済み）なら移行の前に控えを作ってから ensure_schema。未初期化・移行済みでは作らない。呼び出し側が WriterLock を持つこと。"""
    version = current_version(conn)
    if version is not None and version < SCHEMA_VERSION:
        _backup_before_migration(paths, conn)
    return ensure_schema(conn)


def _open_db(paths: Paths, *, query_only: bool = False):
    if not paths.db.exists():
        raise ConfigError("DB が無い（先に init を実行する）")
    conn = connect(paths.db, query_only=query_only, create=False)
    try:
        if query_only:
            version = current_version(conn)
            if version is None:
                raise ConfigError("DB が初期化されていない（先に init を実行する）")
            if version < SCHEMA_VERSION:
                # 古い版は読む前に移行する（ロックを取り 読み書きで開いて移行し 読み取り専用で開き直す）。
                conn.close()
                with WriterLock(paths.lock):
                    migrating = connect(paths.db, create=False)
                    try:
                        _ensure_schema_with_backup(paths, migrating)
                    finally:
                        migrating.close()
                conn = connect(paths.db, query_only=True, create=False)
        else:
            _ensure_schema_with_backup(paths, conn)    # 書き込み系は呼び出し側が WriterLock を持つ
    except BaseException:
        conn.close()
        raise
    return conn


def _open_db_as_is(paths: Paths):
    """移行せずに読み取り専用で開く（控えを移行の前に取るため）。"""
    if not paths.db.exists():
        raise ConfigError("DB が無い（先に init を実行する）")
    return connect(paths.db, query_only=True, create=False)


def _redactor(paths: Paths) -> Redactor:
    try:
        return Redactor(load_key(paths.redact_key))
    except FileNotFoundError:
        raise ConfigError("redact.key が無い（先に init を実行する）") from None
    except ValueError as exc:
        raise ConfigError(str(exc)) from None


def _fields(report: object, names: tuple[str, ...]) -> dict:
    return {name: getattr(report, name) for name in names}


def _print_kv(label: str, fields: dict) -> None:
    print(f"{label}: " + " ".join(f"{k}={v}" for k, v in fields.items()))


DISCOVER_FIELDS = ("found", "new", "resolved", "unresolved", "cwd_missing", "merged", "no_id", "reverted", "missing", "restored", "herdr")


def _ingest_fields(report: IngestReport) -> dict:
    return {
        "sources": len(report.sources),
        "events": report.total("events"),
        "quarantined": report.total("quarantined"),
        "not_stored": report.total("stats"),
        "bytes": report.total("bytes"),
        "stale": report.count_status("stale"),
        "missing": report.count_status("missing"),
        "no_progress": report.count_status("no_progress"),
        "errors": report.errors,
    }


REPLAY_FIELDS = (
    "quarantine_checked", "quarantine_resolved", "sources_resolved", "generations_reingested",
    "generations_skipped", "events_added",
)


# --- init ----------------------------------------------------------------------------------------------

def cmd_init(args: argparse.Namespace) -> int:
    paths = resolve_paths()
    state: dict[str, str] = {}
    existed_home = paths.home.exists()
    validate_home(paths.home, create=True)
    if not existed_home:
        state["home"] = "created"
    for sub in (paths.logs, paths.projection, paths.backups):
        if not sub.exists():
            sub.mkdir(mode=0o700)
            os.chmod(sub, 0o700)
        info = sub.lstat()
        if not sub.is_dir() or sub.is_symlink() or (hasattr(os, "getuid") and info.st_uid != os.getuid()) or info.st_mode & 0o077:
            raise ConfigError(f"専用ディレクトリは user-owned mode 0700 が必要: {sub.name}")

    with WriterLock(paths.lock):
        if paths.config.exists():
            state["config"] = "kept"
        else:  # 既存の設定は上書きしない
            fd = os.open(paths.config, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(CONFIG_TEMPLATE)
            state["config"] = "created"
        cfg = load_config(paths.config, require_projects=False)

        state["redact_key"] = _ensure_key(paths)

        existed = paths.db.exists()
        conn = connect(paths.db)
        try:
            version, action = _ensure_schema_with_backup(paths, conn)
            # Fresh default homes are v2 from inception; only a staged legacy
            # conversion marks an existing database during migration.
            if paths.db.name == "cos.sqlite3" and not existed:
                with write_transaction(conn):
                    conn.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('memory_v2_migration','1')")
        finally:
            conn.close()
        state["db"] = "kept" if existed and action == "current" else ("migrated" if action == "migrated" else "created")
        state["schema_version"] = str(version)

    print("init: " + " ".join(f"{k}={v}" for k, v in state.items()) + f" projects={len(cfg.projects)}")
    print("許可 project: " + (", ".join(f"{p.id}={list(p.paths)}" for p in cfg.projects) if cfg.projects else
                           f"なし（{paths.config.name} の [[projects]] を編集するまで discover・ingest は拒否される）"))
    print("ログ root: " + ", ".join(f"{s.agent_kind}={s.root}" for s in cfg.sources if s.enabled))
    print(f"次の手順：{paths.config.name} の [[projects]] を確認し cos learn --limit 5 で会話を取り込み 知識を作る（取り込みだけなら cos run）")
    write_run_log(paths, cfg.timezone, "init", state, EXIT_OK)
    return EXIT_OK


def _ensure_key(paths: Paths) -> str:
    """redact.key（乱数 32 バイト 権限 0600）を作る。既にあれば作り直さない（過去のタグと照合できなくなるため）。"""
    if paths.redact_key.exists():
        mode = paths.redact_key.stat().st_mode & 0o777
        if mode & 0o077:
            os.chmod(paths.redact_key, 0o600)
        try:
            load_key(paths.redact_key)
        except ValueError as exc:  # 短すぎる鍵は作り直さず 利用者に知らせる（過去のタグと照合できなくなるため）
            raise ConfigError(f"{exc}（redact.key を確認する）") from None
        return "kept"
    fd = os.open(paths.redact_key, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(secrets.token_bytes(KEY_BYTES))
    return "created"


# --- project registry ------------------------------------------------------------------------------------

def cmd_project(args: argparse.Namespace) -> int:
    from . import project_access
    paths = resolve_paths()
    _require_home(paths)
    if args.project_command == "add":
        project_access.add(paths.config, args.id, args.paths)
        print(f"project add: id={args.id}")
    elif args.project_command == "remove":
        project_access.remove(paths.config, args.id)
        print(f"project remove: id={args.id}")
    elif args.project_command == "merge":
        from . import project_merge
        cfg = load_config(paths.config, require_projects=False)
        with WriterLock(paths.lock):
            conn = _open_db(paths)
            try:
                with write_transaction(conn):
                    count = project_merge.merge_log_project(conn, cfg, args.source, args.target)
            except project_merge.MergeError as exc:
                raise ConfigError(str(exc)) from None
            finally:
                conn.close()
        print(f"project merge: {args.source} -> {args.target} sessions={count}")
    elif args.project_command == "access":
        project_access.set_access(paths.config, args.mode)
        print(f"project access: mode={args.mode}")
    else:
        mode, projects = project_access.list_projects(paths.config)
        print(f"access: {mode}")
        for project_id, project_paths, scope in projects:
            print(f"{project_id} scope={scope} paths={json.dumps(project_paths, ensure_ascii=False)}")
    return EXIT_OK


# --- discover・ingest・run・replay ---------------------------------------------------------------------------

def cmd_discover(args: argparse.Namespace) -> int:
    paths = resolve_paths()
    _require_home(paths)
    cfg = load_config(paths.config)
    with WriterLock(paths.lock):
        conn = _open_db(paths)
        try:
            report = discover(conn, cfg)
        finally:
            conn.close()
    fields = _fields(report, DISCOVER_FIELDS)
    _print_kv("discover", fields)
    code = EXIT_ERROR if report.errors else EXIT_OK
    write_run_log(paths, cfg.timezone, "discover", fields, code)
    return code


def cmd_ingest(args: argparse.Namespace) -> int:
    paths = resolve_paths()
    _require_home(paths)
    cfg = load_config(paths.config)
    redactor = _redactor(paths)
    with WriterLock(paths.lock):
        conn = _open_db(paths)
        try:
            if args.source and not eligible_sources(conn, cfg, args.source):
                raise ConfigError(f"取込の対象に無いソース: {args.source}")
            report = run_ingest(conn, cfg, redactor, source_id=args.source, max_bytes=args.max_bytes)
        finally:
            conn.close()
    fields = _ingest_fields(report)
    _print_kv("ingest", fields)
    code = EXIT_ERROR if report.errors else EXIT_OK
    write_run_log(paths, cfg.timezone, "ingest", fields, code)
    return code


def cmd_ct_ingest(args: argparse.Namespace) -> int:
    from .conversation import hdb
    from .conversation.ingest import ingest_pi_jsonl, run_ct_ingest
    paths = resolve_paths()
    _require_home(paths)
    cfg = load_config(paths.config, require_projects=False)
    redactor = _redactor(paths)
    with WriterLock(paths.lock):
        conn = _open_db(paths)     # 何も取り込まないときも 最初のコマンドなら控えの後に移行する
        try:
            pi_session = getattr(args, "pi_session", None)
            if pi_session is not None:
                try:
                    report = ingest_pi_jsonl(conn, cfg, redactor, pi_session,
                                             conv_id=getattr(args, "conversation", None) or "main",
                                             full=args.full, leaf_id=getattr(args, "pi_leaf", None))
                except FileNotFoundError:
                    print("ct ingest: 指定した Pi session path がありません", file=sys.stderr)
                    return EXIT_ERROR
                except ValueError as exc:
                    print(f"ct ingest: 会話の指定が無効: {exc}", file=sys.stderr)
                    return EXIT_CONFIG
                _print_kv("ct ingest", report.fields())
                return EXIT_OK
            from .conversation.ingest import _claude_paths
            claude_paths = [p for p in _claude_paths(cfg) if Path(p).is_file()]
            if not cfg.conversation.hermes_db and not claude_paths:
                print("ct ingest: [conversation] の入力元が未設定のため何も取り込まない")
                return EXIT_OK
            if (not cfg.conversation.hermes_db or not Path(cfg.conversation.hermes_db).is_file()) and not claude_paths:
                if cfg.conversation.hermes_db and not cfg.conversation.claude_jsonl:
                    print("ct ingest: 設定した入力 DB が無いため何も取り込まない")
                else:
                    print("ct ingest: 設定した入力元が無いため何も取り込まない")
                return EXIT_OK
            try:
                report = run_ct_ingest(conn, cfg, redactor, full=args.full, conv_id=getattr(args, "conversation", None))
            except hdb.SourceUnavailable as exc:
                print(f"ct ingest: 入力 DB を開けないため今回は取り込まない（次回に再試行）: {exc}")
                return EXIT_OK
            except hdb.SourceFormatError as exc:
                print(f"ct ingest: 入力 DB の形式が想定と違う: {exc}", file=sys.stderr)
                return EXIT_ERROR
        finally:
            conn.close()
    _print_kv("ct ingest", report.fields())
    return EXIT_OK


def cmd_ct_build(args: argparse.Namespace) -> int:
    from .conversation.build import build_tree
    from .review.provider import make_provider
    paths=resolve_paths(); _require_home(paths)
    cfg=load_config(paths.config, require_projects=False)
    override=getattr(args, 'provider', None)
    if override in ('none', 'fake'):  # 試験用・停止の明示指定は従来どおり
        provider_name, model, effort = override, getattr(args,'model',None), getattr(args,'effort',None)
    else:
        selected=select_function('ct_summary', cfg, provider=override)
        provider_name=selected.provider
        model=getattr(args,'model',None) or selected.model
        effort=getattr(args,'effort',None) or selected.effort
    provider=None
    if not args.dry_run and provider_name != 'none':
        if provider_name == 'apple-fm' and not getattr(args,'model',None):
            # 既定は fm respond の直接呼出（件別 timeout 60 秒）。失敗・timeout の該当1件だけ luna へ回す
            from .conversation.apple_fm import AppleFmProvider, FallbackSummaryProvider
            provider=FallbackSummaryProvider(AppleFmProvider(), make_provider('pi', purpose='conversation_summary'))
        else:
            provider=make_provider(provider_name, model=model, effort=effort, purpose='conversation_summary')
    lock = WriterLock(paths.lock)
    if args.dry_run:
        # Never invoke _open_db here: its schema migration path may back up/write the DB.
        conn = _open_db_as_is(paths)
    else:
        lock.__enter__()
        conn = _open_db(paths)
    try:
        result=build_tree(conn, provider, line_limit=cfg.conversation.line_max_bytes, limit=args.limit,
                          daily_budget=cfg.review.daily_token_budget, timezone_name=cfg.timezone, dry_run=args.dry_run,
                          hermes_db=cfg.conversation.hermes_db, claude_jsonl=cfg.conversation.claude_jsonl,
                          redactor=_redactor(paths),
                          max_input_tokens=cfg.review.review_max_input_tokens, retry_failed=args.retry_failed,
                          origin=None if hasattr(provider, 'fallback_gate') or not provider else (provider_name, getattr(provider, 'last_model', None) or getattr(provider, 'model', None), getattr(provider, 'effort', None)), conv_id=getattr(args, "conversation", "main"))
    finally:
        conn.close()
        if not args.dry_run:
            lock.__exit__(None, None, None)
    _print_kv('ct build', {'calls':result.calls,'built':result.built,'dry_run':args.dry_run,'budget':result.budget_exhausted,'usage_limit':result.usage_limit,'failures':result.failures,'failure_kinds':result.failure_kinds})
    result_sink = getattr(args, '_result_sink', None)
    if result_sink is not None:
        result_sink.append(result)
    return EXIT_ERROR if result.stopped_after_errors else EXIT_BUDGET if result.budget_exhausted or result.usage_limit else EXIT_OK


def cmd_ct_view(args: argparse.Namespace) -> int:
    from .conversation.view import refresh_view, latest_view
    paths=resolve_paths(); _require_home(paths)
    if args.refresh:
        with WriterLock(paths.lock):
            conn=_open_db(paths)
            try:
                _, warning=refresh_view(conn, conv_id=getattr(args, "conversation", "main"))
                if warning: print('警告: 親が未生成のため上限を超過した view を保存')
            finally: conn.close()
    conn=_open_db(paths,query_only=True)
    try:
        view=latest_view(conn, getattr(args, "conversation", "main"))
        if view is None: raise ConfigError('保存済み view がありません（ct view --refresh を実行）')
        if getattr(args, "summary", False):
            print(f"ct view: entries={len(view['entries'])}")
        else:
            print(view['body'])
    finally: conn.close()
    return EXIT_OK


def cmd_ct_pi_register(args: argparse.Namespace) -> int:
    from .conversation.ingest import register_pi_session
    paths = resolve_paths()
    _require_home(paths)
    try:
        with WriterLock(paths.lock):
            conn = _open_db(paths)
            try:
                register_pi_session(conn, args.session, args.conversation, args.leaf)
            finally:
                conn.close()
    except FileNotFoundError:
        print("ct pi register: session path がありません", file=sys.stderr)
        return EXIT_ERROR
    except (ValueError, OSError) as exc:
        print(f"ct pi register: 登録できません: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    print("ct pi register: registered")
    return EXIT_OK


def cmd_chat_sync(args: argparse.Namespace) -> int:
    """同期対象を発見してセッション別logへ追加する。旧ctコマンドは変更しない。"""
    paths=resolve_paths(); _require_home(paths)
    cfg=load_config(paths.config,require_projects=False)
    try:
        from .chat.ingest import discover_sources, sync
        sources=discover_sources(Path.home(),cfg)
        with WriterLock(paths.lock):
            conn=_open_db(paths)
            try:
                from .chat.store import ensure_schema as ensure_chat_schema
                ensure_chat_schema(conn)
                redactor=_redactor(paths)
                results=sync(conn,sources,redactor,projects=cfg.projects,time_budget_seconds=2.0,
                             hermes_sources=cfg.conversation.hermes_sources)
                from .chat.links import default_workspace_root,reconcile_task_workspaces
                reconcile_task_workspaces(conn,default_workspace_root(),redactor)
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
            finally:
                conn.close()
    except (ValueError,OSError,sqlite3.Error) as exc:
        print(f"chat sync: failed without committing: {type(exc).__name__}",file=sys.stderr)
        return EXIT_ERROR
    print("chat sync: "+" ".join(f"{r['log_id']}+{r['added']} pending={r['pending']}" for r in results))
    return EXIT_OK


def cmd_chat_mcp(args: argparse.Namespace) -> int:
    """Serve read-only stdio MCP tools for one registered chat log."""
    paths = resolve_paths(); _require_home(paths)
    try:
        cfg = load_config(paths.config, require_projects=False)
        with WriterLock(paths.lock):
            conn = _open_db(paths)
            try:
                row = conn.execute("SELECT project FROM logs WHERE log_id=?", (args.log,)).fetchone()
                if row is None:
                    raise ValueError("unknown session log")
                from .chat.mcp import MemoryMCP, serve
                project = row["project"] if hasattr(row, "keys") else row[0]
                access = "full" if cfg.access == "full" else "project"
                server = MemoryMCP(conn, own_log=args.log, scope=access, project=project)
                serve(server)
            finally:
                conn.close()
    except (ValueError, OSError, sqlite3.Error, ConfigError) as exc:
        print(f"chat mcp: failed: {type(exc).__name__}", file=sys.stderr)
        return EXIT_ERROR
    return EXIT_OK


def cmd_chat_view(args: argparse.Namespace) -> int:
    """指定した session log の view を合成し、機能選択で許可された実行役だけで要約する。"""
    paths=resolve_paths(); _require_home(paths)
    try:
        with WriterLock(paths.lock):
            conn=_open_db(paths)
            try:
                from .chat.view import SummaryNotInvoked, build_view
                if conn.execute('SELECT 1 FROM logs WHERE log_id=?',(args.log,)).fetchone() is None:
                    raise ValueError('unknown session log')
                from .review.provider import make_provider
                from .function_select import select_function
                try:
                    summary_selection=select_function("ct_summary",load_config(paths.config,require_projects=False))
                    planned_local_fm=(summary_selection.provider=="apple-fm" and summary_selection.model=="fm/system" and summary_selection.effort in (None,"off"))
                except Exception:
                    summary_selection=None
                    planned_local_fm=False
                provider_state={"provider":None,"resolved":False}
                def summarize(lines):
                    if not provider_state["resolved"]:
                        try:
                            selection=summary_selection
                            if selection is None:
                                raise ValueError("summary provider selection unavailable")
                            local_fm=(selection.provider=="apple-fm" and selection.model=="fm/system" and selection.effort in (None,"off"))
                            if local_fm:
                                from .conversation.apple_fm import AppleFmProvider, FallbackSummaryProvider
                                provider=FallbackSummaryProvider(AppleFmProvider(),make_provider("pi",purpose="conversation_summary"))
                                provider.fallback_gate=lambda: bool(getattr(summarize,"fallback_allowed",False))
                                provider_state["provider"]=provider
                            else:
                                provider_state["provider"]=make_provider(selection.provider,model=selection.model,effort=selection.effort,purpose="conversation_summary")
                            summarize.budget_exempt=local_fm
                        except Exception:
                            provider_state["warning"]="no_summary_provider_available"
                            raise SummaryNotInvoked("summary provider could not be prepared") from None
                        provider_state["resolved"]=True
                    provider=provider_state["provider"]
                    if provider is None:
                        provider_state["warning"]="no_summary_provider_available"
                        raise SummaryNotInvoked("summary provider unavailable")
                    prompt=("Summarize these adjacent conversation lines in Japanese or their original language. "
                            "Preserve useful facts, be concise, and keep the result within 512 UTF-8 bytes.\n" + "\n".join(lines))
                    summarize.last_usage = None
                    usage_cleared = True
                    for active_provider in (provider, getattr(provider, "primary", None), getattr(provider, "fallback", None)):
                        if active_provider is not None:
                            try:
                                active_provider.last_usage = None
                            except (AttributeError, TypeError):
                                usage_cleared = False
                    try:
                        response=provider.complete(prompt)
                    except Exception:
                        summarize.last_usage = getattr(provider, "last_usage", None) if usage_cleared else None
                        summarize.last_fm_failure_kind = getattr(provider, "last_fm_failure_kind", "none")
                        raise
                    usage=getattr(provider,"last_usage",None) if usage_cleared else None
                    summarize.last_usage = usage
                    summarize.last_fm_failure_kind = getattr(provider, "last_fm_failure_kind", "none")
                    usage_tokens=sum(usage) if isinstance(usage,tuple) and len(usage)==2 and all(isinstance(x,int) and not isinstance(x,bool) and x>=0 for x in usage) else None
                    from .chat.view import SummaryResult
                    exempt=getattr(provider,"last_exempt",getattr(provider,"budget_exempt",False)) is True
                    known=isinstance(getattr(provider,"name",None),str) and bool(provider.name)
                    return SummaryResult(response,usage_tokens,provider_known=known,budget_exempt=exempt)
                summarize.budget_exempt=planned_local_fm
                def reserve_summary(lines):
                    prompt=("Summarize these adjacent conversation lines in Japanese or their original language. "
                            "Preserve useful facts, be concise, and keep the result within 512 UTF-8 bytes.\n" + "\n".join(lines))
                    # Conservative input-byte estimate plus the desired 512-byte result.
                    return len(prompt.encode("utf-8")) + 512
                result=build_view(conn,args.log,args.budget,summarize=summarize,reserve_tokens=reserve_summary,daily_token_limit=200_000)
                conn.commit()
            finally:
                conn.close()
    except (ValueError,OSError,sqlite3.Error) as exc:
        print(f"chat view: failed: {type(exc).__name__}",file=sys.stderr)
        return EXIT_ERROR
    warnings=set(result.get("summary_warnings",()))
    if provider_state.get("warning"):
        warnings.add(provider_state["warning"])
    warning_text={
        "no_summary_provider_available":"要約Providerが無いため未要約行を表示します",
        "summary_provider_failed":"要約Providerが失敗したため未要約行を表示します",
        "summary_provider_unavailable":"要約Providerが無いため未要約行を表示します",
        "daily_summary_budget_insufficient_for_reservation":"要約日次枠の残量が保守的予約に足りないため未要約行を表示します",
        "actual_summary_usage_exceeded_budget":"実usageが残量を超えたため消費を記録し当日以後の要約を停止しました",
        "failed_summary_usage_unknown_reserved":"失敗時usage不明のため予約量を消費として計上しました",
        "summary_usage_unknown_reserved":"実行役またはusageが不明のため保守的予約を消費として計上しました",
        "summary_usage_estimated_from_utf8_upper_bound":"usage不明の成功をUTF-8 byte上界で見積もり計上しました",
        "summary_usage_local_fm_exempt":"Apple FMは日次サブスクリプション枠から除外し推定usageを別記録しました",
        "summary_usage_bound_unavailable":"安全なusage上界を設定できないため要約を実行しません",
    }
    for warning in sorted(warnings):
        print("chat view: "+warning_text.get(warning,"要約できないため未要約行を表示します"),file=sys.stderr)
    print(result['text'])
    return EXIT_OK


def cmd_ct_sync(args: argparse.Namespace) -> int:
    """取込・木の生成・view・index を順に更新する。"""
    paths = resolve_paths()
    _require_home(paths)
    cfg = load_config(paths.config, require_projects=False)
    try:
        with WriterLock(paths.lock):
            conn = _open_db(paths)
            try:
                from .conversation.ingest import sync_registered_pi
                sync_registered_pi(conn, cfg, _redactor(paths))
            finally:
                conn.close()
    except (ValueError, OSError) as exc:
        print(f"ct sync: 登録済み Pi session の同期に失敗: {exc}", file=sys.stderr)
        return EXIT_ERROR
    print("ct sync: ingest")
    conversation = getattr(args, "conversation", None)
    code = cmd_ct_ingest(argparse.Namespace(full=False, conversation=conversation))
    if code != EXIT_OK:
        return code

    if conversation is None:
        paths = resolve_paths()
        conn = _open_db(paths, query_only=True)
        try:
            conversations = [row[0] for row in conn.execute(
                "SELECT conv_id FROM ct_conversations ORDER BY conv_id").fetchall()]
        finally:
            conn.close()
        # main の互換動作（優先順・index.md）を保ち、未登録DBでも従来どおり main を処理する。
        conversations = sorted(set(conversations) | {"main"}, key=lambda cid: (cid != "main", cid))
    else:
        # 明示指定時は既存どおり指定した会話だけを処理する。
        conversations = [conversation]

    remaining = args.limit
    build_code = EXIT_OK
    print("ct sync: build")
    for conv_id in conversations:
        results = []
        current_code = cmd_ct_build(argparse.Namespace(
            dry_run=False, retry_failed=False, limit=remaining, provider=None, model=None, effort=None,
            conversation=conv_id, _result_sink=results))
        if results:
            remaining = max(0, remaining - results[0].calls)
        if current_code not in (EXIT_OK, EXIT_BUDGET):
            return current_code
        if current_code == EXIT_BUDGET:
            build_code = EXIT_BUDGET

    # 予算超過時も取り込み済みデータの view と index は全会話で更新する。
    for conv_id in conversations:
        print("ct sync: view")
        view_code = cmd_ct_view(argparse.Namespace(refresh=True, summary=True, conversation=conv_id))
        if view_code != EXIT_OK:
            return view_code
        print("ct sync: index")
        index_code = cmd_ct_index(argparse.Namespace(write=True, conversation=conv_id))
        if index_code != EXIT_OK:
            return index_code
    return build_code


def cmd_ct_index(args: argparse.Namespace) -> int:
    from .conversation.index import render_index, write_index
    paths=resolve_paths(); _require_home(paths)
    conn=_open_db(paths,query_only=not args.write)
    conv_id=getattr(args, "conversation", "main")
    from .conversation.schema import validate_conv_id
    try:
        conv_id = validate_conv_id(conv_id)
        text=render_index(conn, conv_id=conv_id)
    finally: conn.close()
    if args.write:
        index_path = paths.home/'conversation'/'index.md' if conv_id == 'main' else paths.home/'conversation'/conv_id.replace(':', '-')/'index.md'
        write_index(index_path,text)
    else: print(text,end='')
    return EXIT_OK


def cmd_ct_expand(args: argparse.Namespace) -> int:
    from .conversation.expand import run_expand
    paths = resolve_paths()
    _require_home(paths)
    cfg = load_config(paths.config, require_projects=False)
    redactor = _redactor(paths)
    conn = _open_db(paths, query_only=True)
    try:
        run_expand(conn, cfg, redactor, args.id, args.size, project=getattr(args, 'project', None), conv_id=getattr(args, 'conversation', 'main'))
    finally:
        conn.close()
    return EXIT_OK


def cmd_run(args: argparse.Namespace) -> int:
    """discover → （parser_version が異なる世代の再取込）→ ingest。P1 は取込まで 提供元（Provider）は初期化しない。"""
    paths = resolve_paths()
    _require_home(paths)
    cfg = load_config(paths.config)
    redactor = _redactor(paths)
    with WriterLock(paths.lock):
        conn = _open_db(paths)
        try:
            found = discover(conn, cfg)
            reingest = reingest_stale(conn, cfg, redactor)
            ingested = run_ingest(conn, cfg, redactor)
        finally:
            conn.close()
    discover_fields = _fields(found, DISCOVER_FIELDS)
    ingest_fields = _ingest_fields(ingested)
    _print_kv("discover", discover_fields)
    if reingest.generations_reingested or reingest.generations_skipped:
        _print_kv("reingest", _fields(reingest, ("generations_reingested", "generations_skipped", "events_added")))
    _print_kv("ingest", ingest_fields)
    code = EXIT_ERROR if (found.errors or ingested.errors) else EXIT_OK
    write_run_log(paths, cfg.timezone, "run", {**discover_fields, **ingest_fields,
                                                "reingested": reingest.generations_reingested}, code)
    return code


def cmd_triage(args: argparse.Namespace) -> int:
    """Safe persisted events → deterministic digest and judge queue; never calls a provider."""
    paths = resolve_paths()
    _require_home(paths)
    cfg = load_config(paths.config)
    if _has_v2_migration_marker(paths.db):
        print("triage: legacy digest pipeline is disabled for the v2 database")
        return EXIT_OK
    with WriterLock(paths.lock):
        conn = _open_db(paths)
        try:
            report = triage_events(conn, cfg.projects)
        finally:
            conn.close()
    _print_kv("triage", report)
    write_run_log(paths, cfg.timezone, "triage", report, EXIT_OK)
    return EXIT_OK


def _publish_planned_projections(paths: Paths) -> int:
    """Refresh only managed project projections planned by a successful knowledge write."""
    from .project_projection import publish
    from .skill_delivery import synchronize_registered
    conn = _open_db(paths)
    failed = 0
    try:
        scopes = [row[0] for row in conn.execute(
            "SELECT DISTINCT project_id FROM projections WHERE state='planned' AND agent_kind='all' AND project_id<>'global'")]
        for project_id in scopes:
            try:
                if paths.projection.is_symlink():
                    raise ValueError("projection root must not be a symlink")
                managed_root = paths.home.resolve() / paths.projection.name
                current = publish(conn, project_id, managed_root)
                project = conn.execute("SELECT paths_json FROM projects WHERE project_id=? AND scope='project'", (project_id,)).fetchone()
                allowed_roots = {str(Path(value).resolve()) for value in json.loads(project["paths_json"])} if project else set()
                synchronize_registered(managed_root / project_id, current, allowed_roots=allowed_roots)
            except (OSError, ValueError, sqlite3.Error) as exc:
                print(f"projection: failed ({type(exc).__name__})")
                # Only fixed provenance diagnostics are safe to expose; arbitrary
                # exceptions can contain paths or source content.
                safe_reasons = {
                    "chat interval provenance messages missing",
                    "historic chat provenance messages missing",
                    "chat candidate provenance messages missing",
                    "chat candidate provenance source or generation missing",
                    "chat provenance project mismatch",
                    "invalid chat interval provenance",
                    "invalid chat provenance",
                    "invalid chat candidate identities",
                    "invalid historic chat identities",
                    "published knowledge has no verified provenance",
                }
                if isinstance(exc, ValueError) and str(exc) in safe_reasons:
                    print(f"projection: {exc}")
                failed += 1
                with write_transaction(conn):
                    conn.execute("UPDATE projections SET state='failed' WHERE project_id=? AND agent_kind='all' AND state='planned'",
                                 (project_id,))
                continue
            with write_transaction(conn):
                conn.execute("UPDATE projections SET state='installed',applied_at=? WHERE project_id=? AND agent_kind='all' AND state='planned'",
                             (now_iso(), project_id))
    finally:
        conn.close()
    return failed


def _chat_summary_callbacks(cfg):
    from .function_select import select_function
    selected = select_function("ct_summary", cfg)
    local_fm = selected.provider == "apple-fm" and selected.model == "fm/system" and selected.effort in (None, "off")
    state = {"resolved": False, "provider": None}
    def summarize(lines):
        if not state["resolved"]:
            from .review.provider import make_provider
            if local_fm:
                from .conversation.apple_fm import AppleFmProvider, FallbackSummaryProvider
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
            summarize.last_fm_failure_kind = getattr(provider, "last_fm_failure_kind", "none")
            raise
        usage = getattr(provider, "last_usage", None) if usage_cleared else None
        summarize.last_usage = usage
        summarize.last_fm_failure_kind = getattr(provider, "last_fm_failure_kind", "none")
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


def _has_v2_migration_marker(db_path: Path) -> bool:
    if not Path(db_path).exists():
        return False
    try:
        conn = sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)
        try:
            has_meta = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'").fetchone()
            return bool(has_meta and conn.execute(
                "SELECT 1 FROM meta WHERE key='memory_v2_migration' AND value='1'").fetchone())
        finally:
            conn.close()
    except sqlite3.Error as exc:
        raise ConfigError(f"migration marker cannot be verified for {db_path}: {type(exc).__name__}") from None


def _run_chat_learn_cli(paths, cfg, provider, redactor, limit):
    from .chat.ingest import discover_sources, sync
    from .chat.segment import ensure_schema as ensure_segment_schema, extract_triage_candidates, triage_intervals
    from .chat.store import ensure_schema as ensure_chat_schema
    from .chat.view import build_view
    from .chat.candidate_view import build_candidate_view
    from .learn import LearnReport, run_chat_candidate_learn, run_learn
    from .chat.requeue import (pending as pending_retries, valid_request, source_identity,
                               request_reason, request_snapshot, make_snapshot, binding, finish as finish_retry)
    conn = _open_db(paths)
    try:
        ensure_chat_schema(conn)
        ensure_segment_schema(conn)
        retry_rows = pending_retries(conn)
        sources = discover_sources(Path.home(), cfg)
        sync(conn, sources, redactor, projects=cfg.projects, time_budget_seconds=2.0,
             hermes_sources=cfg.conversation.hermes_sources)
        migrated = conn.execute("SELECT 1 FROM meta WHERE key='memory_v2_migration' AND value='1'").fetchone()
        if migrated and not retry_rows:
            projects = tuple(project.id for project in cfg.projects)
            if not projects:
                return LearnReport(stopped="idle")
            placeholders = ",".join("?" for _ in projects)
            has_chat_logs = conn.execute(
                f"SELECT 1 FROM logs WHERE project IN ({placeholders}) AND total>0 LIMIT 1", projects).fetchone()
            if not has_chat_logs:
                return LearnReport(stopped="idle")
        # Reuse the existing deterministic segment/triage decisions only; never create digests or review jobs here.
        found = discover(conn, cfg)
        reingest_stale(conn, cfg, redactor)
        ingested = run_ingest(conn, cfg, redactor)
        # Event ingestion can expose decisions whose chat messages were absent during
        # the first sync. Give chat sources one more cooperative sync window before triage.
        sync_reports = sync(conn, sources, redactor, projects=cfg.projects, time_budget_seconds=2.0,
                            hermes_sources=cfg.conversation.hermes_sources)
        pending_sources = {item['source_key'] for item in sync_reports
                           if item.get('pending') is None or item.get('pending', 0) > 0}
        retry_pending_sources = set(pending_sources)
        visited_sources = {item['source_key'] for item in sync_reports}
        # A previously recorded source that was not discovered this time is not
        # evidence that its cached messages are current.
        for item in conn.execute('SELECT DISTINCT l.agent,cs.source_path FROM chat_sources cs JOIN logs l ON l.log_id=cs.log_id'):
            key = f"{item['agent']}:{Path(item['source_path']).expanduser().resolve()}"
            if key not in visited_sources:
                pending_sources.add(key)
        conn.commit()
        projects = tuple(project.id for project in cfg.projects)
        if not projects and not retry_rows:
            return None
        placeholders = ",".join("?" for _ in projects)
        has_chat_logs = conn.execute(
            f"SELECT 1 FROM logs WHERE project IN ({placeholders}) AND total>0 LIMIT 1", projects).fetchone()
        logs = conn.execute(
            f"SELECT log_id,total FROM logs WHERE project IN ({placeholders}) AND total>0 ORDER BY updated_at,log_id",
            projects).fetchall()
        if not logs and not retry_rows:
            return None
        retry_map = {(r['log_id'], r['start_seq'], r['end_seq']): r for r in retry_rows}
        retried, retry_identities = set(), set()
        for saved in conn.execute('''SELECT r.request_id,r.state,r.source_binding,r.source_identity,j.*
                FROM chat_retry_requests r JOIN chat_learn_jobs j ON j.job_id=r.job_id'''):
            snap = request_snapshot(conn, saved['request_id'])
            if not snap or snap.get('project') not in projects:
                continue
            candidate = snap.get('candidate')
            if (make_snapshot(conn, saved, candidate_override=candidate) != snap
                    or binding(conn, saved, candidate_override=candidate) != saved['source_binding']):
                continue
            retry_identities.add(saved['source_identity'])
            if saved['state'] == 'completed':
                retried.add((saved['log_id'], saved['start_seq'], saved['end_seq']))
        if retry_rows:
            print(f"learn retry: pending={len(retry_rows)} failed_time_unknown={max(r['failed_time_unknown'] for r in retry_rows)}; jobなしの過去失敗は件数不明")
        pending = []
        candidates_pending = []
        interval_errors = {}
        sync_pending = 0
        for row in logs:
            log_agent = conn.execute("SELECT agent FROM logs WHERE log_id=?", (row['log_id'],)).fetchone()[0]
            source_count = conn.execute("SELECT COUNT(DISTINCT source_id) FROM messages WHERE log_id=?", (row["log_id"],)).fetchone()[0]
            native = log_agent in ('codex', 'claude_code')
            candidates, errors = extract_triage_candidates(conn, row["log_id"], cfg.projects, pending_sources=pending_sources) if native or source_count > 1 else ([], [])
            for error in errors:
                if error == 'triage_chat_sync_pending':
                    sync_pending += 1
                else:
                    interval_errors[error] = interval_errors.get(error, 0) + 1
            native_intervals = []
            retry_intervals = []
            for candidate in candidates:
                candidate_key = ('candidate-job:' + hashlib.sha256(candidate['candidate_id'].encode()).hexdigest(), 0, 0)
                interval_key = (row['log_id'], candidate['start_seq'], candidate['end_seq'])
                candidate_retry = retry_map.get(candidate_key)
                interval_retry = retry_map.get(interval_key)
                candidate_identity = source_identity(conn, {'log_id': candidate_key[0], 'start_seq': 0, 'end_seq': 0}) if retry_identities else None
                identity_done = candidate_identity in retry_identities and not candidate_retry and not interval_retry
                done = identity_done or candidate_key in retried or conn.execute("SELECT 1 FROM chat_learn_jobs WHERE log_id=? AND start_seq=0 AND end_seq=0 AND state='completed'", (candidate_key[0],)).fetchone()
                if not done and candidate['end_seq'] - candidate['start_seq'] + 1 == len(candidate['message_ids']):
                    done = interval_key in retried or conn.execute("SELECT 1 FROM chat_learn_jobs WHERE log_id=? AND start_seq=? AND end_seq=? AND state='completed'", interval_key).fetchone()
                if candidate_retry:
                    if valid_request(conn, candidate_retry['request_id'], candidate_retry['job_id']):
                        candidates_pending.append((candidate, candidate_retry['request_id']))
                elif not done or interval_retry:
                    if native and source_count == 1 and candidate['end_seq'] - candidate['start_seq'] + 1 == len(candidate['message_ids']):
                        native_intervals.append((candidate['start_seq'], candidate['end_seq']))
                    elif interval_retry and candidate['end_seq'] - candidate['start_seq'] + 1 == len(candidate['message_ids']):
                        retry_intervals.append((candidate['start_seq'], candidate['end_seq']))
                    elif not done and not interval_retry:
                        candidates_pending.append((candidate, None))
            ranges, range_errors = triage_intervals(conn, row["log_id"], cfg.projects, pending_sources=pending_sources)
            if candidates:
                range_errors = [error for error in range_errors if error != "triage_segments_interleave_chat_sources"]
            for error in range_errors:
                if error == "triage_chat_sync_pending":
                    sync_pending += 1
                    continue
                interval_errors[error] = interval_errors.get(error, 0) + 1
            candidate_ranges = {(c["start_seq"], c["end_seq"]) for c in candidates} - set(retry_intervals)
            # Native ranges may only come from validated, contiguous candidates.
            if native:
                ranges = native_intervals
                candidate_ranges = set()
            else:
                ranges = list(dict.fromkeys([*ranges, *retry_intervals]))
            for start_seq, end_seq in ranges:
                if (start_seq, end_seq) in candidate_ranges:
                    continue
                done = (row['log_id'], start_seq, end_seq) in retried or conn.execute("SELECT 1 FROM chat_learn_jobs WHERE log_id=? AND start_seq=? AND end_seq=? AND state='completed'",
                                    (row["log_id"], start_seq, end_seq)).fetchone()
                retry = retry_map.get((row['log_id'], start_seq, end_seq))
                if not retry and retry_identities:
                    identity = source_identity(conn, {'log_id': row['log_id'], 'start_seq': start_seq, 'end_seq': end_seq})
                    done = done or identity in retry_identities
                if not retry and not done:
                    pending.append((row['log_id'], start_seq, end_seq, None))
        # Requests are resolved from their immutable evidence, not the current triage partition.
        candidates_pending = [(c, r) for c, r in candidates_pending if r is None]
        retry_work = []
        retry_messages = set()
        # Keep completed snapshots from being replayed through a differently
        # partitioned ordinary interval on a later invocation as well.
        for old in conn.execute("""SELECT r.request_id,r.source_binding,j.* FROM chat_retry_requests r
                JOIN chat_learn_jobs j ON j.job_id=r.job_id WHERE r.state='completed'
                AND EXISTS (SELECT 1 FROM chat_retry_attempts a WHERE a.request_id=r.request_id AND a.outcome='completed')"""):
            snap = request_snapshot(conn, old['request_id'])
            if not snap:
                continue
            candidate = snap.get('candidate')
            current = make_snapshot(conn, old, candidate_override=candidate)
            if (current != snap or binding(conn, old, candidate_override=candidate) != old['source_binding']):
                continue
            retry_messages.update((snap['log_id'], item[1], item[2]) for item in snap['messages'])
        for req in retry_rows:
            reason = request_reason(conn, req['request_id'], req['job_id'], projects)
            if reason:
                with write_transaction(conn):
                    finish_retry(conn, req['request_id'], 'stale', reason, 0, 0, 0, 0)
                print(f"learn retry: request={req['request_id']} stale={reason}")
                interval_errors[reason] = interval_errors.get(reason, 0) + 1
                continue
            snap = request_snapshot(conn, req['request_id'])
            agent = snap['agent']
            retry_messages.update((snap['log_id'], item[1], item[2]) for item in snap['messages'])
            waiting = False
            for source in {item[1] for item in snap['messages']}:
                source_row = conn.execute('SELECT source_path FROM chat_sources WHERE log_id=? AND source_id=?',
                                          (snap['log_id'], source)).fetchone()
                if source_row and f"{agent}:{Path(source_row[0]).expanduser().resolve()}" in retry_pending_sources:
                    waiting = True
            if waiting:
                sync_pending += 1
                continue
            if snap['candidate'] is not None:
                target = dict(snap['candidate'])
                target['message_ids'] = json.loads(target['message_ids_json'])
                retry_work.append(('candidate', target, req['request_id']))
            else:
                retry_work.append(('interval', (snap['log_id'], snap['start_seq'], snap['end_seq']), req['request_id']))
        # Split only at a proven user-turn boundary. Never silently drop new
        # messages or manufacture context when the overlap cuts through a turn.
        def uncovered_runs(log_id, rows):
            masked = [(log_id, row['source_id'], row['source_uid']) in retry_messages for row in rows]
            if not any(masked):
                return None
            runs = []
            i = 0
            while i < len(rows):
                if masked[i]:
                    i += 1
                    continue
                start = i
                while i < len(rows) and not masked[i]:
                    i += 1
                if (rows[start]['kind'] != 'user' or rows[i - 1]['kind'] == 'user'
                        or (i < len(rows) and rows[i]['kind'] != 'user')):
                    interval_errors['retry_partial_overlap_context'] = interval_errors.get('retry_partial_overlap_context', 0) + 1
                    continue
                runs.append(rows[start:i])
            return runs

        split_candidates = []
        for candidate, request_id in candidates_pending:
            rows = conn.execute('''SELECT seq,source_id,source_uid,kind FROM messages
                WHERE log_id=? AND source_id=? AND seq BETWEEN ? AND ? ORDER BY seq''',
                (candidate['log_id'], candidate['source_id'], candidate['start_seq'], candidate['end_seq'])).fetchall()
            if [r['source_uid'] for r in rows] != candidate['message_ids']:
                interval_errors['retry_candidate_changed'] = interval_errors.get('retry_candidate_changed', 0) + 1
                continue
            runs = uncovered_runs(candidate['log_id'], rows)
            if runs is None:
                split_candidates.append((candidate, request_id))
                continue
            for run in runs:
                ids = [r['source_uid'] for r in run]
                encoded = json.dumps(ids, ensure_ascii=False, separators=(',', ':'))
                digest = hashlib.sha256(encoded.encode()).hexdigest()
                log_id, source_id, generation = candidate['log_id'], candidate['source_id'], candidate['generation']
                candidate_id = 'chat-candidate:' + hashlib.sha256(f'{log_id}|{source_id}|{generation}|{digest}'.encode()).hexdigest()[:24]
                start, end = run[0]['seq'], run[-1]['seq']
                conn.execute('''INSERT INTO chat_triage_candidates VALUES (?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(candidate_id) DO UPDATE SET start_seq=excluded.start_seq,end_seq=excluded.end_seq''',
                    (candidate_id, log_id, candidate['agent'], source_id, generation, start, end, encoded, digest))
                derived = dict(candidate, candidate_id=candidate_id, start_seq=start, end_seq=end,
                               message_ids=ids, message_ids_hash=digest)
                job_key = 'candidate-job:' + hashlib.sha256(candidate_id.encode()).hexdigest()
                if not conn.execute("SELECT 1 FROM chat_learn_jobs WHERE log_id=? AND state='completed'", (job_key,)).fetchone():
                    split_candidates.append((derived, None))
        candidates_pending = split_candidates
        split_intervals = []
        for log_id, start, end, request_id in pending:
            rows = conn.execute('SELECT seq,source_id,source_uid,kind FROM messages WHERE log_id=? AND seq BETWEEN ? AND ? ORDER BY seq',
                                (log_id, start, end)).fetchall()
            if [r['seq'] for r in rows] != list(range(start, end + 1)):
                interval_errors['retry_interval_changed'] = interval_errors.get('retry_interval_changed', 0) + 1
                continue
            runs = uncovered_runs(log_id, rows)
            if runs is None:
                split_intervals.append((log_id, start, end, request_id))
            else:
                for run in runs:
                    a, b = run[0]['seq'], run[-1]['seq']
                    if not conn.execute("SELECT 1 FROM chat_learn_jobs WHERE log_id=? AND start_seq=? AND end_seq=? AND state='completed'", (log_id, a, b)).fetchone():
                        split_intervals.append((log_id, a, b, None))
        pending = split_intervals
        report = LearnReport(stopped="waiting_chat_sync" if sync_pending else "limit")
        report.failed = sum(interval_errors.values())
        report.failures.update(interval_errors)
        if not pending and not candidates_pending and not retry_work:
            if has_chat_logs or retry_rows:
                report.stopped = "interval_error" if interval_errors else ("waiting_chat_sync" if sync_pending else "idle")
                return report
            return None
        if provider is None:
            return LearnReport(stopped="provider_unavailable")
        summarize, reserve = _chat_summary_callbacks(cfg)
        # One budget shared by session-view and candidate folding for this learn
        # invocation. Count attempts (including provider failures), not successes.
        from .chat.view import MAX_SUMMARY_CALLS_PER_LEARN, SummaryNotInvoked
        summary_calls = 0
        provider_summarize = summarize
        def summarize(lines):
            nonlocal summary_calls
            if provider_summarize is None:
                raise SummaryNotInvoked("summary provider unavailable")
            if summary_calls >= MAX_SUMMARY_CALLS_PER_LEARN:
                summarize.limit_reached = True
                raise SummaryNotInvoked("per-learn summary call limit reached")
            summary_calls += 1
            provider_summarize.fallback_allowed = getattr(summarize, "fallback_allowed", False)
            return provider_summarize(lines)
        summarize.budget_exempt = getattr(provider_summarize, "budget_exempt", False)
        work = retry_work + [('candidate', candidate, request_id) for candidate, request_id in candidates_pending]
        work += [('interval', (log_id, start, end), request_id) for log_id, start, end, request_id in pending]
        # Interleave retries and new work; for limit=1 the latest audit alternates them.
        retries = sorted((w for w in work if w[2] is not None), key=lambda w: w[2])
        ordinary = [w for w in work if w[2] is None]
        latest = conn.execute("SELECT job_ref FROM audit_metrics WHERE job_kind='learn' ORDER BY metric_id DESC LIMIT 1").fetchone()
        ordinary_first = bool(limit == 1 and latest and str(latest[0]).startswith('retry-attempt:'))
        work = []
        while retries or ordinary:
            if ordinary_first and ordinary:
                work.append(ordinary.pop(0))
            if retries:
                work.append(retries.pop(0))
            if not ordinary_first and ordinary:
                work.append(ordinary.pop(0))
        for kind, target, request_id in work[:limit]:
            try:
                if kind == 'candidate':
                    candidate = target
                    view = build_candidate_view(conn, candidate, budget=4000, summarize=summarize,
                                               reserve_tokens=reserve, daily_token_limit=200_000)
                    conn.commit()
                    if 'fold_pending' in view.get('warnings', []):
                        report.stopped = 'waiting_fold'
                        break
                    item = run_chat_candidate_learn(
                        paths.db, cfg, provider, redactor, candidate_id=view['candidate_id'],
                        log_id=candidate['log_id'], message_ids=candidate['message_ids'],
                        start_seq=candidate['start_seq'], end_seq=candidate['end_seq'],
                        rendered_view=view['text'], view_candidate_id=view['candidate_id'],
                        view_message_ids_hash=view['message_ids_hash'], retry_request_id=request_id)
                else:
                    log_id, start_seq, end_seq = target
                    view_result = build_view(conn, log_id, 4000, summarize=summarize,
                                             reserve_tokens=reserve, daily_token_limit=200_000,
                                             interval=(start_seq, end_seq))
                    if (getattr(summarize, 'limit_reached', False)
                            or 'fold_pending' in view_result.get('summary_warnings', [])):
                        report.stopped = 'waiting_fold'
                        break
                    conn.execute("""DELETE FROM fold_queue WHERE log_id=? AND EXISTS (
                        SELECT 1 FROM chat_nodes n WHERE n.log_id=fold_queue.log_id
                          AND n.level=fold_queue.level AND n.node_index=fold_queue.node_index
                          AND n.method IN ('summary','concat'))""", (log_id,))
                    conn.commit()
                    item = run_learn(paths.db, cfg, provider, redactor,
                                     chat_interval=(log_id, start_seq, end_seq), retry_request_id=request_id)
            except ValueError as exc:
                conn.rollback()
                report.failed += 1
                report.failures[type(exc).__name__] = report.failures.get(type(exc).__name__, 0) + 1
                report.stopped = 'validation_error'
                continue
            for field in ('published', 'no_learn', 'failed', 'duplicate', 'processed', 'input_tokens', 'output_tokens', 'elapsed_ms'):
                setattr(report, field, getattr(report, field) + getattr(item, field))
            for failure_kind, count in item.failures.items():
                report.failures[failure_kind] = report.failures.get(failure_kind, 0) + count
            if item.stopped not in ('limit', 'idle'):
                report.stopped = item.stopped
                if item.stopped in ('budget', 'provider_error', 'waiting_fold', 'usage_limit'):
                    break
        return report
    finally:
        conn.close()


def cmd_learn(args: argparse.Namespace) -> int:
    """chat tree intervals → Provider → validation → shared knowledge publication (legacy digest fallback)."""
    from .learn import run_learn
    from .review.provider import make_provider
    paths = resolve_paths()
    if getattr(args, 'preview', False) or getattr(args, 'requeue', None) or getattr(args, 'since', None) or getattr(args, 'evidence_db', None):
        if not (getattr(args, 'requeue', None) and getattr(args, 'since', None)):
            raise ConfigError('--requeue と --since は併用してください')
        from .chat.requeue_preview import preview
        try:
            if args.preview:
                result = preview(paths.db, args.requeue, args.since, getattr(args, 'evidence_db', None))
                added = None
            else:
                from .chat.requeue import enqueue
                _require_home(paths)
                with WriterLock(paths.lock):
                    with closing(connect(paths.db, create=False)) as conn, write_transaction(conn):
                        result = preview(paths.db, args.requeue, args.since, getattr(args, 'evidence_db', None))
                        added = enqueue(conn, result, args.requeue)
        except (ValueError, sqlite3.Error) as exc:
            raise ConfigError(str(exc)) from None
        print(f"learn retry: outcome={args.requeue} since={args.since} matched={result['matched']} "
              f"invalid_source={result['invalid_source']} failed_time_unknown={result['failed_time_unknown']} "
              f"candidate_unrecoverable={result['candidate_unrecoverable']} evidence_mismatch={result['evidence_mismatch']}")
        print('learn retry: job のない過去の失敗は記録がないため件数不明')
        if added is None:
            print('learn retry: プレビューのみ（追加・実行なし）')
        else:
            print(f'learn retry: queued={added}（通常 learn で優先実行）')
        return EXIT_OK
    _require_home(paths)
    cfg = load_config(paths.config)
    redactor = _redactor(paths)
    selected = select_function("learn", cfg, provider=getattr(args, "provider", None))
    provider_name = selected.provider
    if provider_name == "fake":
        raise ConfigError("learn は fake に対応しない（fake は試験用）")
    # --model / --effort は CLI 指定が最優先 それ以外は選択結果（~/.cos 明示 > 旧 [review] > 既定）
    model = getattr(args, "model", None) or selected.model or None
    effort = getattr(args, "effort", None) or selected.effort or None
    if provider_name != "none":
        try:
            model, effort = resolve_selection(provider_name, model, effort)
        except ValueError as exc:
            raise ConfigError(str(exc)) from None
    provider = None
    if provider_name != "none":
        try:
            provider = make_provider(provider_name, model=model, effort=effort)
        except ValueError as exc:
            raise ConfigError(str(exc)) from None
    with WriterLock(paths.lock):
        migrated = _has_v2_migration_marker(paths.db)
        report = _run_chat_learn_cli(paths, cfg, provider, redactor, args.limit) \
            if migrated or not getattr(args, "legacy_digest", False) else None
        if report is None:
            conn = _open_db(paths)
            try:
                found = discover(conn, cfg)
                reingest_stale(conn, cfg, redactor)
                ingested = run_ingest(conn, cfg, redactor)
                triaged = triage_events(conn, cfg.projects)
            finally:
                conn.close()
            _print_kv("ingest", _ingest_fields(ingested))
            _print_kv("triage", triaged)
            code = EXIT_ERROR if (found.errors or ingested.errors) else EXIT_OK
            if provider is not None:
                report = run_learn(paths.db, cfg, provider, redactor, limit=args.limit)
        else:
            print("chat learn: session intervals processed")
            code = EXIT_OK
        if provider is None:
            print("learn: review.provider = none のため実行役は起動しない")
            fields: dict = {"provider": "none"}
        else:
            projection_errors = _publish_planned_projections(paths)
            fields = {"published": report.published, "no_learn": report.no_learn, "failed": report.failed,
                      "duplicate": report.duplicate, "processed": report.processed, "tokens": report.input_tokens + report.output_tokens,
                      "elapsed_ms": report.elapsed_ms, "stopped": report.stopped,
                      "provider": provider.name, "model": provider.model, "effort": provider.effort or "-",
                      "projections_failed": projection_errors}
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


def _search_print_knowledge(rows):
    for _, row, matched in rows:
        text = " ".join(str(row["text"]).split())
        print(f"{row['kind']} {row['id']} v{row['version']} scope={row['scope']} matched={','.join(matched)}")
        print(f"  {text}")


def cmd_knowledge_search(args: argparse.Namespace) -> int:
    from .conversation.search import search_knowledge
    paths=resolve_paths(); _require_home(paths)
    conn=_open_db(paths, query_only=True)
    try: rows=search_knowledge(conn,args.query,args.project,args.limit)
    finally: conn.close()
    _search_print_knowledge(rows)
    print(f"knowledge search: results={len(rows)}")
    return EXIT_OK


def cmd_ct_origin(args: argparse.Namespace) -> int:
    from .conversation.origin import evidence_rows, knowledge_state, origin_rows
    paths = resolve_paths(); _require_home(paths)
    conn = _open_db(paths, query_only=True)
    try:
        rows = knowledge_state(conn, args.knowledge_id, args.version)
        if not rows:
            print(f"knowledge {args.knowledge_id}: 見つからない")
            return EXIT_OK
        newest = max(int(row['version']) for row in rows)
        for row in rows:
            state = row['status']
            if state == 'published' and int(row['version']) < newest: state = '新しい版あり'
            print(f"knowledge {row['id']} v{row['version']} status={state}")
        refs = origin_rows(conn, args.knowledge_id, args.version)
        if refs:
            print("会話木:")
            for row in refs: print(f"  {row['seq']}:1 session={row['session_id']} message={row['message_uid']}")
        else:
            print("会話木の出所なし")
        evidence = evidence_rows(conn, args.knowledge_id, args.version)
        for row in evidence:
            print(f"知識の由来: v{row['version']} origin={row['origin']} by={row['provider'] or row['author']}")
            if row['digest_id']:
                print(f"原ログ: digest={row['digest_id']} source={row['source_id'] or '-'} generation={row['generation'] or '-'} bytes={row['byte_start'] or 0}:{row['byte_end'] or 0}")
        if not evidence: print("知識の由来記録なし")
    finally: conn.close()
    return EXIT_OK


def cmd_ct_search(args: argparse.Namespace) -> int:
    from .conversation.search import search_tree
    paths=resolve_paths(); _require_home(paths)
    conn=_open_db(paths, query_only=True)
    try: rows=search_tree(conn,args.query,args.project,args.limit,getattr(args, "conversation", "main"))
    finally: conn.close()
    for score,level,idx,line in rows: print(f"{idx * (2 ** level)}:{2 ** level} score={score} {line}")
    print(f"ct search: results={len(rows)}")
    return EXIT_OK


def cmd_ct_ask(args: argparse.Namespace) -> int:
    from .conversation.search import route, search_tree, search_knowledge
    paths=resolve_paths(); _require_home(paths)
    decision,cue=route(args.query)
    conn=_open_db(paths, query_only=True)
    verify_details=[]
    try:
        tree=[]; knowledge=[]
        if decision in ('tree','verify'): tree=search_tree(conn,args.query,args.project,args.limit,getattr(args, "conversation", "main"))
        if decision in ('knowledge','verify'): knowledge=search_knowledge(conn,args.query,args.project,args.limit)
        if decision == 'verify' and args.knowledge:
            from .conversation.origin import knowledge_state
            knowledge = [(1, row, []) for row in knowledge_state(conn, args.knowledge)]
        if decision == 'tree' and not tree: knowledge=search_knowledge(conn,args.query,args.project,args.limit)
        elif decision == 'knowledge' and not knowledge: tree=search_tree(conn,args.query,args.project,args.limit,getattr(args, "conversation", "main"))
        if decision == 'verify':
            from .conversation.origin import knowledge_state
            for _, row, _ in knowledge:
                versions = knowledge_state(conn, row['id'])
                selected = next((v for v in versions if int(v['version']) == int(row['version'])), None)
                newest = max((int(v['version']) for v in versions), default=int(row['version']))
                state = selected['status'] if selected else '状態不明'
                if state == 'published' and int(row['version']) < newest: state = '新しい版あり'
                verify_details.append((row['id'], row['version'], state))
    finally: conn.close()
    searched=[]
    if decision in ('tree','verify'): searched.append('tree')
    if decision in ('knowledge','verify'): searched.append('knowledge')
    if decision == 'tree' and not tree: searched.append('knowledge')
    if decision == 'knowledge' and not knowledge: searched.append('tree')
    first_empty = not (tree if decision == 'tree' else knowledge) if decision != 'verify' else False
    print(f"route={decision} rule=v1 cue={cue or 'なし'} searched={','.join(searched)} empty_first={str(first_empty).lower()}")
    if decision == 'verify':
        from .conversation.origin import read_workspace_status
        workspace_status, workspace_error = read_workspace_status()
        if workspace_error:
            print(f"verify: 作業状態を確認できなかった（{workspace_error}。検索結果だけで正しさを判定しない）")
        else:
            print("verify: Task Workspace の実測")
            for task_id, session_id, state, repos in workspace_status:
                print(f"  task={task_id} session={session_id} state={state}")
                for alias, repo_state in repos:
                    print(f"    repo={alias} state={repo_state}")
        if verify_details:
            for knowledge_id, version, state in verify_details:
                print(f"verify knowledge: {knowledge_id} v{version} status={state}")
        elif args.knowledge:
            print(f"verify knowledge: {args.knowledge} 見つからない")
    if tree:
        print('会話木:')
        for score,level,idx,line in tree: print(f"  {idx * (2 ** level)}:{2 ** level} score={score} {line}")
    if knowledge:
        print('知識:'); _search_print_knowledge(knowledge)
    if not tree and not knowledge: print('結果なし')
    return EXIT_OK


def cmd_knowledge_list(args: argparse.Namespace) -> int:
    paths = resolve_paths()
    _require_home(paths)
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
        from . import session_start as ss
        unc = ss.uncertainty_labels(conn, [(r["kind"], r["id"], r["text"]) for r in rows])
    finally:
        conn.close()
    if getattr(args, "origin", None):
        rows = [r for r in rows if r["origin"] == args.origin]
    for row in rows:
        text = " ".join(str(row["text"]).split())
        label = "手動" if row["origin"] == "manual" else "自動"
        print(f'{row["kind"]} {row["id"]} v{row["version"]} {label} scope={row["scope"]} digest={row["digest_id"] or "-"} '
              f'by={"/".join(row[k] or "-" for k in ("provider", "model", "effort")) if row["provider"] or row["model"] or row["effort"] else "-"}')
        print(f"  {text}")
        for u in unc.get(row["id"], []):
            print(f"  未確認: {u}")
    print(f"knowledge: published={len(rows)}")
    return EXIT_OK


def _origin_field(value: str | None, name: str, redactor) -> str | None:
    """由来の記録欄：空白を整え 64 文字まで 秘匿化が反応したら拒否する。"""
    text = " ".join((value or "").split())
    if not text:
        return None
    if len(text) > 64:
        raise ValueError(f"--{name} は 64 文字までにする")
    if redactor.redact_text(text)[1]:
        raise ValueError(f"--{name} に秘密情報らしい文字列が含まれる")
    return text


def cmd_knowledge_add(args: argparse.Namespace) -> int:
    from . import session_start as ss
    from .store.knowledge import add_manual
    paths = resolve_paths()
    _require_home(paths)
    cfg = load_config(paths.config)
    project_id = ss.resolve_project(cfg, args.project, os.getcwd())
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


def cmd_knowledge_context(args: argparse.Namespace) -> int:
    from .project_knowledge import run_context
    return run_context(args.database, args.project)


def cmd_knowledge_session(args: argparse.Namespace) -> int:
    from .project_knowledge import run_session
    return run_session(args.database, args.project, args.consumer)


def cmd_knowledge_history(args: argparse.Namespace) -> int:
    import difflib
    paths = resolve_paths()
    _require_home(paths)
    conn = _open_db(paths, query_only=True)
    try:
        skill = conn.execute("SELECT skill_id,name,scope FROM skills WHERE skill_id=?", (args.knowledge_id,)).fetchone()
        if skill:
            versions = conn.execute("SELECT version,content AS body,status,created_at FROM skill_versions WHERE skill_id=? ORDER BY version",
                                    (args.knowledge_id,)).fetchall()
        else:
            versions = conn.execute("SELECT version,statement AS body,status,created_at FROM memory_entries WHERE memory_id=? ORDER BY version",
                                    (args.knowledge_id,)).fetchall()
        if not versions:
            raise UnknownKnowledge(args.knowledge_id)
        actions = conn.execute("SELECT action,from_version,to_version,actor,note,decided_at FROM approvals WHERE knowledge_id=? ORDER BY approval_id",
                               (args.knowledge_id,)).fetchall()
    finally:
        conn.close()
    print(f"knowledge history: id={args.knowledge_id} versions={len(versions)}")
    for row in versions:
        print(f"version {row['version']} status={row['status']} created_at={row['created_at']}")
    for previous, current in zip(versions, versions[1:]):
        diff = difflib.unified_diff(str(previous["body"]).splitlines(), str(current["body"]).splitlines(),
                                   fromfile=f"v{previous['version']}", tofile=f"v{current['version']}", lineterm="")
        print("\\n".join(diff))
    for action in actions:
        print(f"action={action['action']} from={action['from_version']} to={action['to_version']} actor={action['actor']} at={action['decided_at']} note={action['note'] or ''}")
    return EXIT_OK


def cmd_knowledge_revoke(args: argparse.Namespace) -> int:
    from .store.knowledge import revoke
    reason = " ".join(args.reason.split())
    if not reason:
        raise ConfigError("--reason は空にできない")
    paths = resolve_paths()
    _require_home(paths)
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
        refreshed = _publish_planned_projections(paths)
    print(f"knowledge revoke: id={args.knowledge_id} projections_failed={refreshed}")
    return EXIT_ERROR if refreshed else EXIT_OK


def cmd_knowledge_rollback(args: argparse.Namespace) -> int:
    from .store.knowledge import rollback
    reason = " ".join(args.reason.split())
    if not reason:
        raise ConfigError("--reason は空にできない")
    paths = resolve_paths()
    _require_home(paths)
    with WriterLock(paths.lock):
        conn = _open_db(paths)
        try:
            rollback(conn, args.knowledge_id, args.to_version, actor="owner", reason=reason)
        except KeyError:
            raise UnknownKnowledge(f"{args.knowledge_id} v{args.to_version}") from None
        finally:
            conn.close()
        refreshed = _publish_planned_projections(paths)
    print(f"knowledge rollback: id={args.knowledge_id} to={args.to_version} projections_failed={refreshed}")
    return EXIT_ERROR if refreshed else EXIT_OK


def cmd_skill_setup(args: argparse.Namespace) -> int:
    from .skill_delivery import setup
    paths = resolve_paths()
    _require_home(paths)
    cfg = load_config(paths.config)
    project = next((item for item in cfg.projects if item.id == args.project), None)
    if project is None:
        raise ConfigError(f"許可 project ではない: {args.project}")
    selected_root = Path(os.path.abspath(args.project_root))
    allowed = {Path(os.path.abspath(value)) for value in project.paths}
    if selected_root not in allowed:
        raise ConfigError("--project-root は設定済み project path と一致させる")
    if paths.projection.is_symlink():
        raise ConfigError("managed projection root must not be a symlink")
    current = paths.home.resolve() / paths.projection.name / args.project / "current"
    try:
        answer = input(f"{args.project} の Codex/Claude 標準 skill 位置へ管理リンクを設置しますか? [y/N] ")
    except (EOFError, OSError):
        answer = ""
    if answer.strip().casefold() not in {"y", "yes"}:
        print("skills setup: cancelled; no changes")
        return EXIT_ERROR
    try:
        links = setup(selected_root, current)
    except (OSError, ValueError) as exc:
        raise ConfigError(f"skills setup failed: {type(exc).__name__}") from None
    print(f"skills setup: project={args.project} links={len(links)}")
    return EXIT_OK


def cmd_start(args: argparse.Namespace) -> int:
    """公開中の project 知識を渡して Codex を起動する。DB を閉じ ロックを持たない状態で exec する。"""
    from . import session_start as ss
    paths = resolve_paths()
    _require_home(paths)
    cfg = load_config(paths.config)
    project_id = ss.resolve_project(cfg, args.project, os.getcwd())
    conn = _open_db(paths, query_only=True)
    try:
        items = ss.published_items(conn, project_id)
        origins = ss.origin_labels(conn, items)
        unc = ss.uncertainty_labels(conn, items)
    finally:
        conn.close()
    instructions = ss.build_instructions(project_id, items, origins, unc) if items else None
    if args.print_only:
        print(instructions if instructions else f"（project {project_id} の公開中の知識は 0 件 渡す内容なし）")
        return EXIT_OK
    argv = ss.codex_argv(instructions, getattr(args, "passthrough", []))
    sys.stdout.flush()
    try:
        os.execvp(argv[0], argv)
    except OSError as exc:
        raise ConfigError(f"codex を起動できない: {exc.strerror}") from None
    return EXIT_OK  # 到達しない


def cmd_hook_context(args: argparse.Namespace) -> int:
    """SessionStart フック：何があっても何も出さず 0 で終える（失敗の詳細も出さない）。"""
    from . import claude_hook
    return claude_hook.run_context()


def _hook_asset() -> Path:
    return Path(__file__).resolve().parent / "chat" / "cos-memory.ts"


def _hook_install_command(agent: str = "claude_code") -> list[str]:
    return [sys.executable, "-m", "cos_memory.chat.entry", "--hook", "--agent", agent,
            "--entry-role", "worker"]


def _codex_mcp_spec() -> tuple[str, list[str], dict[str, str]]:
    paths = resolve_paths()
    env = {"COS_MEMORY_HOME": str(paths.home)}
    if os.environ.get("COS_HOME"):
        env["COS_HOME"] = os.environ["COS_HOME"]
    return sys.executable, ["-m", "cos_memory.chat.scope_mcp", "--scope", "full"], env


def _codex_trust_guidance() -> str:
    return ("Codex内で /hooks を開き、COS Memory hookを確認して承認してください。"
            "信頼されないhookは実行されません。")


def cmd_hook_install(args: argparse.Namespace) -> int:
    if args.agent == "claude" and not args.session:
        # Preserve the established project knowledge-hook command and its PYTHONPATH/COS_HOME.
        from . import claude_hook
        path = claude_hook.install(args.project_dir)
        print(f"hook install: {path}")
        return EXIT_OK
    from . import hook_install
    try:
        entry_agent = "codex" if args.agent == "codex" else "claude_code"
        command = _hook_install_command(entry_agent)
        if args.agent == "codex":
            mcp_command, mcp_args, mcp_env = _codex_mcp_spec()
            hook_install.validate_codex_hooks(args.project_dir, home=Path.home(), hook_command=command)
            hook_install.validate_codex_mcp(args.project_dir, home=Path.home(), command=mcp_command,
                                            args=mcp_args, env=mcp_env)
            hook_install.install_codex_mcp(args.project_dir, home=Path.home(), command=mcp_command,
                                           args=mcp_args, env=mcp_env, managed=True)
        path = hook_install.install(args.agent, home=Path.home(), project_dir=args.project_dir,
                                    pi_asset=_hook_asset(), hook_command=command)
    except hook_install.InstallError as exc:
        raise ConfigError(str(exc)) from None
    print(f"hook install: agent={args.agent} path={path}")
    if args.agent == "codex":
        print(_codex_trust_guidance())
    return EXIT_OK


def cmd_hook_status(args: argparse.Namespace) -> int:
    from . import hook_install
    try:
        installed = hook_install.status(args.agent, project_dir=args.project_dir, pi_asset=_hook_asset())
        if not installed and args.agent in ("claude", "codex"):
            entry_agent = "codex" if args.agent == "codex" else "claude_code"
            installed = hook_install.status(args.agent, project_dir=args.project_dir, pi_asset=_hook_asset(),
                                            hook_command=_hook_install_command(entry_agent))
        mcp_available = False
        if args.agent == "codex":
            mcp_command, mcp_args, mcp_env = _codex_mcp_spec()
            mcp_available = hook_install.status_codex_mcp(args.project_dir, home=Path.home(),
                                                           command=mcp_command, args=mcp_args, env=mcp_env)
    except hook_install.InstallError as exc:
        raise ConfigError(str(exc)) from None
    if args.agent == "codex":
        print(f"hook status: agent=codex installed={'yes' if installed else 'no'} mcp={'yes' if mcp_available else 'no'}")
        print(_codex_trust_guidance())
    else:
        print(f"hook status: agent={args.agent} installed={'yes' if installed else 'no'}")
    return EXIT_OK


def cmd_hook_uninstall(args: argparse.Namespace) -> int:
    if args.agent == "claude" and not args.session:
        from . import claude_hook
        path, removed = claude_hook.uninstall(args.project_dir)
        print(f"hook uninstall: {path}" if removed else f"hook uninstall: 自分のフックは見つからない（変更なし）: {path}")
        return EXIT_OK
    from . import hook_install
    try:
        removed_mcp = False
        if args.agent == "codex":
            mcp_command, mcp_args, mcp_env = _codex_mcp_spec()
            hook_command = _hook_install_command("codex")
            hook_install.status("codex", home=Path.home(), project_dir=args.project_dir,
                                hook_command=hook_command)
            hook_install.status_codex_mcp(args.project_dir, home=Path.home(),
                                          command=mcp_command, args=mcp_args, env=mcp_env)
            removed_mcp = hook_install.uninstall_codex_mcp(args.project_dir, home=Path.home(),
                                                           command=mcp_command, args=mcp_args, env=mcp_env)
        removed_hook = hook_install.uninstall(args.agent, home=Path.home(), project_dir=args.project_dir,
                                              pi_asset=_hook_asset())
        removed = removed_mcp or removed_hook
    except hook_install.InstallError as exc:
        raise ConfigError(str(exc)) from None
    print(f"hook uninstall: agent={args.agent} removed={'yes' if removed else 'no'}")
    return EXIT_OK


def _write_backup(conn, dest: Path) -> None:
    """SQLite backup API で dest（新規 0600）へ控えを作る。既存は上書きしない。"""
    import sqlite3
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


def cmd_backup(args: argparse.Namespace) -> int:
    import time
    paths = resolve_paths()
    _require_home(paths)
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
    _require_home(paths)
    cfg = load_config(paths.config)
    target = schedule.install(cfg, paths, args.hour, args.minute, args.limit)
    print(f"schedule install: path={target} time={args.hour:02d}:{args.minute:02d} limit={args.limit}")
    return EXIT_OK


def cmd_schedule_uninstall(args: argparse.Namespace) -> int:
    from . import schedule
    target, removed, existed = schedule.uninstall()
    print(f"schedule uninstall: 削除した: {target}" if removed else f"schedule uninstall: 登録されていない（変更なし）: {target}")
    return EXIT_OK


def cmd_schedule_status(args: argparse.Namespace) -> int:
    from . import schedule
    paths = resolve_paths()
    cfg = load_config(paths.config)
    for line in schedule.status_lines(cfg, paths):
        print(line)
    return EXIT_OK


def cmd_schedule_run(args: argparse.Namespace) -> int:
    """launchd から呼ぶ入口：DB の控え → 自動の控えの世代管理 → learn。終了コードは learn のもの。"""
    from . import schedule
    paths = resolve_paths()
    _require_home(paths)
    cfg = load_config(paths.config)
    schedule.rotate_log(schedule.log_path(paths))
    conn = _open_db_as_is(paths)
    try:
        if not paths.backups.exists():
            paths.backups.mkdir(mode=0o700)
        dest = paths.backups / schedule.auto_backup_name()
        _write_backup(conn, dest)
    except Exception as exc:  # noqa: BLE001 控えに失敗したら learn を実行しない
        print(f"schedule run: 控えに失敗したため learn を実行しない: {type(exc).__name__}", file=sys.stderr)
        return EXIT_ERROR
    finally:
        conn.close()
    removed = schedule.prune_backups(paths.backups)
    print(f"schedule run: backup={dest.name} pruned={len(removed)}")
    chat_sync_code = cmd_chat_sync(argparse.Namespace())
    learn_code = cmd_learn(argparse.Namespace(limit=args.limit, provider=None, model=None, effort=None))
    # Keep the legacy conversation-tree sync for databases not migrated to v2.
    if not _has_v2_migration_marker(paths.db):
        legacy_sync_code = cmd_ct_sync(argparse.Namespace(limit=cfg.conversation.schedule_sync_limit))
        if learn_code == EXIT_OK:
            learn_code = legacy_sync_code
    return learn_code if learn_code != EXIT_OK else chat_sync_code


# Provider は未承認・未実装。テストでのみ差し替え、製品実行時は常に未設定。
REJECT_JUDGE_FACTORY = None


def cmd_judge_reject(args: argparse.Namespace) -> int:
    """人が明示実行した場合だけ注入境界を呼ぶ。通常処理はこの関数を呼ばない。"""
    from .review.reject import judge_knowledge

    paths = resolve_paths()
    _require_home(paths)
    with WriterLock(paths.lock):
        conn = _open_db(paths)
        try:
            judge = REJECT_JUDGE_FACTORY() if REJECT_JUDGE_FACTORY is not None else None
            result = judge_knowledge(conn, args.target_id, judge, started=True, actor="human-ai")
        finally:
            conn.close()
    if result == "unavailable":
        print("不採用判定は未対応: 実判定器が設定されていません（データは変更していません）", file=sys.stderr)
        return EXIT_ERROR
    if result not in ("excluded", "kept"):
        print(f"不採用判定に失敗: {result}（データは変更していません）", file=sys.stderr)
        return EXIT_ERROR
    print(f"judge-reject: target={args.target_id} result={result}")
    return EXIT_OK


def cmd_replay(args: argparse.Namespace) -> int:
    paths = resolve_paths()
    _require_home(paths)
    cfg = load_config(paths.config)
    redactor = _redactor(paths)
    with WriterLock(paths.lock):
        conn = _open_db(paths)
        try:
            report = replay_source(conn, cfg, redactor, args.source, args.from_generation)
        finally:
            conn.close()
    fields = _fields(report, REPLAY_FIELDS)
    _print_kv("replay", fields)
    write_run_log(paths, cfg.timezone, "replay", fields, EXIT_OK)
    return EXIT_OK


# --- hint・status -------------------------------------------------------------------------------------------

def normalize_hint_name(name: str) -> str:
    """購読名のドット表記で記録する（受信の event が pane_agent_detected 形式なら pane.agent_detected）。"""
    if "." not in name:
        for prefix in HERDR_PREFIXES:
            if name.startswith(prefix + "_"):
                return prefix + "." + name[len(prefix) + 1:]
    return name


HINT_DETAIL_KEYS = frozenset({
    "pane_id", "status", "agent_status", "agent", "workspace_id", "tab_id", "worktree_id", "event", "reason",
})
HINT_VALUE_MAX_CHARS = 200


def sanitize_hint_detail(detail: dict, redactor: Redactor) -> dict:
    """hint の detail：許可キーだけ 値は文字列・数値・真偽値のみ 秘匿化と長さ上限を通す（m-6）。"""
    out: dict = {}
    for key, value in detail.items():
        if key not in HINT_DETAIL_KEYS:
            continue
        if isinstance(value, str):
            text, _ = redactor.redact_text(clean_str(value))
            out[key] = truncate_chars(text, HINT_VALUE_MAX_CHARS)[0]
        elif isinstance(value, bool) or (isinstance(value, (int, float)) and math.isfinite(value)):
            out[key] = value
    return out


def cmd_hint(args: argparse.Namespace) -> int:
    paths = resolve_paths()
    if not paths.db.exists():
        raise ConfigError("DB が無い（先に init を実行する）")
    detail: dict | None = None
    if args.detail is not None:
        try:
            detail = json.loads(args.detail)
        except ValueError:
            raise ConfigError("--detail は JSON でなければならない") from None
        if not isinstance(detail, dict):
            raise ConfigError("--detail は JSON のオブジェクトでなければならない")
    if args.pane:
        detail = {**(detail or {}), "pane_id": args.pane}
    if detail is not None:
        detail = sanitize_hint_detail(detail, _redactor(paths))
    name = normalize_hint_name(args.name)
    origin = "herdr" if name.split(".", 1)[0] in HERDR_PREFIXES else "manual"
    hint_id = append_hint(paths.db, origin, name, detail)  # ロックを取らない 追記だけ
    print(f"hint: id={hint_id} origin={origin} name={name}")
    return EXIT_OK


def cmd_status(args: argparse.Namespace) -> int:
    paths = resolve_paths()
    _require_home(paths)
    cfg = load_config(paths.config, require_projects=False)
    conn = _open_db(paths, query_only=True)
    try:
        data = collect_status(conn, cfg, args.project)
    finally:
        conn.close()
    print(render_status(data))
    return EXIT_OK


# --- 引数解析 --------------------------------------------------------------------------------------------------

def build_parser(*, prog: str = "cos_memory", command_names: dict[str, str] | None = None) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=prog, description="Codex / Claude Code のログ取込と会話由来の知識管理")
    parser.add_argument("--version", action="version", version=f"Chief of Staff {__version__}")
    sub = parser.add_subparsers(dest="command", required=True, metavar="<command>")

    p = sub.add_parser("init", help="DB・設定の雛形・秘匿化の鍵（redact.key）を作成する")
    p.set_defaults(func=cmd_init)

    project_parser = sub.add_parser("project", help="project 登録とログアクセス範囲を管理する")
    project_actions = project_parser.add_subparsers(dest="project_command", required=True)
    project_add = project_actions.add_parser("add")
    project_add.add_argument("id")
    project_add.add_argument("paths", nargs="+")
    project_add.set_defaults(func=cmd_project)
    project_list = project_actions.add_parser("list")
    project_list.set_defaults(func=cmd_project)
    project_remove = project_actions.add_parser("remove")
    project_remove.add_argument("id")
    project_remove.set_defaults(func=cmd_project)
    project_merge_parser = project_actions.add_parser("merge", help="cwd が無いログの project（log-…）を登録 project へまとめる")
    project_merge_parser.add_argument("source")
    project_merge_parser.add_argument("target")
    project_merge_parser.set_defaults(func=cmd_project)
    project_access_parser = project_actions.add_parser("access")
    project_access_parser.add_argument("mode", choices=("full", "registered"))
    project_access_parser.set_defaults(func=cmd_project)

    p = sub.add_parser("discover", help="ログを発見し セッションと project を解決する（許可外は隔離）")
    p.set_defaults(func=cmd_discover)

    p = sub.add_parser("ingest", help="増分取込")
    p.add_argument("--source", metavar="ID", help="取り込むソース ID（既定は全件）")
    p.add_argument("--max-bytes", type=_positive_int, metavar="N", help="1 回で読む上限バイト数（既定は設定の max_read_bytes）")
    p.set_defaults(func=cmd_ingest)

    p = sub.add_parser("run", help="discover → ingest を順に実行する（LLM は呼ばない）")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("triage", help="保存済み safe events から digest と judge job を作る（LLM は呼ばない）")
    p.set_defaults(func=cmd_triage)

    p = sub.add_parser("learn", help="会話木の区間 → 実行役 → 検証 → 知識公開（旧digest/jobは互換fallback）")
    p.add_argument("--limit", type=_positive_int, default=5, metavar="N", help="1 回で処理する job の上限（既定 5）")
    p.add_argument("--provider", choices=PROVIDER_CHOICES, help="この 1 回だけ使う実行役（省略時は review.provider）")
    p.add_argument("--model", metavar="MODEL", help="この 1 回だけ使うモデル（省略時は設定または実行役の既定）")
    p.add_argument("--effort", metavar="EFFORT", help="この 1 回だけ使う effort（省略時は設定または実行役の既定）")
    p.add_argument("--legacy-digest", action="store_true", help="旧digest/job経路を明示的に使う（互換確認用）")
    p.add_argument('--requeue', choices=('no_learn', 'failed'), help='再試行要求を保存（通常 learn で実行）')
    p.add_argument('--evidence-db', type=Path, help='候補証拠の読取専用 SQLite 控え（--requeue と --since が必要）')
    p.add_argument('--since', metavar='ISO8601', help='実行時刻の下限（タイムゾーン必須）')
    p.add_argument('--preview', action='store_true', help='監査のある再試行候補を副作用なく確認')
    p.set_defaults(func=cmd_learn)

    skill_parser = sub.add_parser("skills", help="公開スキルの標準読込先への明示セットアップ")
    skill_actions = skill_parser.add_subparsers(dest="skills_command", required=True, metavar="<action>")
    setup_parser = skill_actions.add_parser("setup", help="管理 projection へのリンクを Codex/Claude 標準位置へ確認後に設置する")
    setup_parser.add_argument("--project", required=True, help="project ID")
    setup_parser.add_argument("--project-root", required=True, type=Path, help="設定済み project path の1つ")
    setup_parser.set_defaults(func=cmd_skill_setup)

    p = sub.add_parser("knowledge", help="公開中の知識を扱う")
    ksub = p.add_subparsers(dest="knowledge_command", required=True, metavar="<action>")
    kp = ksub.add_parser("search", help="公開中の知識を語で検索する")
    kp.add_argument("query")
    kp.add_argument("--project", metavar="ID")
    kp.add_argument("--limit", type=_positive_int, default=10)
    kp.set_defaults(func=cmd_knowledge_search)

    kp = ksub.add_parser("list", help="公開中の知識と由来の digest を表示する")
    kp.add_argument("--origin", choices=("manual", "auto"), help="由来で絞る（manual=手動 auto=自動）")
    kp.set_defaults(func=cmd_knowledge_list)

    kp = ksub.add_parser("add", help="知識を手動で追加して公開する（300文字まで 秘匿化の対象は拒否）")
    kp.add_argument("text", metavar="文", help="知識の文")
    kp.add_argument("--project", metavar="ID", help="project ID（省略時は cwd から決める）")
    kp.add_argument("--by", default="owner", metavar="作成者", help="作成者（既定 owner）")
    kp.add_argument("--note", metavar="根拠", help="根拠・メモ")
    kp.add_argument("--provider", metavar="実行役", help="由来の実行役名を記録する（任意の名前 64 文字まで）")
    kp.add_argument("--model", metavar="MODEL", help="モデル名を記録する")
    kp.add_argument("--effort", metavar="EFFORT", help="effort を記録する")
    kp.set_defaults(func=cmd_knowledge_add)

    kp = ksub.add_parser("history", help="知識の版・操作履歴と連続版の差分を表示する")
    kp.add_argument("knowledge_id", metavar="ID")
    kp.set_defaults(func=cmd_knowledge_history)

    kp = ksub.add_parser("revoke", help="公開中の知識を理由付きで取り消す（次の start に含まれず 次の learn で再提案しない）")
    kp.add_argument("knowledge_id", metavar="ID", help="知識 ID（knowledge list で確認）")
    kp.add_argument("--reason", required=True, metavar="理由", help="取り消す理由")
    kp.set_defaults(func=cmd_knowledge_revoke)

    kp = ksub.add_parser("rollback", help="指定版の内容を新しい復元版として公開する")
    kp.add_argument("knowledge_id", metavar="ID")
    kp.add_argument("--to", required=True, type=_positive_int, dest="to_version", metavar="VERSION")
    kp.add_argument("--reason", required=True, metavar="理由")
    kp.set_defaults(func=cmd_knowledge_rollback)

    kp = ksub.add_parser(
        "context", help="指定した DB から project の公開中の知識を表示する（読み取りのみ）",
        description="Print current project-scoped published knowledge from an explicitly selected DB.",
        epilog="Evidence is provenance reference data only; referenced evidence existence and content are not independently verified.")
    kp.add_argument("--database", required=True, type=Path, help="explicit existing knowledge SQLite database (opened read-only)")
    kp.add_argument("--project", required=True, help="project identifier; global is forbidden")
    kp.set_defaults(func=cmd_knowledge_context)

    kp = ksub.add_parser(
        "session", help="新しい Codex / Claude Code セッションへ貼る project 知識を表示する（読み取りのみ）",
        description=(
            "Print a read-only, project-scoped knowledge briefing suitable for "
            "pasting into a new Codex or Claude Code development session."
        ),
        epilog=(
            "Examples:\n"
            "  cos knowledge session "
            "--database /explicit/path/knowledge.sqlite --project my-project --consumer codex\n"
            "  cos knowledge session "
            "--database /explicit/path/knowledge.sqlite --project my-project --consumer claude_code\n"
            "Copy the output into that session's initial prompt. To compose a prompt in a shell, "
            "capture this command's output explicitly; the command itself never invokes an agent. "
            "The database is opened read-only and is never selected implicitly. Existing AGENTS.md, "
            "CLAUDE.md, settings, and global knowledge are not read or changed."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter)
    kp.add_argument("--database", required=True, type=Path, help="explicit existing knowledge SQLite database (opened read-only)")
    kp.add_argument("--project", required=True,
                    help="project identifier; only this project's published, eligible knowledge is included")
    kp.add_argument("--consumer", required=True, choices=("codex", "claude_code"),
                    help="intended consumer; used to label the briefing, not to launch it")
    kp.set_defaults(func=cmd_knowledge_session)

    chat_parser=sub.add_parser("chat",help="セッション別記憶を扱う")
    chat_actions=chat_parser.add_subparsers(dest="chat_command",required=True)
    chat_sync=chat_actions.add_parser("sync",help="発見したセッションログを冪等に取り込む")
    chat_sync.set_defaults(func=cmd_chat_sync)
    chat_view=chat_actions.add_parser("view",help="session log の予算内 view を表示する（要約モデルは呼ばない）")
    chat_view.add_argument("log",help="session:<agent>:<native-session-id>")
    chat_view.add_argument("--budget",type=_positive_int,default=65536,help="view の UTF-8 byte 予算（既定: 65536）")
    chat_view.set_defaults(func=cmd_chat_view)
    chat_mcp=chat_actions.add_parser("mcp",help="session log の記憶を stdio MCP server として提供する")
    chat_mcp.add_argument("--log",required=True,help="自分の session log ID")
    chat_mcp.set_defaults(func=cmd_chat_mcp)

    p = sub.add_parser("ct", help="管理役の会話を木（連番・葉・親）で扱う（COS Memory）")
    csub = p.add_subparsers(dest="ct_command", required=True, metavar="<action>")
    cp = csub.add_parser("search", help="会話木を語で検索する")
    cp.add_argument("query")
    cp.add_argument("--project", metavar="ID")
    cp.add_argument("--limit", type=_positive_int, default=10)
    cp.add_argument("--conversation", default="main")
    cp.set_defaults(func=cmd_ct_search)
    cp = csub.add_parser("ask", help="問いを振り分けて会話木・知識を検索する")
    cp.add_argument("query")
    cp.add_argument("--project", metavar="ID")
    cp.add_argument("--knowledge", metavar="ID")
    cp.add_argument("--limit", type=_positive_int, default=10)
    cp.add_argument("--conversation", default="main")
    cp.set_defaults(func=cmd_ct_ask)
    cp = csub.add_parser("pi", help="Pi session を明示登録する")
    psub = cp.add_subparsers(dest="pi_command", required=True)
    rp = psub.add_parser("register", help="session path と会話の対応を登録する")
    rp.add_argument("--session", type=Path, required=True)
    rp.add_argument("--conversation", required=True)
    rp.add_argument("--leaf")
    rp.set_defaults(func=cmd_ct_pi_register)
    cp = csub.add_parser("sync", help="取込・木・view・index を順に更新する")
    cp.add_argument('--limit', type=_positive_int, default=5)
    cp.add_argument('--conversation')
    cp.set_defaults(func=cmd_ct_sync)
    cp = csub.add_parser("ingest", help="管理役の入力 DB を読み取り専用で取り込む（本文は表示しない モデルは呼ばない）")
    cp.add_argument("--full", action="store_true", help="位置の最適化を使わず全件を読み直す（重複はしない）")
    cp.add_argument("--pi-session", type=Path, help="明示指定した単一 Pi JSONL session のみ取り込む（自動探索しない）")
    cp.add_argument("--pi-leaf", help="分岐sessionでは選択するleaf entry ID（Pi JSONLにactive leafは永続化されない）")
    cp.add_argument("--conversation")
    cp.set_defaults(func=cmd_ct_ingest)
    cp = csub.add_parser("build", help="未生成の葉と親を上限内で生成する")
    cp.add_argument('--dry-run', action='store_true', help='見積もりのみ（書込み・実行役呼出なし）')
    cp.add_argument('--retry-failed', action='store_true', help='failed の作業を再試行可能に戻す')
    cp.add_argument('--limit', type=_positive_int, default=5)
    cp.add_argument('--conversation', default='main')
    cp.add_argument('--provider', choices=PROVIDER_CHOICES)
    cp.add_argument('--model')
    cp.add_argument('--effort')
    cp.set_defaults(func=cmd_ct_build)
    cp = csub.add_parser("expand", help="枝を子へ 葉を元の発言まで展開する")
    cp.add_argument("--id", type=int, required=True, help="先頭の連番（0 以上で --size の倍数）")
    cp.add_argument("--size", type=int, required=True, help="覆う件数（1 以上の 2 の冪）")
    cp.add_argument('--project', metavar='ID')
    cp.add_argument('--conversation', default='main')
    cp.set_defaults(func=cmd_ct_expand)
    cp = csub.add_parser('origin', help='知識から会話木・原ログの出所をたどる')
    cp.add_argument('knowledge_id')
    cp.add_argument('--version')
    cp.set_defaults(func=cmd_ct_origin)
    cp = csub.add_parser('view', help='保存済み会話 view を表示または更新')
    cp.add_argument('--refresh', action='store_true')
    cp.add_argument('--conversation', default='main')
    cp.set_defaults(func=cmd_ct_view)
    cp = csub.add_parser('index', help='会話 index を表示または書き込む')
    cp.add_argument('--write', action='store_true')
    cp.add_argument('--conversation', default='main')
    cp.set_defaults(func=cmd_ct_index)

    p = sub.add_parser("start", help="公開中の project 知識を渡してエージェントを起動する（-- の後ろは codex へそのまま渡す）")
    public_start = (command_names or {}).get("start")
    if public_start:
        p.prog = prog
    ssub = p.add_subparsers(dest="start_agent", required=True, metavar="<agent>")
    sp = ssub.add_parser("codex", help="Codex を起動する")
    if public_start:
        sp.prog = prog
    sp.add_argument("--project", metavar="ID", help="project ID（省略時は cwd から決める）")
    sp.add_argument("--print", dest="print_only", action="store_true", help="渡す内容を表示して起動しない")
    sp.set_defaults(func=cmd_start)

    p = sub.add_parser("hook", help="通常セッション用hookを明示的に設定・確認・解除する")
    hsub = p.add_subparsers(dest="hook_action", required=True, metavar="<action>")
    hp = hsub.add_parser("context", help="旧Claude SessionStart hookから呼ばれる互換入口")
    hp.add_argument("agent", choices=("claude",))
    hp.set_defaults(func=cmd_hook_context)
    for name, fn, text in (("install", cmd_hook_install, "通常セッションhookを設定（Codexはglobal既定、--project-dirでproject。Claude既存hookには--session）"),
                           ("status", cmd_hook_status, "通常セッション設定の登録状態を表示する（読み取りのみ）"),
                           ("uninstall", cmd_hook_uninstall, "Claude既存project hookを解除（通常セッションには--session）")):
        hp = hsub.add_parser(name, help=text)
        hp.add_argument("agent", choices=("claude", "codex", "pi"))
        hp.add_argument("--project-dir", metavar="PATH", help="project設定を対象にする（省略時はglobal設定）")
        if name in ("install", "uninstall"):
            hp.add_argument("--session", action="store_true",
                            help="通常セッション用の新入口（Claudeは既存hook互換のため明示必須）")
        hp.set_defaults(func=fn)

    p = sub.add_parser("backup", help="DB のコピーを作る（SQLite backup API 権限 0600 既存ファイルは上書きしない）")
    p.add_argument("--output", metavar="PATH", help="出力先（既定は backups/ 配下）")
    p.set_defaults(func=cmd_backup)

    p = sub.add_parser("schedule", help="毎朝の自動 learn を登録・解除・確認する（macOS の launchd）")
    schsub = p.add_subparsers(dest="schedule_action", required=True, metavar="<action>")
    sp = schsub.add_parser("install", help="LaunchAgent を登録する（既定 7:00 10件 再実行で1つだけ）")
    sp.add_argument("--hour", type=_schedule_int(0, 23), default=7, metavar="H", help="時（0〜23 既定 7）")
    sp.add_argument("--minute", type=_schedule_int(0, 59), default=0, metavar="M", help="分（0〜59 既定 0）")
    sp.add_argument("--limit", type=_schedule_int(1, 50), default=10, metavar="N", help="1 回の job 上限（1〜50 既定 10）")
    sp.set_defaults(func=cmd_schedule_install)
    sp = schsub.add_parser("uninstall", help="自分の LaunchAgent だけを外す")
    sp.set_defaults(func=cmd_schedule_uninstall)
    sp = schsub.add_parser("status", help="登録の有無・時刻・前回の learn の結果を表示する（読み取りのみ）")
    sp.set_defaults(func=cmd_schedule_status)
    sp = schsub.add_parser("run", help="launchd から呼ぶ：DB の控え → learn")
    sp.add_argument("--limit", type=_schedule_int(1, 50), default=10, metavar="N", help="1 回の job 上限（1〜50 既定 10）")
    sp.set_defaults(func=cmd_schedule_run)

    p = sub.add_parser("hint", help="herdr などの合図を hints へ追記する（ロックを取らない）")
    p.add_argument("name", help="購読名（ドット表記 例 pane.agent_status_changed）")
    p.add_argument("--pane", metavar="ID", help="ペイン ID")
    p.add_argument("--detail", metavar="JSON", help="詳細（JSON のオブジェクト）")
    p.set_defaults(func=cmd_hint)

    p = sub.add_parser("status", help="取込の状況を表示する（本文は表示しない）")
    p.add_argument("--project", metavar="ID", help="project で絞り込む")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("judge-reject", help="知識の不採用を明示的に判定する（現在は判定器未実装）")
    if command_names and "judge-reject" in command_names:
        p.prog = f"{prog} {command_names['judge-reject']}"
    p.add_argument("target_id", metavar="ID", help="対象知識 ID")
    p.set_defaults(func=cmd_judge_reject)

    p = sub.add_parser("replay", help="生ログから取込を見直す（既存の events は残る）")
    p.add_argument("--source", required=True, metavar="ID", help="ソース ID")
    p.add_argument("--from-generation", type=_positive_int, metavar="N", help="この世代以降だけ")
    p.set_defaults(func=cmd_replay)
    return parser


def main(argv: list[str] | None = None, *, prog: str = "cos_memory",
         command_names: dict[str, str] | None = None) -> int:
    parser = build_parser(prog=prog, command_names=command_names)
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "hint":
        print("cos hint: 廃止。代わりの手順はありません。旧処理は実行しない", file=sys.stderr)
        return 2
    passthrough: list[str] = []
    if "--" in argv:
        index = argv.index("--")
        if not argv or argv[0] != "start":
            parser.error("-- 以降の引数は start でのみ指定できます")
        argv, passthrough = argv[:index], argv[index + 1:]
    args = parser.parse_args(argv)
    args.passthrough = passthrough
    func: Callable[[argparse.Namespace], int] = args.func
    is_schedule_run = getattr(args, "schedule_action", None) == "run"
    paths = resolve_paths() if is_schedule_run else None
    try:
        code = func(args)
    except ConfigError as exc:
        print(f"設定の誤り: {exc}", file=sys.stderr)
        code = EXIT_CONFIG
    except (SourceNotFound, UnknownProject, UnknownKnowledge) as exc:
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
    except Exception as exc:  # noqa: BLE001 想定外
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
