"""`cos project new | list | show`: the project workspace ~/COS/projects/<slug>/ and its registration.

`new` creates what is missing (workspace, repos/, tasks/, project.md, product-rule links, the user's AGENTS.md)
and never rewrites an existing project.md. memory.toml is only appended to with --memory, after a backup.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import tomllib
from typing import Callable, Mapping

from cos_orchestrator import config as agent_config
from cos_orchestrator import projects

from . import output, state, task as tasks
from .output import CommandError

PROG = "cos project"
REPO_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}\Z")


def parser() -> output.Parser:
    top = output.Parser(prog=PROG, allow_abbrev=False,
                        description="プロジェクトの作業場所（~/COS/projects/<slug>/）の作成と確認")
    sub = top.add_subparsers(dest="action", required=True, parser_class=output.Parser)
    new = sub.add_parser("new", prog=f"{PROG} new", allow_abbrev=False,
                         help="作業場所・project.md・repos/・tasks/ を作る（既存の project.md は上書きしない）")
    new.add_argument("slug")
    new.add_argument("--name", help="表示名（project.md の見出し）。既定は slug")
    source = new.add_mutually_exclusive_group()
    source.add_argument("--root", help="プロジェクトのルート（絶対パスまたは ~/…）")
    source.add_argument("--clone", metavar="URL", help="repos/<名前> へ clone し そこをルートにする")
    new.add_argument("--memory", action="store_true",
                     help="memory.toml へ [[projects]] を追記する（既に登録済みなら何もしない・追記前に backups/ へ控える）")
    new.add_argument("--json", action="store_true")
    listing = sub.add_parser("list", prog=f"{PROG} list", allow_abbrev=False, help="登録済みプロジェクトの一覧")
    listing.add_argument("--json", action="store_true")
    show = sub.add_parser("show", prog=f"{PROG} show", allow_abbrev=False, help="1 件の登録内容と稼働状況")
    show.add_argument("slug")
    show.add_argument("--json", action="store_true")
    return top


def main(argv: list[str] | None = None, *, env: Mapping[str, str] | None = None,
         clock: Callable[[], datetime] | None = None, run: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> int:
    environ = os.environ if env is None else env
    clock = clock or (lambda: datetime.now(timezone.utc))
    as_json = output.wants_json(argv)
    try:
        args = parser().parse_args(argv)
        home = agent_config.cos_home(environ)
        workspace = Path(os.path.abspath(agent_config.cos_workspace(environ)))
        if args.action == "new":
            return new(args, home, workspace, environ, clock, run)
        if args.action == "list":
            return list_projects(home, workspace, environ, as_json)
        return show(args.slug, home, workspace, environ, as_json)
    except OSError as exc:  # anything not converted where it happened still keeps the JSON contract
        return output.fail(CommandError("io", str(exc)), as_json=as_json, prog=PROG)
    except CommandError as exc:
        return output.fail(exc, as_json=as_json, prog=PROG)


# --- read side -------------------------------------------------------------------------------------------------

def repos(directory: Path) -> list[dict]:
    """Git checkouts directly under <workspace>/repos/ (the only places a task worktree may come from)."""
    base = Path(directory) / "repos"
    try:
        entries = sorted(base.iterdir()) if base.is_dir() else []
    except OSError:
        return []
    return [{"name": entry.name, "path": str(Path(os.path.abspath(entry)))} for entry in entries
            if entry.is_dir() and not entry.is_symlink() and (entry / ".git").exists()]


def memory_id(project: projects.Project, directory: Path, allowed) -> str | None:
    """The [[projects]] ID whose paths cover the project workspace (longest match), else None."""
    if allowed is None:
        return None
    return projects.in_memory(projects.Project(project.slug, project.name, Path(directory), project.registration), allowed)


def describe(project: projects.Project, home: Path, workspace: Path, allowed) -> dict:
    directory = projects.workspace_dir(workspace, project.slug)
    lock = state.active_lock(home, scope="project", project=project.slug)
    counts: dict[str, int] = {status: 0 for status in (*tasks.STATUSES, "legacy")}
    for entry in tasks.scan(workspace, project.slug)[0]:
        key = "legacy" if entry.get("legacy") else str(entry.get("status"))
        counts[key] = counts.get(key, 0) + 1
    return {
        "slug": project.slug,
        "name": project.name,
        "workspace": str(Path(os.path.abspath(directory))),
        "root": str(project.root),
        "repos": repos(directory),
        "memory_id": memory_id(project, directory, allowed),
        "orchestrator": {"running": lock is not None, "pid": (lock or {}).get("pid"),
                         "agent": (lock or {}).get("agent"), "started_at": (lock or {}).get("started_at")},
        "tasks": counts,
    }


def _human(info: dict) -> str:
    running = info["orchestrator"]
    lines = [f"{info['name']}（{info['slug']}）",
             f"- 作業場所: {info['workspace']}",
             f"- ルート: {info['root']}",
             f"- repos: {', '.join(repo['name'] for repo in info['repos']) or 'なし'}",
             f"- memory.toml: {info['memory_id'] or '未登録'}",
             f"- オーケストレーター: " + (f"稼働中（pid {running['pid']}・{running['agent']}）" if running["running"] else "停止"),
             f"- タスク: " + (", ".join(f"{k} {v}" for k, v in sorted(info["tasks"].items())) or "なし")]
    return "\n".join(lines)


def list_projects(home: Path, workspace: Path, env, as_json: bool) -> int:
    base = projects.registry(workspace)
    allowed = projects.memory_projects(env)
    found, problems = [], []
    try:
        entries = sorted(base.iterdir()) if base.is_dir() else []
    except OSError as exc:
        entries = []
        problems.append({"path": str(base), "message": str(exc)})
    for entry in entries:
        if entry.is_symlink() or not entry.is_dir() or not projects.SLUG.fullmatch(entry.name):
            continue
        if not os.path.lexists(entry / projects.PROJECT_FILE):
            continue
        try:
            project = projects.load(workspace, entry.name)
        except (OSError, ValueError) as exc:
            problems.append({"slug": entry.name, "path": str(entry / projects.PROJECT_FILE), "message": str(exc)})
            continue
        found.append(describe(project, home, workspace, allowed))
    human = "\n\n".join(_human(info) for info in found) or f"登録済みプロジェクト: なし（{base}）"
    if problems:
        human += "\n\n読めない登録:\n" + "\n".join(f"- {p.get('slug', p['path'])}: {p['message']}" for p in problems)
    return output.emit("cos.project-list/1", {"projects": found, "problems": problems}, as_json=as_json, human=human)


load_project = tasks.load_project


def show(slug: str, home: Path, workspace: Path, env, as_json: bool) -> int:
    project = load_project(workspace, slug)
    info = describe(project, home, workspace, projects.memory_projects(env))
    return output.emit("cos.project/1", {"project": info, "memory_snippet": None}, as_json=as_json, human=_human(info))


# --- new -------------------------------------------------------------------------------------------------------

def _clone_name(url: str) -> str:
    name = re.split(r"[/:]", url.rstrip("/"))[-1]
    name = name[:-4] if name.endswith(".git") else name
    if not REPO_NAME.fullmatch(name):
        raise CommandError("usage", f"--clone {url!r}: リポジトリ名を URL から決められない")
    return name


def _absolute(raw: str) -> Path:
    path = Path(raw).expanduser()
    if not path.is_absolute():
        raise CommandError("usage", f"--root {raw!r} は絶対パスまたは ~/… で指定する")
    return Path(os.path.abspath(path))


def _same_root(a, b) -> bool:
    try:
        return os.path.samefile(a, b)  # case-insensitive volumes, /var vs /private/var
    except OSError:
        return Path(a).resolve() == Path(b).resolve()


def _git(run, *args: str) -> subprocess.CompletedProcess:
    return run(["git", *args], text=True, capture_output=True)


def _clone(run, url: str, dest: Path, registered: bool) -> bool:
    """Clone url to dest unless the registered root already is dest, or dest is a checkout of the same origin."""
    if os.path.lexists(dest) and registered:
        return False
    if os.path.lexists(dest):
        origin = _git(run, "-C", str(dest), "remote", "get-url", "origin")
        if origin.returncode == 0 and origin.stdout.strip() == url:
            return False
        raise CommandError("conflict", f"{dest} は既にあり origin が {url} でない",
                           hint="別の --clone 先にするか 既存のフォルダを確認する")
    if url.startswith("-"):
        raise CommandError("usage", f"--clone {url!r} は URL でない")
    done = _git(run, "clone", "--", url, str(dest))
    if done.returncode:
        raise CommandError("io", f"git clone に失敗した: {(done.stderr or '').strip()[-400:]}",
                           hint="作成済みの作業場所はそのまま残している。URL を確かめて再実行する")
    return True


def memory_snippet(slug: str, directory: Path) -> str:
    return "\n".join(["[[projects]]", f"id = {json.dumps(slug)}",
                      f"paths = [{json.dumps(str(Path(os.path.abspath(directory))), ensure_ascii=False)}]",
                      'scope = "project"', ""])


def append_memory(env, slug: str, snippet: str, clock) -> dict:
    """Append snippet to memory.toml unless the ID is already there; another ID with the same path is a conflict.

    The file, its backups/ and the lock (<memory home>/state/locks/memory-toml.lock, re-read inside it) all
    come from the same resolution as COS Memory (COS_MEMORY_HOME, else COS_HOME), so two homes never update
    one memory.toml under different locks; the previous file is copied to
    backups/memory.toml.<YYYYMMDDTHHMMSS> (O_EXCL) first. A missing memory.toml is not created.
    """
    from cos_memory.config import ConfigError, parse_config, resolve_paths
    from cos_memory.util import normalize_path

    paths = resolve_paths(dict(env))
    new_paths = {normalize_path(p) for p in tomllib.loads(snippet)["projects"][0]["paths"]}
    lock = state.ScopeLock(paths.home, scope="memory-toml", agent="cos project new", mode="memory", timeout=2, now=clock())
    try:
        lock.__enter__()
    except state.ScopeLocked as exc:
        raise CommandError("locked", f"memory.toml の追記ロックが使用中: {exc}", hint="少し待って再実行する") from None
    except PermissionError as exc:
        raise CommandError("usage", str(exc)) from None
    try:
        try:
            original = paths.config.read_bytes()
            info = os.stat(paths.config)
        except FileNotFoundError:
            raise CommandError("usage", f"{paths.config} が無い",
                               hint="memory.toml の原本を作ってから --memory を付けて再実行する"
                                    "（docs/orchestrator/cos-orchestrator-setup.md）") from None
        try:
            current = parse_config(tomllib.loads(original.decode("utf-8")), require_projects=False)
        except (ConfigError, tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
            raise CommandError("usage", f"{paths.config} を読めない: {exc}", hint="memory.toml を直してから再実行する") from None
        for registered in current.projects:
            if registered.id == slug:
                return {"appended": False, "id": registered.id, "backup": None}
        for registered in current.projects:
            if new_paths & set(registered.paths):
                raise CommandError("conflict", f"memory.toml の {registered.id} が同じ path を持っている",
                                   hint="memory.toml を直接確かめる（追記しない）")
        text = original.decode("utf-8")
        updated = text + ("\n" if text and not text.endswith("\n") else "") + ("\n" if text else "") + snippet
        try:
            parse_config(tomllib.loads(updated), require_projects=False)
        except ConfigError as exc:
            raise CommandError("conflict", f"追記すると memory.toml が不正になる: {exc}") from None
        paths.backups.mkdir(mode=0o700, parents=True, exist_ok=True)
        stamp = clock().astimezone().strftime("%Y%m%dT%H%M%S")
        number = 1
        while True:
            backup = paths.backups / (f"memory.toml.{stamp}" + ("" if number == 1 else f".{number}"))
            try:
                fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
                break
            except FileExistsError:
                number += 1
        with os.fdopen(fd, "wb") as out:
            out.write(original)
            out.flush()
            os.fsync(out.fileno())
        state.write_bytes_atomic(paths.config, updated.encode("utf-8"), info.st_mode & 0o777)
        return {"appended": True, "id": slug, "backup": str(backup)}
    finally:
        lock.__exit__(None, None, None)


def new(args, home: Path, workspace: Path, env, clock, run) -> int:
    slug = args.slug
    if not projects.SLUG.fullmatch(slug):
        raise CommandError("usage", f"invalid project slug {slug!r}", hint="英小文字・数字・._- で 64 文字まで")
    directory = projects.workspace_dir(workspace, slug)
    registration = directory / projects.PROJECT_FILE
    root = _absolute(args.root) if args.root else (directory / "repos" / _clone_name(args.clone) if args.clone else None)
    try:
        existing = projects.load(workspace, slug) if registration.exists() else None
    except ValueError as exc:
        raise CommandError("conflict", f"既存の {registration} を読めない: {exc}", hint="project.md は上書きしない") from None
    if existing and root is not None and not _same_root(root, existing.root):
        raise CommandError("conflict", f"{registration} のルートは {existing.root}（指定は {root}）",
                           hint="project.md は上書きしない。変えるときは project.md を直接編集する")
    if existing is None and root is None:
        raise CommandError("usage", "初回は --root か --clone でルートを指定する")

    try:
        state.ensure_private_home(home)
        workspace.mkdir(parents=True, exist_ok=True)
        projects.registry(workspace).mkdir(exist_ok=True)
        directory.mkdir(exist_ok=True)
        if not projects.inside_registry(workspace, directory):
            raise CommandError("conflict", f"{directory} は {projects.registry(workspace)} 配下の実ディレクトリでない")
        for sub in ("repos", "tasks"):
            (directory / sub).mkdir(exist_ok=True)
        placeholder = existing or projects.Project(slug, args.name or slug, Path(root), registration)
        projects.prepare_workspace(workspace, placeholder, home)
    except PermissionError as exc:
        raise CommandError("usage", str(exc)) from None
    except (OSError, ValueError) as exc:
        raise CommandError("io", f"作業場所を用意できない: {exc}") from None
    cloned = _clone(run, args.clone, Path(root), existing is not None) if args.clone else False

    created = False
    if existing is None:
        text = f"# {args.name or slug}\n\n- ルート: {root}\n"
        created = state.create_exclusive(registration, text.encode("utf-8"))
        if not created:  # created meanwhile by another run: compare like a re-run
            existing = load_project(workspace, slug)
            if not _same_root(root, existing.root):
                raise CommandError("conflict", f"{registration} のルートは {existing.root}（指定は {root}）")
    project = load_project(workspace, slug)
    snippet = memory_snippet(slug, directory)
    memory = append_memory(env, slug, snippet, clock) if args.memory else None
    info = describe(project, home, workspace, projects.memory_projects(env))
    payload = {"created": created, "project": info,
               "memory_snippet": snippet if memory is None and info["memory_id"] is None else None}
    if memory is not None:
        payload["memory"] = memory
    if cloned:
        payload["cloned"] = str(project.root)
    human = [_human(info), "", "project.md を作成した" if created else "project.md は既にある（変更なし）"]
    if memory and memory["appended"]:
        human.append(f"memory.toml に {slug} を追記した（控え: {memory['backup'] or 'なし（新規作成）'}）")
    elif payload["memory_snippet"]:
        human += ["memory.toml へ登録するときは次を追記する（または --memory）:", snippet]
    return output.emit("cos.project/1", payload, as_json=args.json, human="\n".join(human))
