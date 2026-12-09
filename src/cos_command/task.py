"""`cos task new | list | show | start | resume | update | done`: task records (tasks/<task>/task.json),
their Git worktrees and the task sessions.

A project task lives in ~/COS/projects/<slug>/tasks/<task>/, a global one in ~/COS/tasks/<task>/ (no worktrees).
task.json is written only by cos, always through a temporary file and a rename, under the task's metadata lock
(COS_HOME/state/locks/task-<slug>--<task>.meta.lock). Worktrees are made with `git worktree add` from
<workspace>/repos/<repo> only, at tasks/<task>/worktrees/<repo> on branch task/<task>; the source checkout is never
switched. Every task session holds task-<slug>--<task>.s<N>.lock while it runs, so `show` can tell a session that
ended without a record (its terminal was closed) from a running one; the lead also holds task-<slug>--<task>.lock,
so a task has one lead at a time. Paths in task.json are relative to the project (or global) workspace, so the
workspace can move.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import contextlib
import shlex
import stat
import subprocess
import sys
from typing import Callable, Mapping
import uuid

from cos_orchestrator import config as agent_config
from cos_orchestrator import projects

from . import agents, output, rules, state
from .output import CommandError

PROG = "cos task"
SCHEMA = "cos.task/1"
TASK_FILE = "task.json"
STATUSES = ("planned", "active", "waiting", "done", "abandoned", "cleaned")
STARTABLE = frozenset({"planned", "active", "waiting"})
UPDATE_STATUSES = ("active", "waiting", "abandoned")
# (from, to) pairs `cos task update` may write; any state but abandoned may also go to abandoned.
UPDATE_MOVES = frozenset({("planned", "active"), ("waiting", "active"), ("active", "waiting")})
ROLE = re.compile(r"[a-z][a-z0-9-]{0,31}\Z")
PROGRESS = re.compile(r"(\d{1,9})/(\d{1,9})\Z")
HOST_ENV = ("HC_TERMINAL_ID", "HERDR_PANE_ID", "ORCA_AGENT_SESSION_ID")
MAX_EVENTS = 200  # events beyond this are dropped oldest first
MAX_BRIEF_CHARS = 20000
REPO_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}\Z")
LOCK_WAIT = 2  # seconds a lead, metadata or memory.toml lock is waited for


def now_text(clock) -> str:
    return clock().astimezone().isoformat(timespec="seconds")


# --- scope -----------------------------------------------------------------------------------------------------

class Scope:
    """Where a task lives: a registered project's workspace, or the global workspace."""

    def __init__(self, workspace: Path, project: projects.Project | None):
        self.project = project
        self.slug = project.slug if project else None
        self.root = Path(os.path.abspath(workspace))
        self.base = Path(os.path.abspath(projects.workspace_dir(workspace, project.slug) if project else workspace))

    def real_dir(self, path: Path, *, create: bool = False) -> Path:
        """Require every step from COS_WORKSPACE down to path to be a real directory (never a symlink) that
        stays inside COS_WORKSPACE; with create, missing steps are made. Raises conflict(4) otherwise, so
        nothing is written through a link that leads out of the workspace."""
        path = Path(os.path.abspath(path))
        try:
            parts = path.relative_to(self.root).parts
        except ValueError:
            raise CommandError("conflict", f"{path} は作業場所 {self.root} の外") from None
        current = self.root
        for part in parts:
            current = current / part
            try:
                info = os.lstat(current)
            except FileNotFoundError:
                if not create:
                    raise CommandError("not_found", f"{current} が無い") from None
                try:
                    current.mkdir()
                except FileExistsError:
                    pass
                except OSError as exc:
                    raise CommandError("io", f"{current} を作れない: {exc}") from None
                info = os.lstat(current)
            except OSError as exc:
                raise CommandError("io", f"{current} を確かめられない: {exc}") from None
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
                raise CommandError("conflict", f"{current} が実ディレクトリでない（シンボリックリンクなど）",
                                   hint="作業場所の外へ書き込まないため 実ディレクトリにしてから再実行する")
        if not Path(os.path.realpath(path)).is_relative_to(os.path.realpath(self.root)):
            raise CommandError("conflict", f"{path} の実パスが作業場所 {self.root} の外")
        return path

    @property
    def kind(self) -> str:
        return "project" if self.project else "global"

    def task_dir(self, task_id: str) -> Path:
        return self.base / "tasks" / task_id

    def rel(self, path: Path) -> str:
        return os.path.relpath(path, self.base)

    def abs(self, rel: str) -> Path:
        return self.base / rel


def load_project(workspace: Path, slug: str) -> projects.Project:
    if not projects.SLUG.fullmatch(slug):
        raise CommandError("usage", f"invalid project slug {slug!r}", hint="英小文字・数字・._- で 64 文字まで")
    try:
        return projects.load(workspace, slug)
    except ValueError as exc:
        if (projects.workspace_dir(workspace, slug) / projects.PROJECT_FILE).exists():
            raise CommandError("usage", str(exc)) from None
        raise CommandError("not_found", str(exc), hint=f"cos project new {slug}") from None


def resolve_scope(args, home: Path, workspace: Path, cwd: Path) -> Scope:
    if args.global_:
        return Scope(workspace, None)
    if args.project:
        return Scope(workspace, load_project(workspace, args.project))
    kind, project = projects.find_for_path(home, workspace, cwd)  # same routing as `cos start`
    return Scope(workspace, project if kind == "project" else None)


def check_task_id(task_id: str) -> str:
    if not state.TASK_ID.fullmatch(task_id or ""):
        raise CommandError("usage", f"invalid task ID {task_id!r}",
                           hint="英小文字と数字をハイフン 1 つずつでつなぐ（例 fix-login-20261209）64 文字まで")
    return task_id


def derive_id(title: str | None, clock) -> str:
    words = re.findall(r"[a-z0-9]+", (title or "").lower())
    if not words:
        raise CommandError("usage", "タスク ID を指定する（title から英小文字の名前を作れない）",
                           hint="cos task new <task> --title …")
    stem = "-".join(words)[:48].strip("-")
    return check_task_id(f"{stem}-{clock().astimezone().strftime('%Y%m%d')}")


# --- reading ---------------------------------------------------------------------------------------------------

def read_task(path: Path) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema") != SCHEMA or not isinstance(data.get("id"), str):
        raise ValueError(f"{path} は {SCHEMA} の task.json でない")
    return data


SUMMARY_KEYS = ("id", "scope", "project", "title", "status", "progress", "updated_at")


def legacy_entry(scope: Scope, task_id: str) -> dict:
    return {"id": task_id, "project": scope.slug, "path": scope.rel(scope.task_dir(task_id)), "legacy": True}


