"""`cos task new | list | show | start | resume | update | done | clean`: task records (tasks/<task>/task.json),
their Git worktrees and the task sessions.

A project task lives in ~/COS/projects/<slug>/tasks/<task>/, a global one in ~/COS/tasks/<task>/ (no worktrees).
task.json is written only by cos, always through a temporary file and a rename, under the task's metadata lock
(COS_HOME/state/locks/task-<slug>--<task>.meta.lock). Worktrees are made with `git worktree add` from
<workspace>/repos/<repo> only, at tasks/<task>/worktrees/<repo> on branch task/<task>; the source checkout is never
switched. Every task session holds task-<slug>--<task>.s<N>.lock while it runs, so `show` can tell a session that
ended without a record (its terminal was closed) from a running one; the lead also holds task-<slug>--<task>.lock,
so a task has one lead at a time. Only `clean --yes` deletes: the worktrees of a done task whose sessions have all
ended, and their merged branches. Paths in task.json are relative to the project (or global) workspace, so the
workspace can move.
"""
from __future__ import annotations

from datetime import datetime, timezone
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

from cos_orchestrator import config as agent_config
from cos_orchestrator import projects

from . import agents, conversations, output, rules, state
from .conversations import same_path as _same
from .output import CommandError

PROG = "cos task"
SCHEMA = "cos.task/1"
TASK_FILE = "task.json"
STATUSES = ("planned", "active", "waiting", "done", "abandoned", "cleaned")
STARTABLE = frozenset({"planned", "active", "waiting"})
REOPENABLE = STARTABLE | {"done", "cleaned"}  # `resume` is an explicit request, so it also reopens a finished task
UPDATE_STATUSES = ("active", "waiting", "abandoned")
# (from, to) pairs `cos task update` may write; any state but abandoned may also go to abandoned.
UPDATE_MOVES = frozenset({("planned", "active"), ("waiting", "active"), ("active", "waiting")})
ROLE = re.compile(r"[a-z][a-z0-9-]{0,31}\Z")
PROGRESS = re.compile(r"(\d{1,9})/(\d{1,9})\Z")
HOST_ENV = ("HC_TERMINAL_ID", "ORCA_AGENT_SESSION_ID")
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


def closed_by(task: dict) -> str | None:
    """What `done --closed-by` named when the task became done, else None; from the last status event."""
    if task.get("status") != "done":
        return None
    last = next((entry for entry in reversed(task.get("events", [])) if entry.get("kind") == "status"), {})
    return last.get("closed_by")


def summary(task: dict) -> dict:
    return {**{key: task.get(key) for key in SUMMARY_KEYS}, "closed_by": closed_by(task)}


def scan(workspace: Path, slug: str | None, home: Path | None = None) -> tuple[list[dict], list[dict]]:
    """(task summaries, problems) for one project's tasks/ or the global tasks/; a folder without task.json is no task.
    With home, each summary also says whether its lead runs or was interrupted."""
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
            continue
        try:
            task = read_task(path)
            found.append(summary(task))
            if home is not None:
                found[-1].update(lead=lead_state(home, task), lead_interrupted=lead_interrupted(home, task))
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


def interrupted(home: Path, task: dict, session: dict) -> bool:
    """The session ended without closing its record: recorded so already, or ended_at is null and its lock is free."""
    return session.get("interrupted") is True or (
        session.get("ended_at") is None and not session_running(home, task, session.get("id")))


def lead_interrupted(home: Path, task: dict) -> bool:
    """The latest lead session was interrupted (its tab was closed, the machine stopped); `resume` continues it."""
    last = next((entry for entry in reversed(task.get("sessions", [])) if entry.get("role") == "lead"), None)
    return last is not None and interrupted(home, task, last)


def mark_interrupted(home: Path, task: dict, clock, by: str) -> bool:
    """Close the record of interrupted sessions; under the metadata lock, before a save. When they really ended is
    unknown: with interrupted true, ended_at is when cos noticed."""
    found = [entry for entry in task.get("sessions", []) if entry.get("ended_at") is None and interrupted(home, task, entry)]
    for entry in found:
        entry.update(ended_at=now_text(clock), interrupted=True)
        event(task, clock, "session-interrupted", by, session=entry.get("id"))
    return bool(found)


def with_running(home: Path, task: dict) -> list[dict]:
    """task.json's sessions with running, interrupted and retry_chain computed now (never written to task.json)."""
    return [{**entry, "running": session_running(home, task, entry.get("id")),
             "interrupted": interrupted(home, task, entry), "retry_chain": retry_chain(task, entry)}
            for entry in task.get("sessions", [])]


def shown(home: Path, task: dict) -> dict:
    """The task as every command returns it: task.json plus lead and the sessions' state, computed now."""
    return {**task, "sessions": with_running(home, task), "lead": lead_state(home, task)}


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


def _branch_tip(run, source: Path, branch: str) -> str | None:
    done = _git(run, "-C", str(source), "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}")
    return done.stdout.strip() if done.returncode == 0 else None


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
        # Ours even when the add failed after making it; `clean` deletes only branches cos made.
        entry["branch_created"] = _branch_tip(run, source, entry["branch"]) is not None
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
    listing = sub.add_parser("list", prog=f"{PROG} list", allow_abbrev=False, help="タスクの一覧")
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
        launch.add_argument("--prompt-file", metavar="FILE", help="このセッションへの依頼（最初の指示に入れ briefs/<session>-<role>.md に控える）")
        launch.add_argument("--guide-file", metavar="FILE", action="append",
                            help="最初の指示の末尾に足す手順など（複数可・依頼ではないので控えない）")
        launch.add_argument("--print", action="store_true", help="起動せず起動計画を表示する（何も書かない）")
        if name == "resume":
            launch.add_argument("--new", action="store_true",
                                help="会話を引き継がず新しい会話で始める（依頼・前の報告・進捗のメモは最初の指示に入る）")
            launch.add_argument("--guide-file-on-new", metavar="FILE", action="append",
                                help="新しい会話で起動するときだけ最初の指示の末尾に足す（複数可・会話を続けるなら足さない）")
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
    done.add_argument("--closed-by", metavar="WORD", help="何を閉じて完了になったか（例 tab）を events に残す。連携層が使う")
    clean = sub.add_parser("clean", prog=f"{PROG} clean", allow_abbrev=False,
                           help="完了したタスクの worktree と取り込み済みのブランチの削除計画を示す（--yes で実行）")
    clean.add_argument("task")
    _scope_options(clean, required_text=infer)
    clean.add_argument("--yes", action="store_true", help="計画を実行する（付けなければ何も消さない）")
    clean.add_argument("--keep-branch", action="store_true", help="ブランチを消さない")
    clean.add_argument("--force", action="store_true",
                       help="未マージのコミットがある worktree も消す（未マージのブランチは残す。未コミットの変更があれば止まる）")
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
        if args.action == "clean":
            return clean(args, home, scope, environ, clock, run)
        return start(args, home, scope, environ, clock, launch, workspace, run)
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


