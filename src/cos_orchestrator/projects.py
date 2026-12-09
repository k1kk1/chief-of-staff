"""Registered projects (~/COS/projects/<slug>/project.md): scope, status and per-project workspace.

A project orchestrator runs in ~/COS/projects/<slug>/, not in the project root, so the project's own
development rules are not mixed into the orchestrator's. Missing facts read 確認不能, never a guess.
"""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
import shutil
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


def rule_state(directory: Path, home: Path, name: str) -> str:
    """State of one product rule in a workspace, read only.

    "ok" (a link to the COS_HOME original), "missing" (nothing there), "copy" (a real
    file: same content as the original), "edited" (a real file whose content differs),
    "broken" (a link whose target is gone), "elsewhere" (a link to another place) or
    "other" (a directory or anything else that is not a file or a link).
    """
    target = Path(directory) / name
    source = _source(home, name)
    if target.is_symlink():
        if Path(os.readlink(target)) == source:
            return "ok"
        return "elsewhere" if target.exists() else "broken"
    if not target.exists():
        return "missing"
    if not target.is_file():
        return "other"
    try:
        same = source.is_file() and target.read_bytes() == source.read_bytes()
    except OSError:
        same = False
    return "copy" if same else "edited"


def source_state(home: Path, name: str) -> bool:
    """True when the COS_HOME original of a product rule is a real file."""
    source = _source(home, name)
    return source.is_file() and not source.is_symlink()


def _backup_path(target: Path) -> Path:
    candidate = target.with_name(target.name + ".bak")
    number = 2
    while os.path.lexists(candidate):
        candidate = target.with_name(f"{target.name}.bak.{number}")
        number += 1
    return candidate


def _link_product_rules(directory: Path, home: Path, name: str) -> tuple[str, Path | None] | None:
    """Link a product rule from its COS_HOME copy into directory, under its own name.

    Never a copy and never renamed to AGENTS.md, so the file stays uneditable and
    current. A real file whose content differs from the original is first copied to
    <name>.bak (or .bak.N) so an edit is never lost silently. The link replaces the
    old entry atomically, so a session reading the rules never sees it missing.
    Returns None when the link was already right, else (previous state, backup or None).
    """
    directory = Path(directory)
    state = rule_state(directory, home, name)
    if state == "ok":
        return None
    if state == "other":
        raise OSError(f"{directory / name} is neither a file nor a link; remove it and run cos start again")
    target = directory / name
    backup = None
    if state == "edited":
        backup = _backup_path(target)
        shutil.copy2(target, backup)
    temporary = directory / f".{name}.{os.getpid()}.tmp"
    if os.path.lexists(temporary):
        temporary.unlink()
    temporary.symlink_to(_source(home, name))
    os.replace(temporary, target)
    return state, backup


def _ensure_user_rules(directory: Path, scope: str) -> bool:
    """Ensure the user's own AGENTS.md: seed it once if missing, add the product reference if absent.

    User content is never overwritten, and a symlinked AGENTS.md is left completely alone.
    Returns True when the file was created or the reference line was added.
    """
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    user_file = directory / "AGENTS.md"
    changed = False
    if not os.path.lexists(user_file):
        try:
            with user_file.open("xb") as output:
                output.write((HOME_TEMPLATE / "AGENTS.md").read_bytes())
            changed = True
        except FileExistsError:
            pass
    if user_file.is_symlink() or not user_file.is_file():
        return changed
    text = user_file.read_text(encoding="utf-8")
    if _product_name(scope) in text:
        return changed
    lines = text.splitlines()
    insert_at = 1 if lines and lines[0].startswith("#") else 0
    lines.insert(insert_at, _reference_line(scope))
    user_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return True


def _scope_names(scope: str) -> tuple[str, ...]:
    return (_product_name(scope), "AGENTS.common.md") if scope == "project" else (_product_name(scope),)


def place_scope_rules(directory: Path, scope: str, home: Path) -> list[str]:
    """Deploy product rules to COS_HOME, link AGENTS.<scope>.md (plus AGENTS.common.md
    for projects) into directory, and ensure the user's AGENTS.md there."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    deploy_product_rules(home)
    placed = [name for name in _scope_names(scope) if _link_product_rules(directory, home, name)]
    if _ensure_user_rules(directory, scope):
        placed.append("AGENTS.md")
    return placed


def place_rules(workspace: Path, home: Path) -> list[str]:
    return place_scope_rules(workspace, "global", home)


def prepare_workspace(workspace: Path, project: Project, home: Path) -> Path:
    directory = workspace_dir(workspace, project.slug)
    place_scope_rules(directory, "project", home)
    _ensure_user_rules(workspace, "global")
    return directory


def rule_places(workspace: Path) -> list[tuple[str, Path, tuple[str, ...]]]:
    """(label, directory, product rule names) for the global workspace and every registered project."""
    places = [("全体", Path(workspace), _scope_names("global"))]
    places += [(project.slug, workspace_dir(workspace, project.slug), _scope_names("project"))
               for project in registered(workspace)]
    return places


@dataclass(frozen=True)
class Relinked:
    path: Path
    previous: str  # rule_state before the relink
    backup: Path | None


def relink_all(workspace: Path, home: Path) -> list[Relinked]:
    """Make every product rule in COS_WORKSPACE (global and each registered project) a link
    to its COS_HOME original, whichever scope was started. User AGENTS.md files are not touched."""
    deploy_product_rules(home)
    done = []
    for _label, directory, names in rule_places(workspace):
        directory.mkdir(parents=True, exist_ok=True)
        for name in names:
            result = _link_product_rules(directory, home, name)
            if result:
                done.append(Relinked(directory / name, result[0], result[1]))
    return done


PROBLEMS = {
    "missing": "が無い",
    "copy": "がリンクでなく実ファイルのコピー（内容は原本と同じ）",
    "edited": "がリンクでなく原本と内容が異なる実ファイル",
    "broken": "がリンク切れ",
    "elsewhere": "が原本でない場所を指すリンク",
    "other": "がファイルでもリンクでもない",
}


def rule_problems(workspace: Path, home: Path) -> list[tuple[str, str]]:
    """(what, fix) for every product rule that is not a link to its COS_HOME original. Read only."""
    found: list[tuple[str, str]] = []
    for name in PRODUCT_FILES:
        if not source_state(home, name):
            found.append((f"製品ルールの原本 {_source(home, name)} が無い（実ファイルでない）",
                          "cos start で原本が配置され、各作業場所のリンクが張り直される"))
    for _label, directory, names in rule_places(workspace):
        for name in names:
            state = rule_state(directory, home, name)
            if state == "ok":
                continue
            target = directory / name
            what = f"製品ルール {target} {PROBLEMS[state]}"
            if state == "elsewhere":
                what += f"（→ {os.readlink(target)}）"
            if state == "edited":
                fix = f"cos start で {name}.bak に控えてから {_source(home, name)} へのリンクに張り直される"
            elif state == "other":
                fix = f"{target} を退避・削除してから cos start を実行"
            else:
                fix = f"cos start で {_source(home, name)} へのリンクに張り直される"
            found.append((what, fix))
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
