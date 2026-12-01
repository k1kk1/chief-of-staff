"""Registered projects (~/COS/projects/<slug>/project.md): scope, status and per-project workspace.

A project orchestrator runs in ~/COS/projects/<slug>/, not in the project root, so the project's own
development rules are not mixed into the orchestrator's. Missing facts read 確認不能, never a guess.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import subprocess
from typing import Mapping

UNKNOWN = "確認不能"
SLUG = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}\Z")
MAX_ITEMS = 15
HOME_TEMPLATE = Path(__file__).with_name("home")  # shipped as package data, so non-editable installs have it
PROJECT_FILE = "project.md"
RULE_FILES = ("AGENTS.md",)


@dataclass(frozen=True)
class Project:
    slug: str
    name: str
    root: Path
    registration: Path


def registry(workspace: Path) -> Path:
    return Path(workspace) / "projects"


def workspace_dir(workspace: Path, slug: str) -> Path:
    return registry(workspace) / slug


def load(workspace: Path, slug: str) -> Project:
    if not SLUG.fullmatch(slug):
        raise ValueError(f"invalid project slug {slug!r}")
    path = workspace_dir(workspace, slug) / PROJECT_FILE
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        known = ", ".join(p.slug for p in registered(workspace)) or "なし"
        raise ValueError(f"project {slug!r} is not registered ({path}); registered: {known}") from None
    return _parse(slug, path, text)


def registered(workspace: Path) -> list[Project]:
    """Every readable project registration; an unreadable one is skipped, not fatal."""
    base = registry(workspace)
    if not base.is_dir():
        return []
    found = []
    for entry in sorted(base.iterdir()):
        if not entry.is_dir() or not SLUG.fullmatch(entry.name):
            continue
        path = entry / PROJECT_FILE
        try:
            found.append(_parse(entry.name, path, path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return found


def _parse(slug: str, path: Path, text: str) -> Project:
    title = re.search(r"^# (.+)$", text, re.M)
    root = re.search(r"^- ルート: (.+)$", text, re.M)
    raw_root = root.group(1).strip() if root else ""
    expanded = Path(raw_root).expanduser().resolve() if raw_root == "~" or raw_root.startswith("~/") else Path(raw_root)
    if not raw_root or not expanded.is_absolute():
        raise ValueError(f"{path}: needs a line '- ルート: <absolute path or ~/...>'")
    return Project(slug=slug, name=title.group(1).strip() if title else slug, root=expanded, registration=path)


def _git_top(path: Path) -> tuple[Path, Path] | None:
    """(worktree top, main repository root) of a Git checkout; None outside Git."""
    try:
        out = subprocess.run(["git", "-C", str(path), "rev-parse", "--path-format=absolute", "--show-toplevel",
                              "--git-common-dir"], text=True, capture_output=True, check=True).stdout.split("\n")
    except (OSError, subprocess.CalledProcessError):
        return None
    if len(out) < 2 or not out[0] or not out[1]:
        return None
    common = Path(out[1])
    return Path(out[0]).resolve(), (common.parent if common.name == ".git" else common).resolve()


def _within(path: Path, root: Path) -> bool:
    return path == root or path.is_relative_to(root)


def find_for_path(home: Path, workspace: Path, cwd: Path) -> tuple[str, Project | None]:
    """Which orchestrator a directory belongs to: ("project", p) or ("global", None)."""
    cwd_abs = Path(cwd).absolute()
    here = cwd_abs.resolve()
    for base in dict.fromkeys((Path(workspace).absolute(), Path(workspace).resolve())):
        for candidate in (cwd_abs, here):
            if _within(candidate, base):
                inner = candidate.relative_to(base).parts
                if len(inner) >= 2 and inner[0] == "projects" and SLUG.fullmatch(inner[1]):
                    try:
                        return "project", load(workspace, inner[1])
                    except ValueError:
                        pass
                return "global", None
    for base in dict.fromkeys((Path(home).absolute(), Path(home).resolve())):
        for candidate in (cwd_abs, here):
            if _within(candidate, base):
                return "global", None
    found = registered(workspace)
    for project in found:
        if _within(here, project.root.resolve()):
            return "project", project
    git = _git_top(here)
    if git:
        for project in found:
            if git[1] == project.root.resolve():
                return "project", project
    return "global", None


def _ensure_common_personal_rules(workspace: Path) -> bool:
    """Create the common AGENTS.cos.md template in COS_WORKSPACE once if missing; never overwrite."""
    workspace = Path(workspace)
    workspace.mkdir(parents=True, exist_ok=True)
    personal = workspace / "AGENTS.cos.md"
    if os.path.lexists(personal):
        return False
    try:
        with personal.open("xb") as output:
            output.write((HOME_TEMPLATE / "AGENTS.cos.md").read_bytes())
        return True
    except FileExistsError:
        return False


def place_scope_rules(directory: Path, scope: str) -> list[str]:
    """Single-spec rule placement: write AGENTS.md directly; create AGENTS.cos.md only if missing."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    placed: list[str] = []
    target = directory / "AGENTS.md"
    if target.is_symlink():
        raise ValueError(f"refusing to overwrite symlinked rules file: {target}")
    content = (HOME_TEMPLATE / f"AGENTS.{scope}.md").read_bytes()
    existing = target.read_bytes() if target.exists() else None
    if existing != content:
        target.write_bytes(content)
        placed.append("AGENTS.md")
    if scope == "global" and _ensure_common_personal_rules(directory):
        placed.append("AGENTS.cos.md")
    return placed


def place_rules(workspace: Path) -> list[str]:
    return place_scope_rules(workspace, "global")