def _describe_human(task: dict, scope: Scope) -> str:
    """task as `shown` returns it."""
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
                     + (" 稼働中" if session.get("running") else
                        " 中断（終了の記録なし" + (f"・{session['ended_at']} に確認" if session.get("ended_at") else "") + "）"
                        if session.get("interrupted") else
                        f" 終了 {session['ended_at']}（exit {session['exit']}）" if session.get("ended_at") else ""))
    if task["lead"]["running"]:
        lines.append(f"- リード稼働中（pid {task['lead']['pid']}）")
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
                               "branch_created": False, "base": bases.get(name), "state": "failed",
                               "error": "未作成"} for name in repos],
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
    task = shown(home, task)
    return output.emit(SCHEMA, {"created": created, "task": task}, as_json=args.json,
                       human=("作成した\n" if created else "既にある（変更なし）\n") + _describe_human(task, scope))


def _existing(scope: Scope, task_id: str, task_dir: Path, args, repos, branch, bases, brief) -> dict:
    """The recorded task when the request matches it; conflict (exit 4) when it does not."""
    path = task_dir / TASK_FILE
    scope.real_dir(task_dir)
    if not path.exists():
        raise CommandError("conflict", f"{task_dir} は既にあり タスクでない（task.json が無い）", hint="別のタスク ID を指定する")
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


def load_existing(scope: Scope, task_id: str) -> dict:
    task_dir = scope.task_dir(check_task_id(task_id))
    if os.path.lexists(task_dir):
        scope.real_dir(task_dir)
    path = task_dir / TASK_FILE
    if not path.exists():
        where = f"project {scope.slug}" if scope.slug else "全体"
        raise CommandError("not_found", f"{where} にタスク {task_id} が無い（{task_dir}）",
                           hint="cos task list で確かめる")
    try:
        return read_task(path)
    except (OSError, ValueError) as exc:
        raise CommandError("io", f"{path} を読めない: {exc}") from None


def show(args, home: Path, scope: Scope) -> int:
    task = shown(home, load_existing(scope, args.task))
    return output.emit(SCHEMA, {"lead_interrupted": lead_interrupted(home, task), "closed_by": closed_by(task), "task": task},
                       as_json=args.json, human=_describe_human(task, scope))