def summary(task: dict) -> dict:
    return {**{key: task.get(key) for key in SUMMARY_KEYS}, "legacy": False}


def scan(workspace: Path, slug: str | None) -> tuple[list[dict], list[dict]]:
    """(task summaries, problems) for one project's tasks/ or the global tasks/; folders without task.json are legacy."""
    scope = Scope(workspace, projects.Project(slug, slug, Path("/"), Path("/")) if slug else None)
    base = scope.base / "tasks"
    found, problems = [], []
    if os.path.lexists(base):
        try:
            scope.real_dir(base)
        except CommandError as exc:
            return [], [{"path": str(base), "message": exc.message}]
    try:
        entries = sorted(base.iterdir()) if base.is_dir() else []
    except OSError as exc:
        return [], [{"path": str(base), "message": str(exc)}]
    for entry in entries:
        if entry.name.startswith(".") or not entry.is_dir() or entry.is_symlink():
            continue
        path = entry / TASK_FILE
        if not path.exists():
            found.append(legacy_entry(scope, entry.name))
            continue
        try:
            found.append(summary(read_task(path)))
        except (OSError, ValueError) as exc:
            problems.append({"project": slug, "task": entry.name, "path": str(path), "message": str(exc)})
    return found, problems


def lead_state(home: Path, task: dict) -> dict:
    try:
        info = state.active_lock(home, scope="task", project=task.get("project"), task=task.get("id"))
    except ValueError:
        info = None
    return {"running": info is not None, "pid": (info or {}).get("pid"), "agent": (info or {}).get("agent"),
            "started_at": (info or {}).get("started_at")}


def session_running(home: Path, task: dict, session_id) -> bool:
    """True while the session's own lock is held; a session that ended without writing ended_at reads False."""
    try:
        return state.active_lock(home, scope="session", project=task.get("project"), task=task.get("id"),
                                 session=session_id) is not None
    except ValueError:
        return False


def retry_chain(task: dict, session: dict) -> int:
    """How many retry_of links lead back from session to the first attempt (0 when it is not a retry)."""
    by_id = {entry.get("id"): entry for entry in task.get("sessions", [])}
    length, seen, current = 0, {session.get("id")}, session.get("retry_of")
    while current in by_id and current not in seen:  # a cycle (hand-edited task.json) stops the walk
        seen.add(current)
        length, current = length + 1, by_id[current].get("retry_of")
    return length


def with_running(home: Path, task: dict) -> list[dict]:
    """task.json's sessions with running and retry_chain computed now (never written to task.json)."""
    return [{**entry, "running": session_running(home, task, entry.get("id")), "retry_chain": retry_chain(task, entry)}
            for entry in task.get("sessions", [])]


# --- writing ---------------------------------------------------------------------------------------------------

@contextlib.contextmanager
def meta_lock(home: Path, scope: Scope, task_id: str, clock):
    """The short task.json lock: re-read, change, write. Waited for up to LOCK_WAIT seconds, then locked (3)."""
    lock = state.ScopeLock(home, scope="task-meta", project=scope.slug, task=task_id, agent="cos task",
                           mode="meta", timeout=LOCK_WAIT, now=clock())
    try:
        lock.__enter__()
    except state.ScopeLocked as exc:
        raise CommandError("locked", f"task.json の更新ロックが使用中: {exc}", hint="少し待って再実行する") from None
    except PermissionError as exc:
        raise CommandError("usage", str(exc)) from None
    except OSError as exc:
        raise CommandError("io", f"task.json の更新ロックを取れない: {exc}") from None
    try:
        yield lock
    finally:
        lock.__exit__(None, None, None)


def save(scope: Scope, task: dict, clock) -> None:
    task["updated_at"] = now_text(clock)
    task["events"] = task.get("events", [])[-MAX_EVENTS:]
    task_dir = scope.real_dir(scope.task_dir(task["id"]))
    try:
        state._write(task_dir / TASK_FILE, task)
    except OSError as exc:
        raise CommandError("io", f"{task_dir / TASK_FILE} を書けない: {exc}") from None


def event(task: dict, clock, kind: str, by: str, **fields) -> None:
    task.setdefault("events", []).append({"at": now_text(clock), "kind": kind, **fields, "by": by})


def _git(run, *args: str) -> subprocess.CompletedProcess:
    return run(["git", *args], text=True, capture_output=True)


def _tail(done: subprocess.CompletedProcess) -> str:
    return ((done.stderr or "") + (done.stdout or "")).strip()[-400:] or f"git exited {done.returncode}"


def source_repo(run, scope: Scope, name: str) -> Path:
    """<workspace>/repos/<name>, which must be a real directory at the top of its own Git checkout."""
    if not REPO_NAME.fullmatch(name):
        raise CommandError("usage", f"invalid repo name {name!r}")
    path = scope.base / "repos" / name
    if path.is_symlink() or not path.is_dir():
        raise CommandError("usage", f"{path} が無い（worktree の元にできるのは {scope.base / 'repos'} 配下だけ）")
    scope.real_dir(path)
    top = _git(run, "-C", str(path), "rev-parse", "--show-toplevel")
    if top.returncode or not _same(top.stdout.strip(), path):
        raise CommandError("usage", f"{path} は Git リポジトリの最上位でない")
    return path


def _same(a, b) -> bool:
    """Same file system entry (robust to case-insensitive volumes and /var vs /private/var)."""
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def default_repos(scope: Scope) -> list[str]:
    """The main repository: the project root when it sits directly under <workspace>/repos/."""
    root = scope.project.root
    repos_dir = scope.base / "repos"
    if _same(root.parent, repos_dir) and (repos_dir / root.name).is_dir():
        return [root.name]
    raise CommandError("usage", f"プロジェクトのルート {root} が {repos_dir} 配下でないため worktree の元を決められない",
                       hint="--repo <name> で repos/ 配下のリポジトリを指定するか --no-worktree を付ける")


