"""Registered projects (~/COS/projects/<slug>/project.md): scope, status and per-project workspace.

A project orchestrator runs in ~/COS/projects/<slug>/, not in the project root, so the project's own
development rules are not mixed into the orchestrator's. Missing facts read 確認不能, never a guess.
"""
from __future__ import annotations

from dataclasses import dataclass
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


def _product_name(scope: str) -> str:
    return f"AGENTS.{scope}.md"


PRODUCT_FILES = ("AGENTS.global.md", "AGENTS.project.md", "AGENTS.common.md")


def deploy_product_rules(home: Path) -> list[str]:
    """Copy the packaged product rules into COS_HOME (~/.cos); the copies are the symlink sources.

    Product rules are COS-owned and non-editable, so a copy that differs from the
    packaged template is refreshed. Returns the names actually copied.
    """
    home = Path(home)
    home.mkdir(parents=True, exist_ok=True)
    copied: list[str] = []
    for name in PRODUCT_FILES:
        content = (HOME_TEMPLATE / name).read_bytes()
        target = home / name
        existing = None if target.is_symlink() or not target.exists() else target.read_bytes()
        if existing != content:
            if target.is_symlink():
                target.unlink()
            target.write_bytes(content)
            copied.append(name)
    return copied


def _reference_line(scope: str) -> str:
    if scope == "project":
        return "- COS固有の製品ルールは `./AGENTS.project.md` と共通の `../../AGENTS.global.md` に従う（編集不可）。"
    return "- COS固有の製品ルールは `./AGENTS.global.md` に従う（編集不可）。"


def _source(home: Path, name: str) -> Path:
    return Path(os.path.abspath(home)) / name


def _linked(target: Path, source: Path) -> bool:
    try:
        return Path(os.readlink(target)) == source
    except OSError:
        return False


def source_state(home: Path, name: str) -> bool:
    """True when the COS_HOME original of a product rule is a real file."""
    source = _source(home, name)
    return source.is_file() and not source.is_symlink()


def _link_product_rule(directory: Path, home: Path, name: str) -> Path | None:
    """Make directory/name a link to its COS_HOME original.

    The right link is left alone, another link is replaced, and anything else is first renamed to
    <name>.bak (.bak.2, ...). Returns that backup, else None.
    """
    target, source, backup = directory / name, _source(home, name), None
    if _linked(target, source):
        return None
    if os.path.lexists(target) and not target.is_symlink():
        backup, number = target.with_name(f"{name}.bak"), 2
        while os.path.lexists(backup):
            backup, number = target.with_name(f"{name}.bak.{number}"), number + 1
        target.rename(backup)
    temporary = directory / f".{name}.{os.getpid()}.tmp"
    temporary.symlink_to(source)
    os.replace(temporary, target)
    return backup


def _ensure_user_rules(directory: Path, scope: str) -> None:
    """Ensure the user's own AGENTS.md: seed it once if missing, add the product reference if absent.

    User content is never overwritten, and a symlinked AGENTS.md is left completely alone.
    """
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    user_file = directory / "AGENTS.md"
    if not os.path.lexists(user_file):
        try:
            with user_file.open("xb") as output:
                output.write((HOME_TEMPLATE / "AGENTS.md").read_bytes())
        except FileExistsError:
            pass
    if user_file.is_symlink() or not user_file.is_file():
        return
    text = user_file.read_text(encoding="utf-8")
    if _product_name(scope) in text:
        return
    lines = text.splitlines()
    insert_at = 1 if lines and lines[0].startswith("#") else 0
    lines.insert(insert_at, _reference_line(scope))
    user_file.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _scope_names(scope: str) -> tuple[str, ...]:
    return (_product_name(scope), "AGENTS.common.md") if scope == "project" else (_product_name(scope),)


