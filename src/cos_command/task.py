"""`cos task new | list | show | start`: task records (tasks/<task>/task.json) and their Git worktrees.

A project task lives in ~/COS/projects/<slug>/tasks/<task>/, a global one in ~/COS/tasks/<task>/ (no worktrees).
task.json is written only by cos, always through a temporary file and a rename, under the task's metadata lock
(COS_HOME/state/locks/task-<slug>--<task>.meta.lock). Worktrees are made with `git worktree add` from
<workspace>/repos/<repo> only, at tasks/<task>/repos/<repo> on branch task/<task>; the source checkout is never
switched. `start --role lead` holds task-<slug>--<task>.lock while the lead runs, so a task has one lead at a time.
Paths in task.json are relative to the project (or global) workspace, so the workspace can move.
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
from typing import Callable, Mapping

from cos_orchestrator import config as agent_config
from cos_orchestrator import projects

from . import agents, output, state
from .output import CommandError

PROG = "cos task"
SCHEMA = "cos.task/1"
TASK_FILE = "task.json"
STATUSES = ("planned", "active", "waiting", "done", "abandoned", "cleaned")
STARTABLE = frozenset({"planned", "active", "waiting"})
ROLE = re.compile(r"[a-z][a-z0-9-]{0,31}\Z")
ROLES = ("lead",)  # other roles are not implemented yet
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
                         help="tasks/<task>/task.json と worktree（tasks/<task>/repos/<repo>・ブランチ task/<task>）を作る")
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
    show = sub.add_parser("show", prog=f"{PROG} show", allow_abbrev=False, help="1 件の詳細")
    show.add_argument("task")
    _scope_options(show, required_text=infer)
    start = sub.add_parser("start", prog=f"{PROG} start", allow_abbrev=False,
                           help="タスクのセッションを現在の端末で起動する（作業フォルダへの移動・最初の指示・ロック・記録）")
    start.add_argument("task")
    _scope_options(start, required_text=infer)
    start.add_argument("--role", default="lead", help="役割（いまは lead のみ）")
    start.add_argument("--agent")
    start.add_argument("--model")
    start.add_argument("--effort")
    start.add_argument("--prompt-file", metavar="FILE", help="最初の指示に足す内容")
    start.add_argument("--print", action="store_true", help="起動せず起動計画を表示する（何も書かない）")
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
        scope = resolve_scope(args, home, workspace, here)
        if args.action == "new":
            return new(args, home, scope, clock, run)
        if args.action == "show":
            return show(args, home, scope)
        return start(args, home, scope, environ, clock, launch)
    except OSError as exc:  # anything not converted where it happened still keeps the JSON contract
        return output.fail(CommandError("io", str(exc)), as_json=as_json, prog=PROG)
    except CommandError as exc:
        return output.fail(exc, as_json=as_json, prog=PROG)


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
                     + (f" 終了 {session['ended_at']}（exit {session['exit']}）" if session.get("ended_at") else ""))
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
                               "path": scope.rel(task_dir / "repos" / name), "branch": branch,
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
    # lead is computed here (never stored in task.json); lead_running repeats lead.running at the top level.
    return output.emit(SCHEMA, {"lead_running": lead["running"], "task": {**task, "lead": lead}},
                       as_json=args.json, human=_describe_human(task, scope, lead))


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


# --- start (lead) ----------------------------------------------------------------------------------------------

def _workdir(scope: Scope, task: dict) -> Path:
    """The one present worktree; the task folder when there are none or several."""
    present = [scope.abs(entry["path"]) for entry in task.get("worktrees", []) if entry.get("state") == "present"]
    return present[0] if len(present) == 1 and present[0].is_dir() else scope.task_dir(task["id"])


def lead_prompt(scope: Scope, task: dict, role: str, workdir: Path, extra: str | None) -> str:
    task_dir = scope.task_dir(task["id"])
    where = f"プロジェクト {scope.project.name}（{scope.slug}）" if scope.project else "全体"
    lines = [f"このセッションは {where} のタスク {task['id']}（{task.get('title')}）の {role}。",
             f"作業フォルダは {workdir}。タスクフォルダは {task_dir}（task.json は cos が書くので直接編集しない）。"]
    trees = [f"- {entry['repo']}: {scope.abs(entry['path'])}（ブランチ {entry['branch']}）"
             for entry in task.get("worktrees", []) if entry.get("state") == "present"]
    if trees:
        lines += ["worktree:", *trees]
    lines.append(f"結果は {task_dir / (task.get('report') or 'report.md')} に書く。")
    brief_path = task_dir / "brief.md"
    if brief_path.is_file():
        try:
            text = brief_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            text = None
        if text is not None:
            lines += ["", f"依頼（{brief_path}）:", text[:MAX_BRIEF_CHARS].rstrip()]
            if len(text) > MAX_BRIEF_CHARS:
                lines.append(f"（以下省略。全文は {brief_path}）")
    if extra:
        lines += ["", extra.rstrip()]
    return "\n".join(lines)


def choose_agent(home: Path, scope: Scope, args) -> dict:
    """--agent > [projects.<slug>] agent > [default] agent; model and effort: flags > [agents.<agent>]."""
    try:
        cfg = agent_config.load(home / "config.toml")
    except ValueError as exc:
        raise CommandError("usage", str(exc)) from None
    agent = (args.agent or cfg["projects"].get(scope.slug or "", {}).get("agent") or cfg["default"].get("agent"))
    if not agent:
        raise CommandError("usage", agent_config.NO_AGENT)
    settings = cfg["agents"].get(agent, {})
    try:
        agents.spec(agent)
    except agents.UnsupportedAgent as exc:
        raise CommandError("unsupported_agent", str(exc)) from None
    return {"agent": agent, "model": args.model or settings.get("model"), "effort": args.effort or settings.get("effort")}


def start(args, home: Path, scope: Scope, environ, clock, launch) -> int:
    if not ROLE.fullmatch(args.role or ""):
        raise CommandError("usage", f"invalid role {args.role!r}", hint="英小文字で始まる英小文字・数字・ハイフン 32 文字まで")
    if args.role not in ROLES:
        raise CommandError("usage", f"役割 {args.role!r} の起動はまだ実装していない（いまは lead のみ）")
    task_dir, task = load_existing(scope, args.task)
    if task is None:
        raise CommandError("conflict", f"{task_dir} は task.json の無い旧タスク", hint="cos task new で作ったタスクだけ起動できる")
    if task.get("status") not in STARTABLE:
        raise CommandError("conflict", f"タスク {task['id']} は {task.get('status')} のため起動しない")
    extra = None
    if args.prompt_file:
        try:
            extra = Path(args.prompt_file).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise CommandError("usage", f"--prompt-file を読めない: {exc}") from None
    choice = choose_agent(home, scope, args)
    workdir = _workdir(scope, task)
    prompt = lead_prompt(scope, task, args.role, workdir, extra)
    try:
        command = agents.interactive_argv(choice["agent"], choice["model"], choice["effort"], prompt)
    except agents.UnsupportedAgent as exc:
        raise CommandError("unsupported_agent", str(exc)) from None
    lock_name = state.lock_path(home, scope="task", project=scope.slug, task=task["id"]).name

    def session(current: dict) -> dict:
        return {"id": f"s{len(current.get('sessions', [])) + 1}", "role": args.role, "parent": None,
                "agent": choice["agent"], "model": choice["model"], "cwd": scope.rel(workdir),
                "started_at": now_text(clock), "ended_at": None, "exit": None, "retry_of": None,
                "conversation_id": None, "host_env": {key: environ[key] for key in HOST_ENV if environ.get(key)}}

    if args.print:  # changes nothing: no lock, no record
        plan = {"argv": command, "cwd": str(workdir), "env": {}, "prompt": prompt, "lock": lock_name,
                "record": session(task), "task": task["id"], "project": scope.slug}
        human = f"cd {shlex.quote(str(workdir))}\n{shlex.join(command)}"
        return output.emit("cos.launch-plan/1", plan, as_json=args.json, human=human)

    lead = state.ScopeLock(home, scope="task", project=scope.slug, task=task["id"], agent=choice["agent"],
                           mode="lead", now=clock(), timeout=LOCK_WAIT)
    try:
        lead.__enter__()
    except state.ScopeLocked as exc:
        raise CommandError("locked", f"{exc}; 二重起動のため何も起動・記録していない",
                           hint="稼働中のリードのタブ・端末を使う") from None
    except PermissionError as exc:
        raise CommandError("usage", str(exc)) from None
    except OSError as exc:
        raise CommandError("io", f"リードのロックを取れない: {exc}") from None
    try:
        with meta_lock(home, scope, task["id"], clock):
            _, task = load_existing(scope, task["id"])
            if task is None or task.get("status") not in STARTABLE:
                raise CommandError("conflict", f"タスク {args.task} は起動できる状態でなくなった")
            record = session(task)
            task.setdefault("sessions", []).append(record)
            previous = task["status"]
            if task["status"] != "active":
                event(task, clock, "status", "cos task start", **{"from": task["status"], "to": "active"})
                task["status"] = "active"
            event(task, clock, "session", "cos task start", session=record["id"], role=args.role)
            save(scope, task, clock)
        try:
            code, note = launch(command, cwd=workdir).returncode, None
        except OSError as exc:
            code, note = None, str(exc)
        with meta_lock(home, scope, task["id"], clock):
            _, task = load_existing(scope, task["id"])
            if note is None:
                for entry in task.get("sessions", []):
                    if entry["id"] == record["id"]:
                        entry.update(ended_at=now_text(clock), exit=code)
                event(task, clock, "session-end", "cos task start", session=record["id"], exit=code)
            else:  # nothing ran: drop the session and put the status back; only the event log keeps the attempt
                task["sessions"] = [entry for entry in task.get("sessions", []) if entry["id"] != record["id"]]
                if task["status"] != previous:
                    task["status"] = previous
                event(task, clock, "launch-failed", "cos task start", session=record["id"], status=previous,
                      error=note)
            save(scope, task, clock)
    finally:
        lead.__exit__(None, None, None)
    if note:  # the CLI could not be started (not installed, not executable): a runtime failure
        raise CommandError("io", f"{command[0]} を起動できない: {note}")
    if code:
        raise CommandError("io", f"{command[0]} が終了コード {code} で終わった（記録済み: {record['id']}）")
    return output.emit(SCHEMA, {"lead_running": False, "task": task}, as_json=args.json,
                       human=f"{task['id']} の {record['id']} が終了した")