def list_tasks(args, home: Path, workspace: Path) -> int:
    if args.global_:
        slugs = [None]
    elif args.project:
        slugs = [load_project(workspace, args.project).slug]
    else:
        slugs = [project.slug for project in projects.registered(workspace)] + [None]
    found, problems = [], []
    for slug in slugs:
        entries, issues = scan(workspace, slug, home)
        problems += issues
        for entry in entries:
            if args.status and entry.get("status") != args.status:
                continue
            found.append(entry)
    lines = [f"{entry.get('project') or '全体'}/{entry['id']}: "
             + f"{entry['status']} {entry.get('title')}"
             + ("（リード中断）" if entry["lead_interrupted"] and entry["status"] in STARTABLE else "")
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


def _own_session(task: dict, environ) -> dict | None:
    """The recorded session this command runs in, when it belongs to this task."""
    if environ.get("COS_TASK") != task["id"] or (environ.get("COS_PROJECT") or None) != task.get("project"):
        return None
    return next((entry for entry in task.get("sessions", []) if entry.get("id") == environ.get("COS_SESSION")), None)


def _by(command: str, task: dict, environ) -> str:
    """The writer for events: the session that ran the command when it belongs to this task."""
    own = environ.get("COS_TASK") == task["id"] and (environ.get("COS_PROJECT") or None) == task.get("project")
    session = environ.get("COS_SESSION") if own else None
    return f"{command} ({session})" if session and state.SESSION_ID.fullmatch(session) else command


def _reports(task: dict) -> list[str]:
    """Every report recorded for the task, as written in task.json."""
    found = [task.get("report"), *(entry.get("report") for entry in task.get("sessions", [])),
             *(entry.get("report") for entry in task.get("events", []) if entry.get("kind") == "report")]
    return list(dict.fromkeys(value for value in found if isinstance(value, str)))


def next_report(scope: Scope, task: dict, session_id: str, role: str) -> Path:
    """reports/<session>-<role>-<n>.md, where this session writes next. n goes on over the role's sessions (a resumed
    lead follows the earlier one) and counts files not recorded yet, so no report is overwritten."""
    folder = scope.task_dir(task["id"]) / "reports"
    pattern = re.compile(rf"s\d+-{re.escape(role)}-(\d+)\.md\Z")
    names = [path.name for path in folder.iterdir()] if folder.is_dir() else []
    names += [value.removeprefix("reports/") for value in _reports(task)]
    numbers = [int(found[1]) for found in map(pattern.match, names) if found]
    return folder / f"{session_id}-{role}-{max(numbers, default=0) + 1}.md"


def update(args, home: Path, scope: Scope, environ, clock, here: Path) -> int:
    """`update` (status active|waiting|abandoned, note, progress, report) and `done`; the same values change nothing."""
    finishing = args.action == "done"
    closer = getattr(args, "closed_by", None)
    if closer is not None and not ROLE.fullmatch(closer):
        raise CommandError("usage", f"invalid --closed-by {closer!r}", hint="英小文字で始まる英小文字・数字・ハイフン 32 文字まで")
    progress = _progress(args.progress) if getattr(args, "progress", None) is not None else None
    target = "done" if finishing else args.status
    if not finishing and target is None and args.note is None and progress is None and args.report is None:
        raise CommandError("usage", "変える項目を指定する（--status・--note・--progress・--report）")
    task = load_existing(scope, args.task)
    report = _report_value(scope, task["id"], args.report, here) if args.report else None
    with meta_lock(home, scope, task["id"], clock):
        task = load_existing(scope, task["id"])
        current, by, forced = task.get("status"), _by(f"cos task {args.action}", task, environ), False
        noticed = mark_interrupted(home, task, clock, by)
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
        changed = noticed
        notes = task.setdefault("progress", {"done": None, "total": None, "note": None})
        if args.note is not None and args.note != notes.get("note"):
            notes["note"] = args.note
            event(task, clock, "note", by, note=args.note)
            changed = True
        if progress is not None and (notes.get("done"), notes.get("total")) != progress:
            notes["done"], notes["total"] = progress
            event(task, clock, "progress", by, done=progress[0], total=progress[1])
            changed = True
        own = _own_session(task, environ)
        worker = own is not None and own.get("role") != "lead"  # a worker's report is its session's, not the task's
        if report is not None and report != (own if worker else task).get("report"):
            if not worker:
                task["report"] = report
            if own is not None:
                own["report"] = report
            event(task, clock, "report", by, report=report,
                  **({"session": own["id"], "role": own["role"]} if own is not None else {}))
            changed = True
        if target is not None and target != current:
            task["status"] = target
            event(task, clock, "status", by, **{"from": current, "to": target}, **({"forced": True} if forced else {}),
                  **({"closed_by": closer} if closer else {}))
            changed = True
        if changed:
            save(scope, task, clock)
    following = str(next_report(scope, task, own["id"], own["role"])) if own is not None else None
    task = shown(home, task)
    return output.emit(SCHEMA, {"next_report": following, "task": task}, as_json=args.json,
                       human=("記録した\n" if changed else "変更なし\n") + _describe_human(task, scope)
                       + (f"\n- 次に書く報告: {following}" if following else ""))


# --- clean (the only command that deletes) ----------------------------------------------------------------------

def _running(home: Path, task: dict) -> list[dict]:
    """blocked_by entries for every session (lead or worker) that holds its lock now."""
    found = [{"kind": "running", "repo": None, "session": entry.get("id"), "role": entry.get("role")}
             for entry in task.get("sessions", []) if session_running(home, task, entry.get("id"))]
    if lead_state(home, task)["running"] and not any(entry["role"] == "lead" for entry in found):
        found.append({"kind": "running", "repo": None, "session": None, "role": "lead"})
    return found


def _checked(run, *args: str) -> str:
    done = _git(run, *args)
    if done.returncode:
        raise CommandError("io", f"git の確認に失敗した: {_tail(done)}")
    return done.stdout


def _common_dir(run, path: Path) -> str:
    return _checked(run, "-C", str(path), "rev-parse", "--path-format=absolute", "--git-common-dir").strip()


def _clean_target(run, scope: Scope, task: dict, entry: dict) -> tuple[Path, Path, bool]:
    """(worktree, source, exists) for a recorded worktree. conflict(4) unless the record is exactly
    tasks/<task>/worktrees/<repo> from repos/<repo>, reached through real directories, and what is there is a
    worktree of that repository: a hand-edited task.json or a symlink never makes clean delete something else."""
    repo = entry.get("repo")
    if not isinstance(repo, str) or not REPO_NAME.fullmatch(repo):
        raise CommandError("conflict", f"task.json の repo {repo!r} が不正なため何も消さない")
    path = scope.task_dir(task["id"]) / "worktrees" / repo
    if entry.get("path") != scope.rel(path) or entry.get("source") != scope.rel(scope.base / "repos" / repo):
        raise CommandError("conflict", f"task.json の worktree の場所 {entry.get('path')!r}（元 {entry.get('source')!r}）が "
                           f"{scope.rel(path)} でないため何も消さない")
    source = source_repo(run, scope, repo)
    if os.path.lexists(path.parent):
        scope.real_dir(path.parent)
    if not os.path.lexists(path):
        return path, source, False
    scope.real_dir(path)
    top = _git(run, "-C", str(path), "rev-parse", "--show-toplevel")
    if top.returncode or not _same(top.stdout.rstrip("\n"), path) \
            or not _same(_common_dir(run, path), _common_dir(run, source)):
        raise CommandError("conflict", f"{path} が {source} の worktree でないため何も消さない")
    return path, source, True


def _registered(run, source: Path) -> list[tuple[str, str | None]]:
    """(path, branch ref) of every worktree Git knows for source, the main checkout included."""
    found = []
    for line in _checked(run, "-C", str(source), "worktree", "list", "--porcelain", "-z").split("\0"):
        if line.startswith("worktree "):
            found.append((line[len("worktree "):], None))
        elif line.startswith("branch ") and found:
            found[-1] = (found[-1][0], line[len("branch "):])
    return found


def _is_dirty(run, scope: Scope, task: dict, path: Path) -> bool:
    status = ("--no-optional-locks", "-C", str(path), "status", "--porcelain", "--untracked-files=normal",
              "--ignore-submodules=none")
    if _checked(run, *status):
        return True
    # A report kept in the worktree under .gitignore is not shown by a plain status.
    kept = [scope.task_dir(task["id"]) / report for report in _reports(task)]
    return any(report.is_file() and report.is_relative_to(path) and _checked(run, *status, "--ignored", "--", str(report))
               for report in kept)


def _unmerged(run, source: Path, revisions: list[str]) -> int:
    """Commits reachable from revisions but not from the HEAD of repos/<repo>."""
    if not revisions:
        return 0
    return int(_checked(run, "-C", str(source), "rev-list", "--count", *revisions, "--not", "HEAD", "--"))


def _content_merged(run, source: Path, revisions: list[str]) -> bool:
    """Whether the HEAD of repos/<repo> already has every file each revision changed, as that revision has it: a
    squash or rebase merge left the commits unmerged by history, but their content is there. A file HEAD changed
    again later counts as not merged. Reads only (merge-tree would write objects)."""
    for revision in revisions:
        found = _git(run, "-C", str(source), "merge-base", "HEAD", revision)
        if found.returncode:  # no common history
            return False
        base = found.stdout.strip()
        changed = [name for name in _checked(run, "-C", str(source), "diff", "--name-only", "--no-renames", "-z",
                                             base, revision, "--").split("\0") if name]
        if changed and _git(run, "--literal-pathspecs", "-C", str(source), "diff", "--quiet", "--no-renames",
                            "HEAD", revision, "--", *changed).returncode:
            return False
    return True


def _rescue_name(run, source: Path, branch: str) -> str:
    """A free branch name for commits that only a detached worktree HEAD holds."""
    name, number = f"{branch}-detached", 2
    while _branch_tip(run, source, name) is not None:
        name, number = f"{branch}-detached-{number}", number + 1
    return name


def clean_plan(run, home: Path, scope: Scope, task: dict, *, keep_branch: bool, force: bool) -> dict:
    """What `clean --yes` with the same options would do now. Reads only."""
    status = task.get("status")
    worktrees, branches, blocked = [], [], []
    plan = {"task": task["id"], "project": scope.slug, "status": status, "worktrees": worktrees,
            "branches": branches, "blocked_by": blocked}
    if status == "cleaned":
        worktrees += [{"repo": entry.get("repo"), "path": entry.get("path"), "branch": entry.get("branch"),
                       "dirty": False, "unmerged_commits": 0, "content_merged": False, "action": "already_removed"}
                      for entry in task.get("worktrees", []) if entry.get("state") == "removed"]
        return plan
    if status != "done":
        blocked.append({"kind": "status", "repo": None, "status": status})
    blocked += _running(home, task)
    for entry in task.get("worktrees", []):
        if entry.get("state") not in ("present", "removed"):
            continue  # failed: never made by cos, so there is nothing of ours to delete
        path, source, exists = _clean_target(run, scope, task, entry)
        repo, ref = entry["repo"], f"refs/heads/{entry['branch']}"
        if entry["state"] == "removed" and exists:
            raise CommandError("conflict", f"{path} は削除済みの記録なのに存在するため何も消さない")
        has_branch = _git(run, "-C", str(source), "rev-parse", "--verify", "--quiet", ref).returncode == 0
        ahead = _unmerged(run, source, [ref]) if has_branch else 0
        dirty, unmerged, rescue, merged = False, ahead, None, False
        if exists:
            dirty = _is_dirty(run, scope, task, path)
            # The worktree may be on another branch or detached: its own HEAD counts too.
            head = _checked(run, "-C", str(path), "rev-parse", "--verify", "HEAD").strip()
            unmerged = _unmerged(run, source, [head, *([ref] if has_branch else [])])
            merged = bool(unmerged) and _content_merged(run, source, [head, *([ref] if has_branch else [])])
            # Commits no ref would hold once the worktree is gone get a branch, so removing it loses no commit.
            if int(_checked(run, "-C", str(source), "rev-list", "--count", head, "--not", "--branches", "--tags",
                            "--remotes", "HEAD", "--")):
                rescue = {"repo": repo, "branch": _rescue_name(run, source, entry["branch"]), "commit": head,
                          "action": "create"}
            if dirty:  # --force never discards uncommitted changes
                blocked.append({"kind": "dirty", "repo": repo})
            if unmerged and not merged and not force:
                blocked.append({"kind": "unmerged", "repo": repo})
        worktrees.append({"repo": repo, "path": entry["path"], "branch": entry["branch"], "dirty": dirty,
                          "unmerged_commits": unmerged, "content_merged": merged,
                          "action": "remove" if exists else "already_removed"})
        if has_branch:
            elsewhere = any(branch == ref and not _same(where, path) and os.path.realpath(where) != os.path.realpath(path)
                            for where, branch in _registered(run, source))
            branches.append({"repo": repo, "branch": entry["branch"],
                             "action": "keep" if keep_branch or ahead or elsewhere or not entry.get("branch_created")
                             else "delete"})
        if rescue and not blocked:
            branches.append(rescue)
    if blocked:
        branches[:] = [item for item in branches if item["action"] != "create"]
        for item in worktrees:
            item["action"] = "keep" if item["action"] == "remove" else item["action"]
        for item in branches:
            item["action"] = "keep"
    return plan


def _blocked_text(entry: dict) -> str:
    if entry["kind"] == "status":
        return f"状態が {entry['status']}（done だけ片付けられる）"
    if entry["kind"] == "running":
        return f"セッション {entry['session'] or ''} {entry['role']} が稼働中".replace("  ", " ")
    return f"{entry['repo']} に" + ("未コミットの変更がある" if entry["kind"] == "dirty" else "未マージのコミットがある")


def _clean_human(plan: dict, executed: bool) -> str:
    if plan["status"] == "cleaned" and not executed:
        return f"{plan['task']}: 片付け済み（変更なし）"
    actions = {"remove": "削除した" if executed else "削除する", "delete": "削除した" if executed else "削除する",
               "keep": "残す", "already_removed": "既に無い",
               "create": "作った（どのブランチにもないコミットの退避）" if executed else "作る（どのブランチにもないコミットの退避）"}
    lines = [f"{plan['task']}: " + ("片付けた" if executed else "片付けの計画（まだ何も消していない）")]
    for item in plan["worktrees"]:
        notes = (["未コミットの変更あり"] if item["dirty"] else []) + (
            [f"未マージのコミット {item['unmerged_commits']}"
             + ("（内容は取り込み済み）" if item.get("content_merged") else "")] if item["unmerged_commits"] else [])
        lines.append(f"- worktree {item['path']}: {actions[item['action']]}" + (f"（{'・'.join(notes)}）" if notes else ""))
    for item in plan["branches"]:
        lines.append(f"- ブランチ {item['repo']} {item['branch']}: {actions[item['action']]}"
                     + (f"（{item['error']}）" if item.get("error") else ""))
    if plan["blocked_by"]:
        lines += ["片付けられない理由:", *(f"- {_blocked_text(entry)}" for entry in plan["blocked_by"])]
    elif not executed:
        lines.append("実行するには同じ引数に --yes を付ける")
    return "\n".join(lines)


def clean(args, home: Path, scope: Scope, environ, clock, run) -> int:
    """Show the plan; with --yes remove the worktrees and the merged branches, and nothing else."""
    def load() -> dict:
        task = load_existing(scope, args.task)
        if task["id"] != args.task or task.get("project") != scope.slug:  # its locks would be another task's
            raise CommandError("conflict", f"{scope.task_dir(args.task) / TASK_FILE} の id・project が場所と合わないため何も消さない")
        return task

    def plan_of(task: dict) -> dict:
        return clean_plan(run, home, scope, task, keep_branch=args.keep_branch, force=args.force)

    task = load()
    if not args.yes or task.get("status") == "cleaned":
        plan = plan_of(task)
        return output.emit("cos.clean-plan/1", {"executed": False, **plan}, as_json=args.json,
                           human=_clean_human(plan, False))
    # The metadata lock is held to the end: a session records itself under it, so none can start in between.
    with meta_lock(home, scope, task["id"], clock):
        task = load()
        plan = plan_of(task)
        if plan["blocked_by"]:
            kinds = {entry["kind"] for entry in plan["blocked_by"]}
            only_git = kinds <= {"dirty", "unmerged"}
            hints = ((["未コミットの変更はコミットするか、要らなければ worktree で捨ててから再実行する（--force でも消さない）"]
                      if "dirty" in kinds else [])
                     + (["未マージのコミットは repos/ の HEAD へ取り込むか、--force で worktree だけ消す（未マージのブランチは残る）"]
                        if "unmerged" in kinds else []))
            raise CommandError("dirty" if only_git else "conflict",
                               "何も消していない: " + "・".join(_blocked_text(entry) for entry in plan["blocked_by"]),
                               hint="。".join(hints) if only_git else None,
                               extra={"plan": plan})
        by = _by("cos task clean", task, environ)
        mark_interrupted(home, task, clock, by)
        entries = {entry["repo"]: entry for entry in task.get("worktrees", [])}
        for item in plan["branches"]:
            if item["action"] == "create":
                done = _git(run, "-C", str(scope.base / "repos" / item["repo"]), "branch", "--no-track", "--",
                            item["branch"], item["commit"])
                if done.returncode:
                    raise CommandError("io", f"コミットを退避するブランチ {item['branch']} を作れないため何も消していない: {_tail(done)}")
                event(task, clock, "branch", by, repo=item["repo"], branch=item["branch"], state="created")
        for item in plan["worktrees"]:
            entry, path, source = entries[item["repo"]], scope.abs(item["path"]), scope.base / "repos" / item["repo"]
            if any(os.path.realpath(where) == os.path.realpath(path) for where, _ in _registered(run, source)):
                # Never --force: a worktree that became dirty after the plan makes Git refuse, and nothing is lost.
                done = _git(run, "-C", str(source), "worktree", "remove", str(path))
                if done.returncode:
                    raise CommandError("io", f"{item['path']} を消せない: {_tail(done)}", extra={"task": task},
                                       hint="消し終えた分は task.json に記録済み。原因を直して再実行すると残りを消す")
            if entry["state"] != "removed":
                entry["state"] = "removed"
                event(task, clock, "worktree", by, repo=item["repo"], state="removed")
                save(scope, task, clock)
        for item in plan["branches"]:
            if item["action"] == "delete":
                source = scope.base / "repos" / item["repo"]
                done = _git(run, "-C", str(source), "branch", "-d", "--", item["branch"])
                if done.returncode:  # e.g. its upstream is behind: Git keeps it, and so do we
                    item.update(action="keep", error=_tail(done))
                else:
                    event(task, clock, "branch", by, repo=item["repo"], branch=item["branch"], state="deleted")
        event(task, clock, "status", by, **{"from": task["status"], "to": "cleaned"})
        task["status"] = plan["status"] = "cleaned"
        save(scope, task, clock)
    return output.emit("cos.clean-plan/1", {"executed": True, **plan}, as_json=args.json, human=_clean_human(plan, True))


# --- start / resume (task sessions) -----------------------------------------------------------------------------

REPORT_USAGE = ("結果は {report} に書き、cos task update {waiting}--report {report} で記録する"
                "（書き直さず、2 回目からは末尾の番号を 1 つずつ増やす）。")
PROGRESS_USAGE = "進んだら cos task update --progress 2/5 --note \"…\"、"
# waiting means that the lead waits for the orchestrator, so only the lead is told about it.
LEAD_USAGE = PROGRESS_USAGE + "判断待ちなら cos task update --status waiting --note \"…\"。"
RESUMED_REPORT = "次の報告は {report}（cos task update {waiting}--report で記録）。"
WORKER_WAITING = "判断に困ったら報告に書いて記録し、cos task update --note \"判断待ち: …\" を実行して止まる。"


def _workdir(scope: Scope, task: dict, recreate: list[dict] = ()) -> Path:
    """The one present worktree (recreate: those about to be made); the task folder when there are none or several."""
    present = [scope.abs(entry["path"]) for entry in task.get("worktrees", []) if entry.get("state") == "present"]
    return present[0] if len(present) == 1 and (recreate or present[0].is_dir()) else scope.task_dir(task["id"])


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


def _same_assignment(role: str, other: str | None) -> bool:
    """The same worker role, numbered ones included (impl, impl-2, …): a retry may carry its assignment over."""
    base = lambda name: re.sub(r"-\d+$", "", name or "")
    return other != "lead" and base(role) == base(other)


def worker_assignment(scope: Scope, task: dict, role: str, extra: str | None, *, previous: dict | None,
                      retry_of: str | None, continued: bool) -> tuple[str | None, dict]:
    """(what this worker session is asked, to save as its briefs/ file; facts for its prompt).

    A worker keeps its own assignment across sessions: a resume (same role) or a retry (--retry-of a session of the
    same worker role, numbered ones included) without a new --prompt-file goes on with the saved brief of the session
    it follows. A new --prompt-file comes first: on a resume it is added to that brief, on a retry it replaces it (the
    earlier one is named by path). A retry of the lead or of another role carries nothing over."""
    source = previous if previous is not None else next(
        (entry for entry in task.get("sessions", []) if retry_of and entry.get("id") == retry_of), None)
    own = source is not None and (previous is not None or _same_assignment(role, source.get("role")))
    earlier_path = (source or {}).get("brief") if own else None
    earlier = _read_text(scope.task_dir(task["id"]) / earlier_path) if earlier_path else None
    facts = {"source": source, "earlier_path": earlier_path if earlier is not None else None,
             "inherited": False, "new": None, "added": False, "given": extra}
    if extra is None:
        facts["inherited"] = earlier is not None
        return earlier, facts
    # What a continued conversation is told: everything it has not seen yet.
    facts["new"] = extra if continued else None
    if previous is not None and earlier is not None:  # a resume with more to do: the brief keeps both
        facts["added"] = True
        return earlier.rstrip() + "\n\n## 追加の依頼\n\n" + extra, facts
    return extra, facts


def _first_line(text: str | None, limit: int = 200) -> str | None:
    line = next((part.strip() for part in (text or "").splitlines() if part.strip()), None)
    return line if line is None or len(line) <= limit else line[:limit] + "…"


def _worker_prompt(scope: Scope, task: dict, role: str, workdir: Path, brief: str | None, facts: dict, *,
                   parent: str | None, task_rules: list[str], previous: dict | None, continued: bool,
                   remade: list[str], reporting: str, resumed_report: str, session_id: str) -> str:
    """A worker's first prompt: its own assignment, where to work, and where and how to report.

    A new worker gets its assignment in full. A resume or retry names the saved assignment by path and gives in full
    only a new --prompt-file; a continued conversation gets only what changed."""
    task_dir = scope.task_dir(task["id"])
    where = f"プロジェクト {scope.project.name}（{scope.slug}）" if scope.project else "全体"
    brief_path = task_dir / "briefs" / f"{session_id}-{role}.md"
    if continued:
        lines = [f"cos task resume でこの会話を再開した（前のセッション {previous['id']}）。", *remade, resumed_report]
        if facts["new"]:  # added to its assignment, or its first assignment
            title = f"追加の依頼（{brief_path} の末尾）" if facts["added"] else f"担当の依頼（{brief_path}）"
            lines += ["", f"{title}:", facts["new"].rstrip()]
        return "\n".join(lines)
    source = facts["source"]
    again = previous is not None or source is not None
    lines = [f"このセッションは {where} のタスク {task['id']} のワーカー（{role}）。担当の依頼だけを行う。"
             + (f"起動元は {parent}。" if parent else ""),
             f"作業フォルダは {workdir}。", (resumed_report if again else reporting) + WORKER_WAITING]
    if task_rules:
        lines.append(f"タスクのセッションの決まりとして {'・'.join(task_rules)} を読んで従う。")
    if previous is not None:
        lines.append(f"{previous['id']} の再開（会話は引き継いでいない）。"
                     + (f"前の報告: {task_dir / previous['report']}" if previous.get("report") else ""))
        lines += remade
    elif source is not None:
        lines.append(f"{source['id']} の再試行。")
    if brief is None:
        lines += ["", "担当の依頼は渡されていない。起動元に確かめる。"]
    elif not again:
        _quoted(lines, "担当の依頼", brief_path, brief)
    elif facts["given"] is not None:  # a new --prompt-file: in full; the earlier assignment by path
        if facts["earlier_path"]:
            lines.append(f"これまでの担当の依頼: {task_dir / facts['earlier_path']}")
        _quoted(lines, "新しい依頼" if facts["earlier_path"] else "担当の依頼", brief_path, facts["given"])
    else:  # the saved assignment, by path only
        lines.append(f"担当の依頼は {task_dir / facts['earlier_path']} にある（読んでから進める）。")
    return "\n".join(lines)


def session_prompt(scope: Scope, task: dict, role: str, workdir: Path, extra: str | None, *, workspace: Path,
                   parent: str | None, task_rules: list[str], previous: dict | None = None,
                   continued: bool = False, recreate: list[dict] = (), session_id: str,
                   worker: tuple[str | None, dict] | None = None) -> str:
    """The first prompt. continued: a resumed conversation, which already has the task, so only what changed.
    worker: worker_assignment() for a role other than lead."""
    task_dir = scope.task_dir(task["id"])
    reporting = REPORT_USAGE.format(report=next_report(scope, task, session_id, role),
                                    waiting="--status waiting " if role == "lead" else "")
    where = f"プロジェクト {scope.project.name}（{scope.slug}）" if scope.project else "全体"
    note = (task.get("progress") or {}).get("note")
    remade = [f"片付け済みだった worktree を作り直した（{item['repo']}: {scope.abs(item['path'])}・ブランチ {item['branch']}・"
              + ("残っていたブランチ" if item["from"] == "branch" else "repos/ の今の HEAD から") + "）。" for item in recreate]
    waiting = "--status waiting " if role == "lead" else ""
    resumed_report = RESUMED_REPORT.format(report=next_report(scope, task, session_id, role), waiting=waiting)
    if role != "lead":
        brief, facts = worker
        return _worker_prompt(scope, task, role, workdir, brief, facts, parent=parent, task_rules=task_rules,
                              previous=previous, continued=continued, remade=remade, reporting=reporting,
                              resumed_report=resumed_report, session_id=session_id)
    if continued:  # it has its task, rules and earlier notes already: only what changed
        lines = [f"cos task resume でこの会話を再開した（前のセッション {previous['id']}）。", *remade, resumed_report]
        if extra:
            lines += ["", "新しい依頼:", extra.rstrip()]
        return "\n".join(lines)
    brief_path = task_dir / "brief.md"
    if previous is not None:  # a new conversation goes on: where things are, not their text or fixed usage again
        lines = [f"このセッションは {where} のタスク {task['id']}（{task.get('title')}）の {role}。"
                 f"{previous['id']} の再開（会話は引き継いでいない）。",
                 f"作業フォルダは {workdir}。タスクフォルダは {task_dir}。"]
        trees = [f"- {entry['repo']}: {scope.abs(entry['path'])}（ブランチ {entry['branch']}）"
                 for entry in task.get("worktrees", []) if entry.get("state") == "present"]
        if len(trees) > 1:
            lines += ["worktree:", *trees]
        lines += [*remade, resumed_report]
        if task_rules:
            lines.append(f"タスクのセッションの決まりとして {'・'.join(task_rules)} を読んで従う。")
        if brief_path.is_file():
            lines.append(f"依頼: {brief_path}")
        asked = list(dict.fromkeys(entry["brief"] for entry in task.get("sessions", [])
                                   if entry.get("role") == "lead" and entry.get("brief")
                                   and (task_dir / entry["brief"]).is_file()))
        if asked:
            lines += ["以前のリードへの追加の依頼:", *(f"- {task_dir / name}" for name in asked)]
        last = previous.get("report") or task.get("report")
        if last and (task_dir / last).is_file():
            lines.append(f"前の報告: {task_dir / last}")
        line = _first_line(note)
        if line:
            lines.append(f"進捗のメモ: {line}")
        if extra:
            lines += ["", "新しい依頼:", extra.rstrip()]
        return "\n".join(lines)
    lines = [f"このセッションは {where} のタスク {task['id']}（{task.get('title')}）の {role}。"
             + (f"起動元のセッションは {parent}。" if parent else ""),
             f"作業フォルダは {workdir}。タスクフォルダは {task_dir}（task.json は cos が書くので直接編集しない）。"]
    trees = [f"- {entry['repo']}: {scope.abs(entry['path'])}（ブランチ {entry['branch']}）"
             for entry in task.get("worktrees", []) if entry.get("state") == "present"]
    if trees:
        lines += ["worktree:", *trees]
    lines.append(reporting)
    lines.append(rules_line(workspace, scope))
    if task_rules:
        lines.append(f"タスクのセッションの決まりとして {'・'.join(task_rules)} を読んで従う。")
    lines.append(LEAD_USAGE)
    text = _read_text(brief_path)
    if text is not None:
        _quoted(lines, "依頼", brief_path, text)
    if extra:
        lines += ["", extra.rstrip()]
    return "\n".join(lines)


def _recreate_plan(run, scope: Scope, task: dict) -> list[dict]:
    """The worktrees `clean` removed, as resume will make them again at the same place: on their branch when it is
    still there, else on a new branch of the same name from the HEAD of repos/<repo>. Reads only; conflict(4) when
    one cannot be made."""
    found = []
    for entry in task.get("worktrees", []):
        if entry.get("state") != "removed":
            continue
        path, source, exists = _clean_target(run, scope, task, entry)
        if exists:
            raise CommandError("conflict", f"{path} が既にあるため worktree を作り直せない")
        kept = _git(run, "-C", str(source), "rev-parse", "--verify", "--quiet",
                    f"refs/heads/{entry['branch']}").returncode == 0
        if kept and _checked_out(run, source, entry["branch"]):
            raise CommandError("conflict", f"ブランチ {entry['branch']} が他で checkout されているため worktree を作り直せない")
        found.append({"repo": entry["repo"], "path": entry["path"], "branch": entry["branch"],
                      "from": "branch" if kept else "HEAD",
                      "base": entry.get("base") if kept else resolve_base(run, source, "HEAD")})
    return found


def _undo_recreate(run, scope: Scope, made: list[dict]) -> None:
    """Take back worktrees (and branches) this very command made, newest first; also one that Git left half made."""
    for item in reversed(made):
        source = str(scope.base / "repos" / item["repo"])
        _git(run, "-C", source, "worktree", "remove", "--force", "--force", str(scope.abs(item["path"])))
        if item["from"] == "HEAD" and _branch_tip(run, Path(source), item["branch"]) == item["base"]:
            _git(run, "-C", source, "branch", "-D", "--", item["branch"])


def _recreate(run, scope: Scope, plan: list[dict]) -> None:
    """Make every planned worktree, or none."""
    made: list[dict] = []
    try:
        for item in plan:
            path = scope.abs(item["path"])
            scope.real_dir(path.parent, create=True)
            source = str(scope.base / "repos" / item["repo"])
            target = [str(path), item["branch"]] if item["from"] == "branch" else \
                ["-b", item["branch"], str(path), item["base"]]
            if os.path.lexists(path):
                raise CommandError("conflict", f"{path} が既にあるため worktree を作り直せない")
            made.append(item)  # before the add: it can fail (a post-checkout hook) with the worktree in place
            done = _git(run, "-C", source, "worktree", "add", *target)
            if done.returncode:
                raise CommandError("io", f"{item['path']} に worktree を作り直せない: {_tail(done)}")
    except BaseException:
        _undo_recreate(run, scope, made)
        raise


def _as_recreated(task: dict, plan: list[dict]) -> dict:
    """task with the planned worktrees recorded as present."""
    by_repo = {item["repo"]: item for item in plan}
    return {**task, "worktrees": [
        {**entry, "state": "present", "error": None, "base": by_repo[entry["repo"]]["base"],
         "branch_created": entry.get("branch_created", False) or by_repo[entry["repo"]]["from"] == "HEAD"}
        if entry.get("state") == "removed" and entry.get("repo") in by_repo else entry
        for entry in task.get("worktrees", [])]}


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


def start(args, home: Path, scope: Scope, environ, clock, launch, workspace: Path, run) -> int:
    resuming = args.action == "resume"
    allowed = REOPENABLE if resuming else STARTABLE
    command_name = f"cos task {args.action}"
    if not ROLE.fullmatch(args.role or ""):
        raise CommandError("usage", f"invalid role {args.role!r}", hint="英小文字で始まる英小文字・数字・ハイフン 32 文字まで")
    task = load_existing(scope, args.task)
    if task.get("status") not in allowed:
        raise CommandError("conflict", f"タスク {task['id']} は {task.get('status')} のため起動しない",
                           hint="cos task resume で active に戻して再開できる" if task.get("status") in REOPENABLE else None)
    _check_session(task, args.parent, "--parent")
    _check_session(task, args.retry_of, "--retry-of")
    extra = None
    if args.prompt_file:
        try:
            extra = Path(args.prompt_file).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise CommandError("usage", f"--prompt-file を読めない: {exc}") from None
    try:
        guides = output.read_texts(args.guide_file)
    except (OSError, UnicodeDecodeError) as exc:
        raise CommandError("usage", f"--guide-file を読めない: {exc}") from None
    try:
        on_new = output.read_texts(getattr(args, "guide_file_on_new", None))
    except (OSError, UnicodeDecodeError) as exc:
        raise CommandError("usage", f"--guide-file-on-new を読めない: {exc}") from None
    previous = None
    if resuming:
        previous = next((entry for entry in reversed(task.get("sessions", [])) if entry.get("role") == args.role), None)
    choice = choose_agent(home, scope, args, previous)
    agent = choice["agent"]
    recreate = _recreate_plan(run, scope, task) if resuming else []
    planned = _as_recreated(task, recreate)
    workdir = _workdir(scope, planned, recreate)
    excluded = rules.excluded(workspace, workdir)
    task_rules = rules.task_rules(workspace, scope.base if scope.project else None)
    continued = not getattr(args, "new", False) and conversations.can_continue(previous, agent)
    warnings = []
    if continued and conversations.exists(agent, previous["conversation_id"], environ, workdir) is False:
        continued = False  # e.g. the CLI was closed before it saved anything: start a new conversation instead
        warnings.append({"code": "conversation_missing", "agent": agent, "session": previous["id"],
                         "conversation_id": previous["conversation_id"],
                         "hint": "記録した会話が見つからないため新しい会話で起動する"})
        print(f"{PROG}: 注意: {previous['id']} の会話 {previous['conversation_id']} が見つからないため 新しい会話で起動する",
              file=sys.stderr)
    conversation, source = conversations.identify(agent, previous if continued else None)
    worker = None if args.role == "lead" else worker_assignment(
        scope, task, args.role, extra, previous=previous, retry_of=args.retry_of, continued=continued)
    saved = extra if worker is None else worker[0]  # what this session was asked, kept in briefs/

    def launch_plan(session_id: str) -> tuple:
        """(prompt, argv plan) for this session ID; the prompt names the report the session writes next."""
        prompt = session_prompt(scope, planned, args.role, workdir, extra, workspace=workspace, parent=args.parent,
                                task_rules=task_rules, previous=previous, continued=continued, recreate=recreate,
                                session_id=session_id, worker=worker)
        # --guide-file-on-new: only when this launch starts a new conversation (decided here, at each launch).
        prompt = "\n\n".join([prompt, *(text.rstrip() for text in [*guides, *(() if continued else on_new)])])
        try:
            return prompt, agents.session_argv(agent, choice["model"], choice["effort"], prompt, exclude=excluded,
                                            pi_extension=rules.PI_EXTENSION, conversation=conversation, resume=continued)
        except agents.UnsupportedAgent as exc:
            raise CommandError("unsupported_agent", str(exc)) from None

    prompt, plan = launch_plan(next_session_id(task))
    lead = args.role == "lead"
    warnings += hook_warnings(agent, environ)

    def session_env(session_id: str) -> dict:
        return {"COS_TASK": task["id"], "COS_PROJECT": scope.slug or "", "COS_SESSION": session_id,
                "COS_ROLE": args.role, **plan.env}

    def session(session_id: str) -> dict:
        return {"id": session_id, "role": args.role, "parent": args.parent,
                "agent": agent, "model": choice["model"], "cwd": scope.rel(workdir),
                "started_at": now_text(clock), "ended_at": None, "exit": None, "retry_of": args.retry_of,
                "conversation_id": conversation, "conversation_source": source, "report": None,
                "brief": f"briefs/{session_id}-{args.role}.md" if saved is not None else None,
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
                  "resume": ({"from": previous["id"] if previous else None, "conversation": continued,
                              "status": task["status"], "worktrees": recreate}
                             if resuming else None),
                  "warnings": warnings, "supported_agents": list(agents.REGISTRY)}
        human = f"cd {shlex.quote(str(workdir))}\n" + " ".join(
            f"{key}={shlex.quote(value)}" for key, value in session_env(session_id).items()) + f" {shlex.join(plan.argv)}"
        return output.emit("cos.launch-plan/1", result, as_json=args.json, human=human)

    held: list[state.ScopeLock] = []
    made: list[dict] = []  # worktrees made again but not recorded yet
    try:
        if lead:
            lead_lock = state.ScopeLock(home, scope="task", project=scope.slug, task=task["id"], agent=agent,
                                        mode="lead", now=clock(), timeout=LOCK_WAIT)
            _acquire(lead_lock, "二重起動のため何も起動・記録していない", "稼働中のリードのタブ・端末を使う")
            held.append(lead_lock)
        with meta_lock(home, scope, task["id"], clock):
            task = load_existing(scope, task["id"])
            if task.get("status") not in allowed:
                raise CommandError("conflict", f"タスク {args.task} は起動できる状態でなくなった")
            _check_session(task, args.parent, "--parent")
            _check_session(task, args.retry_of, "--retry-of")
            record = session(next_session_id(task))
            planned = _as_recreated(task, recreate)
            prompt, plan = launch_plan(record["id"])  # again: other sessions may have been recorded since
            session_lock = state.ScopeLock(home, scope="session", project=scope.slug, task=task["id"],
                                           session=record["id"], agent=agent, mode="session", now=clock())
            _acquire(session_lock, "同じ ID のセッションが稼働中のため何も起動・記録していない")
            held.append(session_lock)
            mark_interrupted(home, task, clock, command_name)
            task_dir = scope.task_dir(task["id"])
            scope.real_dir(task_dir / "reports", create=True)
            if saved is not None:  # what this session was asked, beside the task's brief.md
                scope.real_dir(task_dir / "briefs", create=True)
                state.write_bytes_atomic(task_dir / record["brief"], saved.encode("utf-8"), 0o644)
            if resuming and _recreate_plan(run, scope, task) != recreate:
                raise CommandError("conflict", f"タスク {task['id']} の worktree の状態が変わった", hint="再実行する")
            _recreate(run, scope, recreate)
            made = recreate
            task = _as_recreated(task, recreate)
            for item in recreate:
                event(task, clock, "worktree", command_name, repo=item["repo"], state="present", **{"from": item["from"]})
            task.setdefault("sessions", []).append(record)
            # A failed launch puts the status back; after cleaned that is done, as the worktrees are there again.
            previous_status = "done" if task["status"] == "cleaned" and recreate else task["status"]
            if task["status"] != "active":
                event(task, clock, "status", command_name, **{"from": task["status"], "to": "active"})
                task["status"] = "active"
            event(task, clock, "session", command_name, session=record["id"], role=args.role,
                  **({"resumed": previous["id"], "conversation": continued} if resuming and previous else {}))
            save(scope, task, clock)
            made = []
            shared_cwd = _same_cwd_running(home, task, record["cwd"], record["id"])
        since = clock()
        try:
            code, note = launch(plan.argv, cwd=workdir, env={**environ, **session_env(record["id"])}).returncode, None
        except OSError as exc:
            code, note = None, str(exc)
        until = clock()
        with meta_lock(home, scope, task["id"], clock):
            task = load_existing(scope, task["id"])
            if note is None:
                matched = None
                if agent == "codex" and not continued and not shared_cwd \
                        and not _same_cwd_running(home, task, record["cwd"], record["id"]):
                    taken = {entry.get("conversation_id") for entry in task.get("sessions", [])}
                    matched = conversations.match_codex(environ, workdir, since, until, taken)
                for entry in task.get("sessions", []):
                    if entry["id"] == record["id"]:
                        entry.update(ended_at=now_text(clock), exit=code)
                        entry.pop("interrupted", None)
                        if matched:
                            entry.update(conversation_id=matched, conversation_source="matched")
                event(task, clock, "session-end", command_name, session=record["id"], exit=code)
            else:  # nothing ran: drop the session and put the status back; only the event log keeps the attempt
                task["sessions"] = [entry for entry in task.get("sessions", []) if entry["id"] != record["id"]]
                if task["status"] != previous_status:
                    task["status"] = previous_status
                if record["brief"]:
                    (scope.task_dir(task["id"]) / record["brief"]).unlink(missing_ok=True)
                event(task, clock, "launch-failed", command_name, session=record["id"], status=previous_status,
                      error=note)
            save(scope, task, clock)
    finally:
        _undo_recreate(run, scope, made)
        for lock in reversed(held):
            lock.__exit__(None, None, None)
    if note:  # the CLI could not be started (not installed, not executable): a runtime failure
        raise CommandError("io", f"{plan.argv[0]} を起動できない: {note}")
    if code:
        raise CommandError("io", f"{plan.argv[0]} が終了コード {code} で終わった（記録済み: {record['id']}）")
    return output.emit(SCHEMA, {"task": shown(home, task), "warnings": warnings},
                       as_json=args.json,
                       human=f"{task['id']} の {record['id']} が終了した")