def place_scope_rules(directory: Path, scope: str, home: Path) -> list[Path]:
    """Deploy product rules to COS_HOME, link AGENTS.<scope>.md (plus AGENTS.common.md
    for projects) into directory, and ensure the user's AGENTS.md there. Returns the backups made."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    deploy_product_rules(home)
    backups = [_link_product_rule(directory, home, name) for name in _scope_names(scope)]
    _ensure_user_rules(directory, scope)
    return [backup for backup in backups if backup]


def place_rules(workspace: Path, home: Path) -> list[Path]:
    return place_scope_rules(workspace, "global", home)


def inside_registry(workspace: Path, directory: Path) -> bool:
    """True when directory is a real directory (not a link) directly under COS_WORKSPACE/projects."""
    try:
        return (not Path(directory).is_symlink() and Path(directory).is_dir()
                and Path(directory).resolve().parent == Path(workspace).resolve() / "projects")
    except OSError:
        return False


def prepare_workspace(workspace: Path, project: Project, home: Path) -> list[Path]:
    directory = workspace_dir(workspace, project.slug)
    if not inside_registry(workspace, directory):
        raise ValueError(f"{directory} は {registry(workspace)} 配下の実ディレクトリでない"
                         "（シンボリックリンク等）ため、ルールを配置しない")
    return place_rules(workspace, home) + place_scope_rules(directory, "project", home)


def rule_places(workspace: Path) -> list[tuple[str, Path, tuple[str, ...]]]:
    """(label, directory, product rule names) for the global workspace and every registered project."""
    places = [("全体", Path(workspace), _scope_names("global"))]
    places += [(project.slug, workspace_dir(workspace, project.slug), _scope_names("project"))
               for project in registered(workspace)
               if inside_registry(workspace, workspace_dir(workspace, project.slug))]
    return places


def unreadable_places(workspace: Path) -> list[Path]:
    """Project workspaces whose project.md cannot be read for lack of permission (so registered() skips them)."""
    base = registry(workspace)
    try:
        entries = sorted(base.iterdir()) if base.is_dir() else []
    except OSError:
        return [base]
    found = []
    for entry in entries:
        if not SLUG.fullmatch(entry.name):
            continue
        try:
            (entry / PROJECT_FILE).read_bytes()
        except PermissionError:
            found.append(entry)
        except OSError:
            continue
    return found


def outside_places(workspace: Path) -> list[Path]:
    """Registered project workspaces that are links or resolve outside COS_WORKSPACE/projects."""
    return [workspace_dir(workspace, project.slug) for project in registered(workspace)
            if not inside_registry(workspace, workspace_dir(workspace, project.slug))]


def rule_problems(workspace: Path, home: Path) -> list[tuple[str, str]]:
    """(what, fix) for every product rule that is not a link to its COS_HOME original. Read only."""
    found: list[tuple[str, str]] = []
    for name in PRODUCT_FILES:
        if not source_state(home, name):
            found.append((f"製品ルールの原本 {_source(home, name)} が無い（実ファイルでない）",
                          "cos start で原本が配置される"))
    for directory in unreadable_places(workspace):
        found.append((f"プロジェクトの作業場所 {directory} を読めない（権限など）",
                      f"{directory} の権限を確認してから cos status を再実行"))
    for directory in outside_places(workspace):
        found.append((f"プロジェクトの作業場所 {directory} が {registry(workspace)} 配下の実ディレクトリでない"
                      "（シンボリックリンク等）", "cos はここへ製品ルールを置かない。実ディレクトリにしてから cos start を実行"))
    for label, directory, names in rule_places(workspace):
        start = "cos start --global" if directory == Path(workspace) else f"cos start --project {label}"
        found += [(f"製品ルール {directory / name} が原本 {_source(home, name)} へのリンクでない",
                   f"{start} で張り直される（リンク以外のものは {name}.bak に控える）")
                  for name in names if not _linked(directory / name, _source(home, name))]
    return found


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
        f"次に {Path(os.path.abspath(project.registration))}、{workspace / 'AGENTS.md'}、"
        f"{project.root / 'AGENTS.md'} があれば順に読む。",
        "欠落や設定外の内容を推測して補わない。対象プロジェクトの AGENTS.md・CLAUDE.md は改変しない。",
        "",
        "担当範囲:",
        f"- ルート: {project.root}",
        *_listing("worktree", worktrees(project.root), "なし"),
    ]
    repos_dir = proj_dir / "repos"
    if repos_dir.is_dir():
        lines.append(f"- 管理チェックアウト: {repos_dir}")
    return "\n".join(lines)


def overview(workspace: Path) -> str:
    """The global orchestrator's list of every registered project."""
    projects = registered(workspace)
    if not projects:
        return f"登録済みプロジェクト: なし（{registry(workspace)}/<slug>/project.md を作成して登録）"
    lines = [f"登録済みプロジェクト（{len(projects)} 件）:"]
    for project in projects:
        lines += [f"## {project.name}（{project.slug}）", f"- ルート: {project.root}",
                  f"- 登録: {project.registration}"]
    return "\n".join(lines)