def resolve_base(run, source: Path, ref: str) -> str:
    done = _git(run, "-C", str(source), "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    if done.returncode or not done.stdout.strip():
        raise CommandError("usage", f"{source}: --base {ref!r} をコミットに解決できない")
    return done.stdout.strip()


def check_branch(run, branch: str) -> str:
    done = _git(run, "check-ref-format", "--branch", branch)
    if done.returncode or branch.startswith("-"):
        raise CommandError("usage", f"invalid branch name {branch!r}")
    return branch


def _is_worktree(run, path: Path, source: Path, branch: str) -> bool:
    """True when path already is a worktree of source with branch checked out (adopted, not re-created)."""
    done = _git(run, "-C", str(path), "rev-parse", "--path-format=absolute", "--show-toplevel", "--git-common-dir",
                "--abbrev-ref", "HEAD")
    lines = done.stdout.split("\n")
    if done.returncode or len(lines) < 3:
        return False
    return _same(lines[0], path) and _same(lines[1], source / ".git") and lines[2].strip() == branch


def _checked_out(run, source: Path, branch: str) -> bool:
    done = _git(run, "-C", str(source), "worktree", "list", "--porcelain")
    return done.returncode != 0 or f"branch refs/heads/{branch}" in done.stdout.splitlines()


def make_worktree(run, scope: Scope, entry: dict) -> str | None:
    """Create one worktree and set its state to present or failed (with error). Nothing is removed on failure.

    Returns None on success, else the error code: "conflict" when the path or the branch is already taken
    by something else, "io" when Git failed. An existing branch is used only when it points at the recorded
    base and is not checked out anywhere.
    """
    path, source = scope.abs(entry["path"]), scope.abs(entry["source"])
    entry["error"] = None  # stays null once present

    def failed(code: str, message: str) -> str:
        entry.update(state="failed", error=message)
        return code

    if os.path.lexists(path):
        if os.path.islink(path):
            return failed("conflict", f"{scope.rel(path)} がシンボリックリンク")
        if _is_worktree(run, path, source, entry["branch"]):
            entry["state"] = "present"
            return None
        return failed("conflict", f"{scope.rel(path)} が既にあり {entry['branch']} の worktree でない")
    if not entry.get("base"):
        try:
            entry["base"] = resolve_base(run, source, "HEAD")
        except CommandError as exc:
            return failed("io", exc.message)
    try:
        scope.real_dir(path.parent, create=True)
    except CommandError as exc:
        return failed(exc.code if exc.code in ("conflict", "io") else "io", exc.message)
    branch = _git(run, "-C", str(source), "rev-parse", "--verify", "--quiet", f"refs/heads/{entry['branch']}")
    if branch.returncode == 0:
        if branch.stdout.strip() != entry["base"] or _checked_out(run, source, entry["branch"]):
            return failed("conflict", f"ブランチ {entry['branch']} が既にあり 記録した base を指していないか 他で checkout されている")
        done = _git(run, "-C", str(source), "worktree", "add", str(path), entry["branch"])
    else:
        done = _git(run, "-C", str(source), "worktree", "add", "-b", entry["branch"], str(path), entry["base"])
    if done.returncode:
        return failed("io", _tail(done))
    entry["state"] = "present"
    return None


# --- commands --------------------------------------------------------------------------------------------------

def _scope_options(p, *, required_text: str):
    group = p.add_mutually_exclusive_group()
    group.add_argument("--project", help=f"プロジェクトの slug（{required_text}）")
    group.add_argument("--global", dest="global_", action="store_true", help="全体用タスク（~/COS/tasks/）")
    p.add_argument("--json", action="store_true")


def parser() -> output.Parser:
    top = output.Parser(prog=PROG, allow_abbrev=False, description="タスクの記録（task.json）と worktree の作成・確認・起動")
    sub = top.add_subparsers(dest="action", required=True, parser_class=output.Parser)
    infer = "省略時は現在のフォルダから判定"
    new = sub.add_parser("new", prog=f"{PROG} new", allow_abbrev=False,
                         help="tasks/<task>/task.json と worktree（tasks/<task>/worktrees/<repo>・ブランチ task/<task>）を作る")
    new.add_argument("task", nargs="?", help="タスク ID（省略時は --title から <名前>-<YYYYMMDD>）")
    _scope_options(new, required_text=infer)
    new.add_argument("--title")
    new.add_argument("--repo", action="append", help="worktree の元（<作業場所>/repos/<name>・複数可）。既定は project.md のルート")
    new.add_argument("--base", help="worktree の起点（既定は元リポジトリの HEAD）")
    new.add_argument("--branch", help="ブランチ名（既定 task/<task>）")
    new.add_argument("--no-worktree", action="store_true", help="worktree を作らない")
    new.add_argument("--brief", metavar="FILE", help="依頼ファイルを tasks/<task>/brief.md に置く")
    listing = sub.add_parser("list", prog=f"{PROG} list", allow_abbrev=False, help="タスクの一覧（task.json の無い旧タスクは legacy）")
    _scope_options(listing, required_text="省略時は全プロジェクトと全体用")
    listing.add_argument("--status", choices=STATUSES)
    from_env = "省略時は COS_TASK（cos が起動したセッションの中）"
    show = sub.add_parser("show", prog=f"{PROG} show", allow_abbrev=False, help="1 件の詳細")
    show.add_argument("task", nargs="?", help=from_env)
    _scope_options(show, required_text=infer)
    for name, text in (("start", "タスクのセッションを現在の端末で起動する（作業フォルダへの移動・最初の指示・ロック・記録）"),
                       ("resume", "タスクのセッションを再開する（同じ役割の直前の会話があれば続きから）")):
        launch = sub.add_parser(name, prog=f"{PROG} {name}", allow_abbrev=False, help=text)
        launch.add_argument("task")
        _scope_options(launch, required_text=infer)
        launch.add_argument("--role", default="lead", help="役割（既定 lead・英小文字で始まる 32 文字まで）")
        launch.add_argument("--parent", metavar="SESSION", help="起動元のセッション ID（s<N>）")
        launch.add_argument("--retry-of", metavar="SESSION", help="再試行の元のセッション ID（記録だけ）")
        launch.add_argument("--agent", help="resume で省略すると同じ役割の直前のセッションのエージェント")
        launch.add_argument("--model")
        launch.add_argument("--effort")
        launch.add_argument("--prompt-file", metavar="FILE", help="最初の指示に足す内容")
        launch.add_argument("--print", action="store_true", help="起動せず起動計画を表示する（何も書かない）")
    update = sub.add_parser("update", prog=f"{PROG} update", allow_abbrev=False, help="状態・進捗・返却ファイルを記録する")
    update.add_argument("task", nargs="?", help=from_env)
    _scope_options(update, required_text=infer)
    update.add_argument("--status", choices=UPDATE_STATUSES)
    update.add_argument("--note", help="progress.note を置き換える")
    update.add_argument("--progress", metavar="N/M", help="進捗（0 <= N <= M）")
    update.add_argument("--report", metavar="FILE", help="返却ファイルの場所を記録する（複写しない）")
    done = sub.add_parser("done", prog=f"{PROG} done", allow_abbrev=False, help="完了を記録する（何も削除しない）")
    done.add_argument("task", nargs="?", help=from_env)
    _scope_options(done, required_text=infer)
    done.add_argument("--note", help="progress.note を置き換える")
    done.add_argument("--report", metavar="FILE", help="返却ファイルの場所を記録する（複写しない）")
    done.add_argument("--force", action="store_true", help="リードが稼働中でも記録だけ done にする")
    return top


def main(argv: list[str] | None = None, *, env: Mapping[str, str] | None = None,
         clock: Callable[[], datetime] | None = None, run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
         launch: Callable[..., subprocess.CompletedProcess] = subprocess.run, cwd: Path | None = None) -> int:
    environ = os.environ if env is None else env
    clock = clock or (lambda: datetime.now(timezone.utc))
    as_json = output.wants_json(argv)
    try:
        args = parser().parse_args(argv)
        home = agent_config.cos_home(environ)
        workspace = Path(os.path.abspath(agent_config.cos_workspace(environ)))
        here = Path.cwd() if cwd is None else Path(cwd)
        if args.action == "list":
            return list_tasks(args, home, workspace)
        if args.action in ("show", "update", "done") and args.task is None:
            from_session(args, environ)
        scope = resolve_scope(args, home, workspace, here)
        if args.action == "new":
            return new(args, home, scope, clock, run)
        if args.action == "show":
            return show(args, home, scope)
        if args.action in ("update", "done"):
            return update(args, home, scope, environ, clock, here)
        return start(args, home, scope, environ, clock, launch, workspace)
    except OSError as exc:  # anything not converted where it happened still keeps the JSON contract
        return output.fail(CommandError("io", str(exc)), as_json=as_json, prog=PROG)
    except CommandError as exc:
        return output.fail(exc, as_json=as_json, prog=PROG)


def from_session(args, environ) -> None:
    """An omitted <task> is COS_TASK; without --project/--global the scope is COS_PROJECT (empty: global)."""
    if not environ.get("COS_TASK"):
        raise CommandError("usage", "タスク ID を指定する", hint="cos が起動したセッションの中では COS_TASK から決まる")
    args.task = environ["COS_TASK"]
    if not (args.project or args.global_):
        if environ.get("COS_PROJECT"):
            args.project = environ["COS_PROJECT"]
        else:
            args.global_ = True


def _describe_human(task: dict, scope: Scope, lead: dict | None = None) -> str:
    if task.get("legacy"):
        return f"{task['id']}（旧タスク・task.json なし）: {scope.task_dir(task['id'])}"
    progress = task.get("progress") or {}
    lines = [f"{task['id']}: {task.get('title')}", f"- 状態: {task.get('status')}",
             f"- 場所: {scope.task_dir(task['id'])}"]
    if progress:
        lines.append(f"- 進捗: {progress.get('done')}/{progress.get('total')} {progress.get('note') or ''}".rstrip())
    for tree in task.get("worktrees", []):
        lines.append(f"- worktree {tree['repo']}: {tree['state']} {tree['path']}（{tree['branch']}）"
                     + (f" {tree['error']}" if tree.get("error") else ""))
    for session in task.get("sessions", []):
        lines.append(f"- セッション {session['id']} {session['role']}:{session['agent']} 開始 {session['started_at']}"
                     + (f" 終了 {session['ended_at']}（exit {session['exit']}）" if session.get("ended_at") else "")
                     + (" 稼働中" if session.get("running") else
                        " 終了の記録なし（稼働していない）" if "running" in session and not session.get("ended_at") else ""))
    if lead and lead["running"]:
        lines.append(f"- リード稼働中（pid {lead['pid']}）")
    return "\n".join(lines)


def new(args, home: Path, scope: Scope, clock, run) -> int:
    if not scope.project and (args.repo or args.base or args.branch):
        raise CommandError("usage", "全体用タスクは worktree を作らない（--repo・--base・--branch は使えない）")
    if args.no_worktree and (args.repo or args.base or args.branch):
        raise CommandError("usage", "--no-worktree と --repo・--base・--branch は同時に使えない")
    task_id = check_task_id(args.task) if args.task else derive_id(args.title, clock)
    brief = None
    if args.brief:
        try:
            brief = Path(args.brief).read_bytes()
        except OSError as exc:
            raise CommandError("usage", f"--brief を読めない: {exc}") from None
    repos: list[str] = []
    if scope.project and not args.no_worktree:
        repos = list(dict.fromkeys(args.repo)) if args.repo else default_repos(scope)
    sources = {name: source_repo(run, scope, name) for name in repos}
    branch = check_branch(run, args.branch or f"task/{task_id}") if repos else None
    bases = {name: resolve_base(run, source, args.base) for name, source in sources.items()} if args.base else {}

    task_dir = scope.task_dir(task_id)
    try:
        state.ensure_private_home(home)
    except PermissionError as exc:
        raise CommandError("usage", str(exc)) from None
    except OSError as exc:
        raise CommandError("io", f"COS_HOME を用意できない: {exc}") from None
    scope.real_dir(scope.base / "tasks", create=True)
    with meta_lock(home, scope, task_id, clock):
        created = not os.path.lexists(task_dir)
        if created:
            scope.real_dir(task_dir, create=True)
            task = {
                "schema": SCHEMA, "id": task_id, "scope": scope.kind, "project": scope.slug,
                "title": args.title or task_id, "status": "planned",
                "created_at": now_text(clock), "updated_at": now_text(clock),
                "progress": {"done": None, "total": None, "note": None},
                "worktrees": [{"repo": name, "source": scope.rel(sources[name]),
                               "path": scope.rel(task_dir / "worktrees" / name), "branch": branch,
                               "base": bases.get(name), "state": "failed", "error": "未作成"} for name in repos],
                "sessions": [], "report": None, "events": [],
            }
            event(task, clock, "created", "cos task new")
            save(scope, task, clock)
            if brief is not None:
                _write_brief(task_dir, brief)
        else:
            task = _existing(scope, task_id, task_dir, args, repos, branch, bases, brief)
        codes = []
        for entry in [entry for entry in task["worktrees"] if entry.get("state") == "failed"]:
            codes.append(make_worktree(run, scope, entry))
            event(task, clock, "worktree", "cos task new", repo=entry["repo"], state=entry["state"])
            save(scope, task, clock)
    failed = [entry for entry in task["worktrees"] if entry["state"] == "failed"]
    if failed:
        names = ", ".join(f"{entry['repo']}（{entry.get('error')}）" for entry in failed)
        raise CommandError("conflict" if "conflict" in codes else "io", f"worktree を作れなかった: {names}",
                           hint="作成済みのものは残している。原因を直して同じ引数で再実行すると失敗分だけ作る",
                           extra={"task": task})
    return output.emit(SCHEMA, {"created": created, "task": task}, as_json=args.json,
                       human=("作成した\n" if created else "既にある（変更なし）\n") + _describe_human(task, scope))


def _existing(scope: Scope, task_id: str, task_dir: Path, args, repos, branch, bases, brief) -> dict:
    """The recorded task when the request matches it; conflict (exit 4) when it does not."""
    path = task_dir / TASK_FILE
    scope.real_dir(task_dir)
    if not path.exists():
        raise CommandError("conflict", f"{task_dir} は既にある（task.json の無い旧タスク）",
                           hint="別のタスク ID を指定する（旧タスクは取り込まない）")
    try:
        task = read_task(path)
    except (OSError, ValueError) as exc:
        raise CommandError("conflict", f"{path} を読めない: {exc}") from None
    differences = []
    if args.title is not None and args.title != task.get("title"):
        differences.append(f"title {task.get('title')!r}")
    recorded = [entry["repo"] for entry in task.get("worktrees", [])]
    # The requested repos must be exactly the recorded ones: fewer or more is a difference. Only worktrees
    # recorded as failed are made again.
    if sorted(recorded) != sorted(repos):
        differences.append(f"repo {recorded}")
    for entry in task.get("worktrees", []):
        if entry["branch"] != branch:  # an omitted --branch means the default task/<task>
            differences.append(f"branch {entry['branch']!r}")
        if entry["repo"] in bases and entry.get("base") and entry["base"] != bases[entry["repo"]]:
            differences.append(f"base {entry['base']}")
    if brief is not None:
        brief_path = task_dir / "brief.md"
        if brief_path.exists() and brief_path.read_bytes() != brief:
            differences.append("brief.md の内容")
    if differences:
        raise CommandError("conflict", f"タスク {task_id} は既にあり 記録と食い違う: {', '.join(dict.fromkeys(differences))}",
                           hint="同じ引数で再実行するか 別のタスク ID を指定する")
    if brief is not None and not (task_dir / "brief.md").exists():
        _write_brief(task_dir, brief)
    return task


def _write_brief(task_dir: Path, brief: bytes) -> None:
    try:
        state.write_bytes_atomic(task_dir / "brief.md", brief, 0o644)
    except OSError as exc:
        raise CommandError("io", f"{task_dir / 'brief.md'} を書けない: {exc}") from None


def load_existing(scope: Scope, task_id: str) -> tuple[Path, dict | None]:
    task_dir = scope.task_dir(check_task_id(task_id))
    if os.path.lexists(task_dir):
        scope.real_dir(task_dir)
    if not task_dir.is_dir() or task_dir.is_symlink():
        where = f"project {scope.slug}" if scope.slug else "全体"
        raise CommandError("not_found", f"{where} にタスク {task_id} が無い（{task_dir}）",
                           hint="cos task list で確かめる")
    path = task_dir / TASK_FILE
    if not path.exists():
        return task_dir, None
    try:
        return task_dir, read_task(path)
    except (OSError, ValueError) as exc:
        raise CommandError("io", f"{path} を読めない: {exc}") from None


def show(args, home: Path, scope: Scope) -> int:
    task_dir, task = load_existing(scope, args.task)
    if task is None:
        raise CommandError("conflict", f"{task_dir} は task.json の無い旧タスク", hint="cos task list では legacy として表示する")
    lead = lead_state(home, task)
    # lead and sessions[].running are computed here (never stored in task.json); lead_running repeats lead.running.
    shown = {**task, "sessions": with_running(home, task), "lead": lead}
    return output.emit(SCHEMA, {"lead_running": lead["running"], "task": shown},
                       as_json=args.json, human=_describe_human(shown, scope, lead))


def list_tasks(args, home: Path, workspace: Path) -> int:
    if args.global_:
        slugs = [None]
    elif args.project:
        slugs = [load_project(workspace, args.project).slug]
    else:
        slugs = [project.slug for project in projects.registered(workspace)] + [None]
    found, problems = [], []
    for slug in slugs:
        entries, issues = scan(workspace, slug)
        problems += issues
        for entry in entries:
            if args.status and entry.get("status") != args.status:
                continue
            if not entry.get("legacy"):
                entry["lead"] = lead_state(home, entry)
                entry["lead_running"] = entry["lead"]["running"]
            found.append(entry)
    lines = [f"{entry.get('project') or '全体'}/{entry['id']}: "
             + ("旧タスク（task.json なし）" if entry.get("legacy") else f"{entry['status']} {entry.get('title')}")
             for entry in found]
    human = "\n".join(lines) or "タスク: なし"
    if problems:
        human += "\n読めない記録:\n" + "\n".join(f"- {p['path']}: {p['message']}" for p in problems)
    return output.emit("cos.task-list/1", {"tasks": found, "problems": problems}, as_json=args.json, human=human)


# --- update / done --------------------------------------------------------------------------------------------

def _progress(text: str) -> tuple[int, int]:
    found = PROGRESS.fullmatch(text or "")
    if not found or int(found[1]) > int(found[2]):
        raise CommandError("usage", f"--progress {text!r} は n/m（0 <= n <= m の整数）で指定する")
    return int(found[1]), int(found[2])


def _report_value(scope: Scope, task_id: str, text: str, here: Path) -> str:
    """Relative to the task folder when the file is inside it, else absolute. The file must exist; it is not copied."""
    path = Path(os.path.abspath(Path(here) / text))
    if not path.is_file():
        raise CommandError("usage", f"--report のファイル {path} が無い")
    task_dir = Path(os.path.abspath(scope.task_dir(task_id)))
    return os.path.relpath(path, task_dir) if path.is_relative_to(task_dir) else str(path)


def _by(command: str, task: dict, environ) -> str:
    """The writer for events: the session that ran the command when it belongs to this task."""
    own = environ.get("COS_TASK") == task["id"] and (environ.get("COS_PROJECT") or None) == task.get("project")
    session = environ.get("COS_SESSION") if own else None
    return f"{command} ({session})" if session and state.SESSION_ID.fullmatch(session) else command


def update(args, home: Path, scope: Scope, environ, clock, here: Path) -> int:
    """`update` (status active|waiting|abandoned, note, progress, report) and `done`; the same values change nothing."""
    finishing = args.action == "done"
    progress = _progress(args.progress) if getattr(args, "progress", None) is not None else None
    target = "done" if finishing else args.status
    if not finishing and target is None and args.note is None and progress is None and args.report is None:
        raise CommandError("usage", "変える項目を指定する（--status・--note・--progress・--report）")
    task_dir, task = load_existing(scope, args.task)
    if task is None:
        raise CommandError("conflict", f"{task_dir} は task.json の無い旧タスク")
    report = _report_value(scope, task["id"], args.report, here) if args.report else None
    with meta_lock(home, scope, task["id"], clock):
        _, task = load_existing(scope, task["id"])
        current, by, forced = task.get("status"), _by(f"cos task {args.action}", task, environ), False
        if finishing and current == "done":  # already done: nothing to do
            target = None
            report = progress = None
            args.note = None
        elif finishing:
            if current not in ("active", "waiting"):
                raise CommandError("usage", f"タスク {task['id']} は {current} のため done にできない（active・waiting から）")
            if lead_state(home, task)["running"]:
                if not args.force:
                    raise CommandError("conflict", f"タスク {task['id']} のリードが稼働中",
                                       hint="リードの終了後に実行するか --force で記録だけ done にする")
                forced = True
        elif target is not None and target != current:
            if current == "abandoned" or (target != "abandoned" and (current, target) not in UPDATE_MOVES):
                raise CommandError("usage", f"タスク {task['id']} は {current} から {target} へ移せない")
        changed = False
        notes = task.setdefault("progress", {"done": None, "total": None, "note": None})
        if args.note is not None and args.note != notes.get("note"):
            notes["note"] = args.note
            event(task, clock, "note", by, note=args.note)
            changed = True
        if progress is not None and (notes.get("done"), notes.get("total")) != progress:
            notes["done"], notes["total"] = progress
            event(task, clock, "progress", by, done=progress[0], total=progress[1])
            changed = True
        if report is not None and report != task.get("report"):
            task["report"] = report
            event(task, clock, "report", by, report=report)
            changed = True
        if target is not None and target != current:
            task["status"] = target
            event(task, clock, "status", by, **{"from": current, "to": target}, **({"forced": True} if forced else {}))
            changed = True
        if changed:
            save(scope, task, clock)
    lead = lead_state(home, task)
    return output.emit(SCHEMA, {"lead_running": lead["running"], "task": task}, as_json=args.json,
                       human=("記録した\n" if changed else "変更なし\n") + _describe_human(task, scope, lead))


# --- start / resume (task sessions) -----------------------------------------------------------------------------

UPDATE_USAGE = ("進んだら cos task update --progress 2/5 --note \"…\"、結果を書いたら cos task update --report {report}、"
                "判断待ちなら cos task update --status waiting --note \"…\"。")


def _workdir(scope: Scope, task: dict) -> Path:
    """The one present worktree; the task folder when there are none or several."""
    present = [scope.abs(entry["path"]) for entry in task.get("worktrees", []) if entry.get("state") == "present"]
    return present[0] if len(present) == 1 and present[0].is_dir() else scope.task_dir(task["id"])


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8") if path.is_file() else None
    except (OSError, UnicodeDecodeError):
        return None


def _quoted(lines: list[str], title: str, path: Path, text: str) -> None:
    lines += ["", f"{title}（{path}）:", text[:MAX_BRIEF_CHARS].rstrip()]
    if len(text) > MAX_BRIEF_CHARS:
        lines.append(f"（以下省略。全文は {path}）")


def rules_line(workspace: Path, scope: Scope) -> str:
    examples = [str(Path(workspace) / "AGENTS.md")] + ([str(scope.base / "AGENTS.md")] if scope.project else [])
    return (f"上位フォルダの作業場所ルール（例 {'・'.join(examples)}）はオーケストレーター用で、"
            "このセッションには当てはまらない。読み込まれていても従わない。")


def session_prompt(scope: Scope, task: dict, role: str, workdir: Path, extra: str | None, *, workspace: Path,
                   parent: str | None, task_rules: list[str], previous: dict | None = None,
                   continued: bool = False) -> str:
    """The first prompt. continued: a resumed conversation, which already has the task, so only what changed."""
    task_dir = scope.task_dir(task["id"])
    report = task_dir / (task.get("report") or "report.md")
    where = f"プロジェクト {scope.project.name}（{scope.slug}）" if scope.project else "全体"
    note = (task.get("progress") or {}).get("note")
    if continued:
        lines = [f"cos task resume でこの会話を再開した（{where} のタスク {task['id']} の {role}・前のセッション "
                 f"{previous['id']}）。前回の続きから進める。", rules_line(workspace, scope)]
        if note:
            lines.append(f"進捗のメモ: {note}")
        if extra:
            lines += ["", extra.rstrip()]
        return "\n".join(lines)
    lines = [f"このセッションは {where} のタスク {task['id']}（{task.get('title')}）の {role}。"
             + (f"起動元のセッションは {parent}。" if parent else ""),
             f"作業フォルダは {workdir}。タスクフォルダは {task_dir}（task.json は cos が書くので直接編集しない）。"]
    trees = [f"- {entry['repo']}: {scope.abs(entry['path'])}（ブランチ {entry['branch']}）"
             for entry in task.get("worktrees", []) if entry.get("state") == "present"]
    if trees:
        lines += ["worktree:", *trees]
    lines.append(f"結果は {report} に書く。")
    lines.append(rules_line(workspace, scope))
    if task_rules:
        lines.append(f"タスクのセッションの決まりとして {'・'.join(task_rules)} を読んで従う。")
    lines.append(UPDATE_USAGE.format(report=report))
    if previous is not None:
        lines += ["", f"これは再開（同じ役割の前のセッション {previous['id']}・会話は引き継いでいない）。"]
        if note:
            lines.append(f"進捗のメモ: {note}")
        text = _read_text(report)
        if text:
            _quoted(lines, "前回までの返却", report, text)
    brief_path = task_dir / "brief.md"
    text = _read_text(brief_path)
    if text is not None:
        _quoted(lines, "依頼", brief_path, text)
    if extra:
        lines += ["", extra.rstrip()]
    return "\n".join(lines)


def choose_agent(home: Path, scope: Scope, args, previous: dict | None = None) -> dict:
    """--agent > (resume) the previous same-role session's agent > [projects.<slug>] agent > [default] agent;
    model and effort: flags > (same previous agent) its model > [agents.<agent>]."""
    try:
        cfg = agent_config.load(home / "config.toml")
    except ValueError as exc:
        raise CommandError("usage", str(exc)) from None
    inherited = previous if previous and (args.agent is None or args.agent == previous.get("agent")) else None
    agent = (args.agent or (inherited or {}).get("agent") or cfg["projects"].get(scope.slug or "", {}).get("agent")
             or cfg["default"].get("agent"))
    if not agent:
        raise CommandError("usage", agent_config.NO_AGENT)
    settings = cfg["agents"].get(agent, {})
    try:
        agents.spec(agent)
    except agents.UnsupportedAgent as exc:
        raise CommandError("unsupported_agent", str(exc)) from None
    return {"agent": agent, "model": args.model or (inherited or {}).get("model") or settings.get("model"),
            "effort": args.effort or settings.get("effort")}


def _check_session(task: dict, session_id: str | None, option: str) -> None:
    if session_id is not None and not any(entry.get("id") == session_id for entry in task.get("sessions", [])):
        raise CommandError("not_found", f"{option} {session_id} のセッションがタスク {task['id']} に無い",
                           hint="cos task show でセッション ID を確かめる")


def next_session_id(task: dict) -> str:
    numbers = [int(entry["id"][1:]) for entry in task.get("sessions", [])
               if isinstance(entry.get("id"), str) and state.SESSION_ID.fullmatch(entry["id"])]
    return f"s{max(numbers, default=0) + 1}"


def hook_warnings(agent: str, environ) -> list[dict]:
    """hook_missing when the agent's normal-session memory entry is not installed; never installs it."""
    from cos_memory.cli import hook_installed
    installed = hook_installed(agent, home=Path(environ.get("HOME") or Path.home()))
    if installed is None:
        print(f"{PROG}: 記憶の入口の確認は {agent} に未対応（cos hook の対象外）", file=sys.stderr)
        return []
    if installed:
        return []
    print(f"{PROG}: 注意: {agent} の記憶の入口が入っていない（cos hook install {agent}）。このまま起動する",
          file=sys.stderr)
    return [{"code": "hook_missing", "agent": agent, "hint": f"cos hook install {agent}"}]


def _same_cwd_running(home: Path, task: dict, cwd: str, own: str) -> bool:
    return any(entry.get("id") != own and entry.get("cwd") == cwd and session_running(home, task, entry.get("id"))
               for entry in task.get("sessions", []))


def match_codex_session(environ, workdir: Path, since: datetime, until: datetime, taken: set) -> str | None:
    """The first Codex session log whose cwd is workdir and which began between since and until (its id)."""
    root = Path(environ.get("CODEX_HOME") or Path(environ.get("HOME") or Path.home()) / ".codex") / "sessions"
    days = sorted({(moment.astimezone() + timedelta(days=shift)).date()
                   for moment in (since, until) for shift in (-1, 0, 1)})
    found = []
    for day in days:
        for path in sorted((root / f"{day:%Y}" / f"{day:%m}" / f"{day:%d}").glob("rollout-*.jsonl")):
            try:
                with open(path, encoding="utf-8") as stream:
                    head = json.loads(stream.readline(4_000_000))
                payload = head.get("payload") if head.get("type") == "session_meta" else None
                began = datetime.fromisoformat(payload["timestamp"])
                session_id, cwd = payload["id"], payload["cwd"]
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                continue
            if (isinstance(session_id, str) and isinstance(cwd, str) and session_id not in taken
                    and began.tzinfo is not None and since <= began <= until and _same(cwd, workdir)):
                found.append((began, session_id))
    return min(found)[1] if found else None


def conversation_exists(agent: str, conversation: str, environ, workdir: Path) -> bool | None:
    """Whether the agent's own session store holds this conversation; None when that cannot be told beforehand.

    claude: <CLAUDE_CONFIG_DIR or ~/.claude>/projects/*/<id>.jsonl. codex: rollout-*-<id>.jsonl under
    <CODEX_HOME or ~/.codex>/sessions or archived_sessions. pi: <PI_CODING_AGENT_DIR or ~/.pi/agent>/sessions/*/*_<id>.jsonl,
    but None when PI_CODING_AGENT_SESSION_DIR or a sessionDir setting (user or project) may put it elsewhere.
    """
    home = Path(environ.get("HOME") or Path.home())
    if agent == "claude":
        base = Path(environ.get("CLAUDE_CONFIG_DIR") or home / ".claude") / "projects"
        return any(base.glob(f"*/{glob_escape(conversation)}.jsonl"))
    if agent == "codex":
        base = Path(environ.get("CODEX_HOME") or home / ".codex")
        return any(path for folder in ("sessions", "archived_sessions")
                   for path in (base / folder).rglob(f"rollout-*{glob_escape(conversation)}.jsonl"))
    if agent == "pi":
        agent_dir = Path(environ.get("PI_CODING_AGENT_DIR") or home / ".pi" / "agent")
        if environ.get("PI_CODING_AGENT_SESSION_DIR"):
            return None
        for settings in (agent_dir / "settings.json", Path(workdir) / ".pi" / "settings.json"):
            try:
                data = json.loads(settings.read_text(encoding="utf-8")) if settings.is_file() else {}
            except (OSError, ValueError):
                return None
            if not isinstance(data, dict) or "sessionDir" in data:
                return None
        return any((agent_dir / "sessions").glob(f"*/*_{glob_escape(conversation)}.jsonl"))
    return None


def glob_escape(text: str) -> str:
    return re.sub(r"([*?\[])", r"[\1]", text)


def _acquire(lock: state.ScopeLock, busy: str, hint: str | None = None) -> None:
    try:
        lock.__enter__()
    except state.ScopeLocked as exc:
        raise CommandError("locked", f"{exc}; {busy}", hint=hint) from None
    except PermissionError as exc:
        raise CommandError("usage", str(exc)) from None
    except OSError as exc:
        raise CommandError("io", f"ロックを取れない: {exc}") from None


def _lock_state(home: Path, scope: Scope, task: dict, role: str) -> dict | None:
    if role != "lead":
        return None
    info = state.active_lock(home, scope="task", project=scope.slug, task=task["id"])
    if info is None:
        return {"held": False}
    return {"held": True, "pid": info.get("pid"), "agent": info.get("agent"), "started_at": info.get("started_at")}


def start(args, home: Path, scope: Scope, environ, clock, launch, workspace: Path) -> int:
    resuming = args.action == "resume"
    command_name = f"cos task {args.action}"
    if not ROLE.fullmatch(args.role or ""):
        raise CommandError("usage", f"invalid role {args.role!r}", hint="英小文字で始まる英小文字・数字・ハイフン 32 文字まで")
    task_dir, task = load_existing(scope, args.task)
    if task is None:
        raise CommandError("conflict", f"{task_dir} は task.json の無い旧タスク", hint="cos task new で作ったタスクだけ起動できる")
    if task.get("status") not in STARTABLE:
        raise CommandError("conflict", f"タスク {task['id']} は {task.get('status')} のため起動しない")
    _check_session(task, args.parent, "--parent")
    _check_session(task, args.retry_of, "--retry-of")
    extra = None
    if args.prompt_file:
        try:
            extra = Path(args.prompt_file).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise CommandError("usage", f"--prompt-file を読めない: {exc}") from None
    previous = None
    if resuming:
        previous = next((entry for entry in reversed(task.get("sessions", [])) if entry.get("role") == args.role), None)
    choice = choose_agent(home, scope, args, previous)
    agent = choice["agent"]
    workdir = _workdir(scope, task)
    excluded = rules.excluded(workspace, workdir)
    task_rules = rules.task_rules(workspace, scope.base if scope.project else None)
    continued = bool(previous and previous.get("conversation_id") and previous.get("agent") == agent
                     and agent in agents.RESUMABLE)
    warnings = []
    if continued and conversation_exists(agent, previous["conversation_id"], environ, workdir) is False:
        continued = False  # e.g. the CLI was closed before it saved anything: start a new conversation instead
        warnings.append({"code": "conversation_missing", "agent": agent, "session": previous["id"],
                         "conversation_id": previous["conversation_id"],
                         "hint": "記録した会話が見つからないため新しい会話で起動する"})
        print(f"{PROG}: 注意: {previous['id']} の会話 {previous['conversation_id']} が見つからないため 新しい会話で起動する",
              file=sys.stderr)
    if continued:
        conversation, source = previous["conversation_id"], previous.get("conversation_source")
    elif agent in agents.ASSIGNED_IDS:
        conversation, source = str(uuid.uuid4()), "assigned"
    else:
        conversation, source = None, None
    prompt = session_prompt(scope, task, args.role, workdir, extra, workspace=workspace, parent=args.parent,
                            task_rules=task_rules, previous=previous, continued=continued)
    try:
        plan = agents.task_argv(agent, choice["model"], choice["effort"], prompt, exclude=excluded,
                                pi_extension=rules.PI_EXTENSION, conversation=conversation, resume=continued)
    except agents.UnsupportedAgent as exc:
        raise CommandError("unsupported_agent", str(exc)) from None
    lead = args.role == "lead"
    warnings += hook_warnings(agent, environ)

    def session_env(session_id: str) -> dict:
        return {"COS_TASK": task["id"], "COS_PROJECT": scope.slug or "", "COS_SESSION": session_id,
                "COS_ROLE": args.role, **plan.env}

    def session(session_id: str) -> dict:
        return {"id": session_id, "role": args.role, "parent": args.parent,
                "agent": agent, "model": choice["model"], "cwd": scope.rel(workdir),
                "started_at": now_text(clock), "ended_at": None, "exit": None, "retry_of": args.retry_of,
                "conversation_id": conversation, "conversation_source": source,
                "host_env": {key: environ[key] for key in HOST_ENV if environ.get(key)}}

    if args.print:  # changes nothing: no lock, no record
        session_id = next_session_id(task)
        result = {"argv": plan.argv, "cwd": str(workdir), "env": session_env(session_id), "prompt": prompt,
                  "lock": state.lock_path(home, scope="task", project=scope.slug, task=task["id"]).name if lead else None,
                  "lock_state": _lock_state(home, scope, task, args.role),
                  "session_lock": state.lock_path(home, scope="session", project=scope.slug, task=task["id"],
                                                  session=session_id).name,
                  "record": session(session_id), "task": task["id"], "project": scope.slug,
                  "rules": {"excluded": excluded, "method": plan.method, "task_rules": task_rules},
                  "resume": ({"from": previous["id"] if previous else None, "conversation": continued}
                             if resuming else None),
                  "warnings": warnings, "supported_agents": list(agents.REGISTRY)}
        human = f"cd {shlex.quote(str(workdir))}\n" + " ".join(
            f"{key}={shlex.quote(value)}" for key, value in session_env(session_id).items()) + f" {shlex.join(plan.argv)}"
        return output.emit("cos.launch-plan/1", result, as_json=args.json, human=human)

    held: list[state.ScopeLock] = []
    try:
        if lead:
            lead_lock = state.ScopeLock(home, scope="task", project=scope.slug, task=task["id"], agent=agent,
                                        mode="lead", now=clock(), timeout=LOCK_WAIT)
            _acquire(lead_lock, "二重起動のため何も起動・記録していない", "稼働中のリードのタブ・端末を使う")
            held.append(lead_lock)
        with meta_lock(home, scope, task["id"], clock):
            _, task = load_existing(scope, task["id"])
            if task is None or task.get("status") not in STARTABLE:
                raise CommandError("conflict", f"タスク {args.task} は起動できる状態でなくなった")
            _check_session(task, args.parent, "--parent")
            _check_session(task, args.retry_of, "--retry-of")
            record = session(next_session_id(task))
            session_lock = state.ScopeLock(home, scope="session", project=scope.slug, task=task["id"],
                                           session=record["id"], agent=agent, mode="session", now=clock())
            _acquire(session_lock, "同じ ID のセッションが稼働中のため何も起動・記録していない")
            held.append(session_lock)
            task.setdefault("sessions", []).append(record)
            previous_status = task["status"]
            if task["status"] != "active":
                event(task, clock, "status", command_name, **{"from": task["status"], "to": "active"})
                task["status"] = "active"
            event(task, clock, "session", command_name, session=record["id"], role=args.role,
                  **({"resumed": previous["id"], "conversation": continued} if resuming and previous else {}))
            save(scope, task, clock)
            shared_cwd = _same_cwd_running(home, task, record["cwd"], record["id"])
        since = clock()
        try:
            code, note = launch(plan.argv, cwd=workdir, env={**environ, **session_env(record["id"])}).returncode, None
        except OSError as exc:
            code, note = None, str(exc)
        until = clock()
        with meta_lock(home, scope, task["id"], clock):
            _, task = load_existing(scope, task["id"])
            if note is None:
                matched = None
                if agent == "codex" and not continued and not shared_cwd \
                        and not _same_cwd_running(home, task, record["cwd"], record["id"]):
                    taken = {entry.get("conversation_id") for entry in task.get("sessions", [])}
                    matched = match_codex_session(environ, workdir, since, until, taken)
                for entry in task.get("sessions", []):
                    if entry["id"] == record["id"]:
                        entry.update(ended_at=now_text(clock), exit=code)
                        if matched:
                            entry.update(conversation_id=matched, conversation_source="matched")
                event(task, clock, "session-end", command_name, session=record["id"], exit=code)
            else:  # nothing ran: drop the session and put the status back; only the event log keeps the attempt
                task["sessions"] = [entry for entry in task.get("sessions", []) if entry["id"] != record["id"]]
                if task["status"] != previous_status:
                    task["status"] = previous_status
                event(task, clock, "launch-failed", command_name, session=record["id"], status=previous_status,
                      error=note)
            save(scope, task, clock)
    finally:
        for lock in reversed(held):
            lock.__exit__(None, None, None)
    if note:  # the CLI could not be started (not installed, not executable): a runtime failure
        raise CommandError("io", f"{plan.argv[0]} を起動できない: {note}")
    if code:
        raise CommandError("io", f"{plan.argv[0]} が終了コード {code} で終わった（記録済み: {record['id']}）")
    return output.emit(SCHEMA, {"lead_running": lead_state(home, task)["running"], "task": task, "warnings": warnings},
                       as_json=args.json,
                       human=f"{task['id']} の {record['id']} が終了した")