def prepare_workspace(workspace: Path, project: Project) -> Path:
    directory = workspace_dir(workspace, project.slug)
    place_scope_rules(directory, "project")
    _ensure_common_personal_rules(workspace)
    return directory


def missing_rules(workspace: Path) -> list[str]:
    return [name for name in RULE_FILES if not (Path(workspace) / name).is_file()]


def memory_projects(env: Mapping[str, str] | None = None) -> list[tuple[str, tuple[str, ...]]] | None:
    """(id, paths) of COS Memory's [[projects]]; None when its config is missing or unreadable."""
    from cos_memory.config import ConfigError, load_config, resolve_paths
    paths = resolve_paths(None if env is None else dict(env))
    try:
        cfg = load_config(paths.config, require_projects=False)
    except (ConfigError, OSError, UnicodeDecodeError):
        return None
    return [(p.id, p.paths) for p in cfg.projects]


def in_memory(project: Project, allowed: list[tuple[str, tuple[str, ...]]]) -> str | None:
    """The Memory project ID whose paths cover the project root, if any."""
    from cos_memory.util import normalize_path, path_within
    roots = {normalize_path(str(project.root)), os.path.realpath(project.root)}
    matches = [(len(candidate), pid) for pid, paths in allowed for path in paths
               for candidate in (os.path.realpath(path),) for root in roots
               if path_within(os.path.realpath(root), candidate)]
    if not matches:
        return None
    longest = max(length for length, _ in matches)
    winners = {pid for length, pid in matches if length == longest}
    return next(iter(winners)) if len(winners) == 1 else None


def worktrees(root: Path) -> list[str] | None:
    try:
        out = subprocess.run(["git", "-C", str(root), "worktree", "list", "--porcelain"],
                             text=True, capture_output=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return None
    return [line.removeprefix("worktree ") for line in out.splitlines() if line.startswith("worktree ")]


def latest_run(root: Path, runs: list[dict] | None) -> str:
    if runs is None:
        return UNKNOWN + "（orca automations runs を読めない）"
    for run in runs:  # newest first
        if str(root) in json.dumps(run, ensure_ascii=False):
            keys = ("name", "automationName", "status", "state", "startedAt", "finishedAt", "createdAt")
            return " ".join(f"{key}={run[key]}" for key in keys if run.get(key) not in (None, "")) or "記録あり"
    return "記録なし（Orca の自動実行に該当なし）"


def automation_runs(orca: str = "orca") -> list[dict] | None:
    try:
        reply = json.loads(subprocess.run([orca, "automations", "runs", "--limit", "100", "--json"],
                                          text=True, capture_output=True, check=True).stdout)
    except (OSError, ValueError, subprocess.CalledProcessError):
        return None
    runs = (reply.get("result") or {}).get("runs") if isinstance(reply, dict) else None
    return runs if isinstance(runs, list) else None


def _listing(label: str, values: list[str] | None, empty: str) -> list[str]:
    if values is None:
        return [f"- {label}: {UNKNOWN}"]
    if not values:
        return [f"- {label}: {empty}"]
    shown = [f"  - {value}" for value in values[:MAX_ITEMS]]
    if len(values) > MAX_ITEMS:
        shown.append(f"  - …ほか {len(values) - MAX_ITEMS} 件")
    return [f"- {label}:"] + shown


def scope_prompt(home: Path, workspace: Path, project: Project) -> str:
    home = Path(os.path.abspath(home))
    workspace = Path(os.path.abspath(workspace))
    proj_dir = workspace_dir(workspace, project.slug)
    lines = [
        f"このセッションは {project.name}（{project.slug}）用の COS Orchestrator。",
        f"COS_HOME は {home}、COS_WORKSPACE は {workspace}。作業ディレクトリは {proj_dir}、登録 project root は {project.root}。",
        f"最初に {proj_dir / 'AGENTS.md'} を読み、その指示に従う。",
        f"次に {Path(os.path.abspath(project.registration))}、{workspace / 'AGENTS.cos.md'}、"
        f"{proj_dir / 'AGENTS.cos.md'}、{project.root / 'AGENTS.cos.md'} があれば順に読む。",
        "欠落や設定外の内容を推測して補わない。対象プロジェクトの AGENTS.md・CLAUDE.md は改変しない。",
        "",
        "担当範囲:",
        f"- ルート: {project.root}",
        *_listing("worktree", worktrees(project.root), "なし"),
        f"- タスク作業場所: {workspace / 'tasks'}",
    ]
    repos_dir = proj_dir / "repos"
    if repos_dir.is_dir():
        lines.append(f"- 管理チェックアウト: {repos_dir}")
    return "\n".join(lines)


def overview(home: Path, workspace: Path, sessions: dict[str, dict] | None, title_for, *,
             orca: str = "orca") -> str:
    """The global orchestrator's view of every registered project; each unknown reads 確認不能."""
    del home
    projects = registered(workspace)
    if not projects:
        return f"登録済みプロジェクト: なし（{registry(workspace)}/<slug>/project.md を作成して登録）"
    runs = automation_runs(orca)
    lines = [f"登録済みプロジェクト（{len(projects)} 件。状況は起動時点の取得結果）:"]
    for project in projects:
        title = title_for(project.slug)
        if sessions is None:
            session = UNKNOWN
        elif title in sessions:
            session = f"{title} 起動中（{sessions[title].get('state') or '状態不明'}）"
        else:
            session = "未起動"
        lines += [f"## {project.name}（{project.slug}）", f"- ルート: {project.root}",
                  f"- 登録: {project.registration}", f"- プロジェクト用セッション: {session}",
                  f"- 最新の定期実行: {latest_run(project.root, runs)}"]
    return "\n".join(lines)
