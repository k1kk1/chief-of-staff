"""Registered projects (~/.cos/projects/<slug>.md): scope, status and the per-project workspace.

A project orchestrator runs in ~/.cos/projects/<slug>/, not in the project root, so the project's own
development rules are not mixed into the orchestrator's. Missing facts read 確認不能, never a guess.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import hashlib
import os
from pathlib import Path
from datetime import date
import re
import subprocess
import sys
import tempfile
import tomllib
from typing import Mapping

from . import task_workspace, rule_placement

UNKNOWN = "確認不能"
SLUG = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}\Z")
MAX_ITEMS = 15
QUEUE_SECTIONS = ("キュー", "READY", "WAITING_DIRECTOR", "承認待ち", "REPLAN", "IN_PROGRESS", "IN_REVIEW",
                  "BLOCKED")
GENERATED = "（`start --project` が起動のたびに生成する。編集は共通ルールと登録ファイルで行う）"
HOME_TEMPLATE = Path(__file__).with_name("home")  # shipped as package data, so non-editable installs have it
MARKER = Path(".cos") / "project.toml"  # <root>/.cos/project.toml: the folder was registered by cos
TEMP_DIRS = ("/tmp", "/private/tmp", "/var/tmp", "/private/var/tmp", "/var/folders", "/private/var/folders")
RULE_FILES = ("AGENTS.md",)


@dataclass(frozen=True)
class Project:
    slug: str
    name: str
    root: Path
    registration: Path
    tree: str | None = None  # 「- 会話木: <path>」で入口を上書きできる


def registry(home: Path) -> Path:
    return home / "projects"


def load(home: Path, slug: str) -> Project:
    if not SLUG.fullmatch(slug):
        raise ValueError(f"invalid project slug {slug!r}")
    path = registry(home) / f"{slug}.md"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        known = ", ".join(p.slug for p in registered(home)) or "なし"
        raise ValueError(f"project {slug!r} is not registered ({path}); registered: {known}") from None
    return _parse(slug, path, text)


def registered(home: Path) -> list[Project]:
    """Every readable registration; an unreadable one is skipped, not fatal."""
    found = []
    for path in sorted(registry(home).glob("*.md")):
        if not SLUG.fullmatch(path.stem):
            continue
        try:
            found.append(_parse(path.stem, path, path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return found


def _parse(slug: str, path: Path, text: str) -> Project:
    title = re.search(r"^# (.+)$", text, re.M)
    root = re.search(r"^- ルート: (.+)$", text, re.M)
    tree = re.search(r"^- 会話木: (.+)$", text, re.M)
    raw_root = root.group(1).strip() if root else ""
    expanded = Path(raw_root).expanduser().resolve() if raw_root == "~" or raw_root.startswith("~/") else Path(raw_root)
    if not raw_root or not expanded.is_absolute():
        raise ValueError(f"{path}: needs a line '- ルート: <absolute path or ~/...>'")
    return Project(slug=slug, name=title.group(1).strip() if title else slug, root=expanded,
                   registration=path, tree=tree.group(1).strip() if tree else None)


def _git_top(path: Path) -> tuple[Path, Path] | None:
    """(worktree top, main repository root) of a Git checkout; None outside Git."""
    try:
        out = subprocess.run(["git", "-C", str(path), "rev-parse", "--path-format=absolute", "--show-toplevel",
                              "--git-common-dir"], text=True, capture_output=True, check=True).stdout.split("\n")
    except (OSError, subprocess.CalledProcessError):
        return None
    common = Path(out[1])
    return Path(out[0]).resolve(), (common.parent if common.name == ".git" else common).resolve()


def _within(path: Path, root: Path) -> bool:
    return path == root or path.is_relative_to(root)


def find_for_path(home: Path, cwd: Path) -> tuple[str, Project | None]:
    """Which orchestrator a directory belongs to: ("project", p), ("global", None) or ("unregistered", None).

    The COS home itself is global, ~/.cos/projects/<slug>/ is that project, and a registered root or any
    worktree of its repository is the project. Checked before resolving symlinks, so a ~/.cos that links
    into a registered repository still reads as the COS home.
    """
    cwd = Path(cwd).absolute()
    for base in dict.fromkeys((Path(home).absolute(), Path(home).resolve())):
        if _within(cwd, base):
            inner = cwd.relative_to(base).parts
            if len(inner) >= 2 and inner[0] == "projects" and SLUG.fullmatch(inner[1]):
                try:
                    return "project", load(home, inner[1])
                except ValueError:
                    pass
            return "global", None
    here = cwd.resolve()
    found = registered(home)
    for project in found:
        if _within(here, project.root.resolve()):
            return "project", project
    git = _git_top(here)
    if git:
        for project in found:
            if git[1] == project.root.resolve():
                return "project", project
    return "unregistered", None


def registration_root(cwd: Path) -> Path:
    """The root to register for a directory: its main repository, or the directory outside Git."""
    git = _git_top(Path(cwd).resolve())
    return git[1] if git else Path(cwd).resolve()


def _git_dir(root: Path) -> Path | None:
    """The common Git directory of a checkout (where info/exclude lives); None outside Git."""
    try:
        out = subprocess.run(["git", "-C", str(root), "rev-parse", "--path-format=absolute", "--git-common-dir"],
                             text=True, capture_output=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None
    return Path(out) if out else None


def _temp_roots(env: Mapping[str, str]) -> set[Path]:
    found = {Path(tempfile.gettempdir())} | {Path(p) for p in TEMP_DIRS}
    if env.get("TMPDIR"):
        found.add(Path(env["TMPDIR"]))
    return {p.resolve() for p in found}


def not_registrable(home: Path, path: Path, env: Mapping[str, str] | None = None) -> str | None:
    """Why a folder is never registered automatically (`/`, the home folder, ~/.cos, a temporary folder)."""
    environ = os.environ if env is None else env
    path = Path(path).resolve()
    user_home = Path(environ.get("HOME") or Path.home()).resolve()
    if path == Path(path.anchor):
        return "ルート /"
    if path == user_home:
        return "ホームフォルダの直下"
    cos = Path(home).resolve()
    if _within(path, cos):
        return f"COS の場所 {home}"
    if not _within(path, user_home) and any(_within(path, temp) for temp in _temp_roots(environ)):
        return "一時フォルダ"  # a HOME inside a temporary folder (tests) still counts as the home
    return None


def read_marker(root: Path) -> str | None:
    """The slug written in <root>/.cos/project.toml, or None without a readable one."""
    try:
        data = tomllib.loads((Path(root) / MARKER).read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError, UnicodeDecodeError):
        return None
    slug = data.get("slug")
    return slug if isinstance(slug, str) and SLUG.fullmatch(slug) else None


def project_context_state(project: Project, env: Mapping[str, str] | None = None) -> str:
    """Check references without reading skills or trusting TOML for Memory access."""
    try:
        data = tomllib.loads((project.root / MARKER).read_text(encoding="utf-8"))
        memory, skills = data.get("memory"), data.get("skills", [])
        marker_root = data.get("root")
        if (data.get("slug") != project.slug or not isinstance(marker_root, str) or not marker_root
                or (project.root / marker_root).resolve() != project.root.resolve()
                or not isinstance(data.get("description"), str) or not isinstance(memory, dict)
                or not isinstance(skills, list)):
            raise ValueError("invalid schema")
        allowed = memory_projects(env)
        expected = in_memory(project, allowed) if allowed is not None else None
        memory_ok = bool(expected) and memory.get("project_id") == expected
        root = project.root.resolve(strict=True)
        skills_ok = True
        for skill in skills:
            if (not isinstance(skill, dict) or not isinstance(skill.get("path"), str)
                    or not skill["path"] or not isinstance(skill.get("usage"), str)):
                skills_ok = False
                break
            try:
                path = (root / skill["path"]).resolve(strict=True)
                if not path.is_relative_to(root) or not path.is_file():
                    skills_ok = False
                    break
            except (OSError, ValueError, RuntimeError):
                skills_ok = False
                break
        return (f"Memory ID: {'登録と一致' if memory_ok else '確認不能'}、"
                f"skills: {'範囲内の通常ファイル' if skills_ok else '確認不能'}、"
                "ファイル入口: 確認不能（MCP の利用可否を確認）")
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError, ValueError, RuntimeError):
        return "確認不能（欠落・破損・不足または登録と不一致）"


def _exclude_line(root: Path) -> str:
    """.cos/ when the repository does not track it, else only the marker (e.g. chief-of-staff's own .cos/)."""
    try:
        tracked = subprocess.run(["git", "-C", str(root), "ls-files", "--", ".cos"], text=True,
                                 capture_output=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        tracked = ""
    return MARKER.as_posix() if tracked else ".cos/"


def mark(root: Path, slug: str, *, today: str | None = None, memory_id: str = "",
         entry: str = "") -> list[str]:
    """Write <root>/.cos/project.toml and keep it out of Git through .git/info/exclude (never .gitignore).

    Other files in an existing .cos/ are not touched. Returns what was written.
    """
    root = Path(root)
    written = []
    marker = root / MARKER
    marker.parent.mkdir(exist_ok=True)
    content = (f"slug = {json.dumps(slug, ensure_ascii=False)}\n"
               f"registered = {json.dumps(today or date.today().isoformat())}\n"
               'root = "."\n'
               'description = ""\n\n[memory]\n'
               f"project_id = {json.dumps(memory_id, ensure_ascii=False)}\n"
               f"entry = {json.dumps(entry, ensure_ascii=False)}\n\n"
               '# [[skills]]\n# path = "relative/to/project/SKILL.md"\n# usage = ""\n')
    try:
        with marker.open("x", encoding="utf-8") as output:
            output.write(content)
    except FileExistsError:
        pass
    else:
        written.append(str(marker))
    git = _git_dir(root)
    if git:
        exclude = git / "info" / "exclude"
        line = _exclude_line(root)
        try:
            text = exclude.read_text(encoding="utf-8")
        except OSError:
            text = ""
        if line not in text.splitlines():
            exclude.parent.mkdir(parents=True, exist_ok=True)
            exclude.write_text(text + ("" if not text or text.endswith("\n") else "\n") + line + "\n", encoding="utf-8")
            written.append(f"{exclude} に {line}")
    return written


def unmark(root: Path, slug: str) -> list[str]:
    """Keep project configuration and Git exclusion: they may contain user data."""
    return []


def free_slug(home: Path, slug: str) -> str:
    """slug, or slug-2, slug-3 … when another registration already uses it."""
    candidate, n = slug, 1
    while (registry(home) / f"{candidate}.md").exists():
        n += 1
        candidate = f"{slug[:60]}-{n}"
    return candidate


def suggest_slug(root: Path) -> str:
    slug = re.sub(r"[^a-z0-9._-]+", "-", root.name.lower()).strip("-._")[:64]
    return slug if SLUG.fullmatch(slug or "") else "project"


def register(home: Path, root: Path, slug: str | None = None, *, note: str = "") -> Project:
    """Write ~/.cos/projects/<slug>.md for a root; an existing registration is never replaced."""
    slug = slug or suggest_slug(root)
    if not SLUG.fullmatch(slug):
        raise ValueError(f"invalid project slug {slug!r}")
    if not Path(root).is_absolute():
        raise ValueError(f"project root must be absolute: {root}")
    path = registry(home) / f"{slug}.md"
    if path.exists():
        raise ValueError(f"project {slug!r} is already registered ({path}); pass another slug")
    path.parent.mkdir(parents=True, exist_ok=True)
    root = Path(root)
    user_home = Path.home().resolve()
    try:
        relative = root.resolve().relative_to(user_home)
        stored_root = "~" if not relative.parts else f"~/{relative.as_posix()}"
    except ValueError:
        stored_root = str(root)
    lines = [f"# {root.name}", f"- ルート: {stored_root}"] + ([f"- 登録: {note}"] if note else [])
    with open(path, "x", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    return load(home, slug)


def install_scope(directory: Path, scope: str, *, choice: str | None = None, interactive: bool = False) -> str:
    """Place only under exclusive access; never infer consent for an existing file."""
    directory.mkdir(parents=True, exist_ok=True)
    template = (HOME_TEMPLATE / f"AGENTS.{scope}.md").read_text(encoding="utf-8")
    personal = (HOME_TEMPLATE / "AGENTS.cos.md").read_text(encoding="utf-8")
    if not os.path.lexists(directory / "AGENTS.md"):
        for name in ("AGENTS.bak.md", f"AGENTS.{scope}.md", f".cos-rule-placement-{scope}"):
            if os.path.lexists(directory / name):
                raise ValueError(f"rules conflict: {directory / name} exists; inspect incomplete placement manually")
    result = rule_placement.place_rules(directory, scope, template, personal)
    if result.status == "choice_required":
        print(f"{directory}: 未管理の AGENTS.md は中断した配置の可能性があります。内容、AGENTS.bak.md、.cos-rule-recovery-* を手動確認してください。\n同じ作業ディレクトリの同時編集は避けてください（原子的な競合防止はありません）。", file=sys.stderr)
        for warning in result.warnings:
            print(warning, file=sys.stderr)
        if choice is None and interactive:
            answer = input("既存ルールを置換（replace）または追記（append）？ 旧ルールは追記時に残ります: ").strip()
            choice = answer if answer in ("replace", "append") else None
        if choice:
            result = rule_placement.place_rules(directory, scope, template, personal, choice=choice)
    if result.status not in ("created", "unchanged", "replaced", "appended"):
        raise ValueError(f"rules status={result.status}: {result.detail}; recovery={result.recovery}; "
                         "AGENTS.md・backup・recovery・marker を手動確認してください。"
                         "marker失敗の結果は再起動後に失われるため自動復旧・再作成しません。")
    return result.status


def place_rules(home: Path, *, new_home: bool = False, choice: str | None = None,
                interactive: bool = False) -> list[str]:
    status = install_scope(home, "global", choice=choice, interactive=interactive)
    placed = ["AGENTS.md"] if status != "unchanged" else []
    if new_home:
        try:
            with (home / "AGENTS.cos.md").open("xb") as output:
                output.write((HOME_TEMPLATE / "AGENTS.cos.md").read_bytes())
            placed.append("AGENTS.cos.md")
        except FileExistsError:
            pass
    return placed


def missing_rules(home: Path) -> list[str]:
    return [name for name in RULE_FILES if not (home / name).is_file()]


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
    roots = {normalize_path(str(project.root)), os.path.realpath(project.root)}  # a symlinked path still counts
    matches = [(len(candidate), pid) for pid, paths in allowed for path in paths
               for candidate in (os.path.realpath(path),) for root in roots
               if path_within(os.path.realpath(root), candidate)]
    if not matches:
        return None
    longest = max(length for length, _ in matches)
    winners = {pid for length, pid in matches if length == longest}
    return next(iter(winners)) if len(winners) == 1 else None


def sync_memory(project: Project, env: Mapping[str, str] | None = None) -> str:
    """Allow the project root in COS Memory's [[projects]] once; existing entries are never changed."""
    from cos_memory import project_access
    from cos_memory.config import ConfigError, resolve_paths
    paths = resolve_paths(None if env is None else dict(env))
    allowed = memory_projects(env)
    if allowed is None:
        return f"COS Memory の設定 {paths.config} を読めないため [[projects]] は未登録（cos setup で作成）"
    found = in_memory(project, allowed)
    if found:
        return f"COS Memory の [[projects]] {found} に登録済み"
    # Never add a third ID to a root already covered by ambiguous registrations.
    if any(in_memory(project, [(pid, paths)]) for pid, paths in allowed):
        return "COS Memory の [[projects]] が曖昧なため未変更（最長一致の登録を確認）"
    if any(pid == project.slug for pid, _ in allowed):
        return f"COS Memory の [[projects]] に別のパスの {project.slug} があるため未登録（cos project add <ID> {project.root}）"
    try:
        project_access.add(paths.config, project.slug, [str(project.root)])
    except (ConfigError, OSError) as exc:
        return f"COS Memory の [[projects]] に登録できない（{exc}）"
    return f"COS Memory の [[projects]] に {project.slug} を登録（{paths.config}）"


def removal_marker(home: Path, root: Path) -> Path:
    digest = hashlib.sha256(os.fsencode(str(root.resolve()))).hexdigest()
    return registry(home) / ".removed" / f"{digest}.disabled"


def adopt(home: Path, cwd: Path, slug: str | None = None, *, note: str = "",
          env: Mapping[str, str] | None = None) -> tuple[Project, list[str]]:
    """Register the root of a folder, mark it and allow it in COS Memory; the slug comes from the argument,
    then an existing marker, then the folder name, made unique against other registrations."""
    root = registration_root(cwd)
    slug = slug or free_slug(home, read_marker(root) or suggest_slug(root))
    if not SLUG.fullmatch(slug):
        raise ValueError(f"invalid project slug {slug!r}")
    workspace = workspace_dir(home, slug)
    if not os.path.lexists(workspace):
        install_scope(workspace, "project")
    project = register(home, root, slug, note=note)
    notes = [f"{root} を {slug} として登録（{project.registration}）"]
    memory_note = sync_memory(project, env)
    allowed = memory_projects(env)
    memory_id = in_memory(project, allowed) if allowed is not None else None
    try:
        written = mark(root, slug, memory_id=memory_id or "")
        if str(root / MARKER) not in written:
            notes.append(f"既存の {root / MARKER} は変更しない。不足項目は利用者が確認・追加する")
    except OSError as exc:
        notes.append(f"目印 {root / MARKER} を書けない（{exc}）。登録は有効")
    notes.append(memory_note)
    removal_marker(home, root).unlink(missing_ok=True)  # explicit re-registration clears the routing guard
    return project, notes


def ensure_marked(project: Project, env: Mapping[str, str] | None = None) -> str | None:
    """Add the marker to a registration made before markers existed; a marker naming another slug is kept."""
    if read_marker(project.root) is not None or (project.root / MARKER).exists() or not project.root.is_dir():
        return None
    try:
        allowed = memory_projects(env)
        memory_id = in_memory(project, allowed) if allowed is not None else None
        mark(project.root, project.slug, memory_id=memory_id or "")
    except OSError as exc:
        return f"目印 {project.root / MARKER} を書けない（{exc}）"
    return f"登録済みの {project.slug} に目印 {project.root / MARKER} を付けた"


def marker_state(project: Project) -> str | None:
    """How the marker disagrees with the registration; None when they agree."""
    found = read_marker(project.root)
    if found == project.slug:
        return None
    if found is None:
        return "目印なし（ルートで cos を打つと付く）" if not (project.root / MARKER).exists() else "目印を読めない"
    return f"目印の slug が {found}"


def unregister(home: Path, slug: str, env: Mapping[str, str] | None = None) -> list[str]:
    """Undo a registration, preserving the project file and backing up the registration.

    Learned knowledge and imported conversations stay in COS Memory; the generated workspace
    ~/.cos/projects/<slug>/ is kept too.
    """
    project = load(home, slug)
    disabled = removal_marker(home, project.root)
    disabled.parent.mkdir(parents=True, exist_ok=True)
    # Save bytes first (also when the registration is a symlink), without replacing an earlier backup.
    contents = project.registration.read_bytes()
    for n in range(10000):
        backup = disabled.parent / f"{slug}-{n}.md"
        try:
            with backup.open("xb") as output:
                output.write(contents)
            break
        except FileExistsError:
            continue
    else:
        raise ValueError("no free registration backup name")
    disabled.touch(exist_ok=True)
    project.registration.unlink()
    notes = [f"登録を解除し {backup} に退避（{project.root / MARKER} は保持）"]
    notes.append(remove_memory(project, env))
    notes.append("学習済みの知識と取り込んだ会話の記録は残す（消すなら cos knowledge revoke）")
    return notes


def remove_memory(project: Project, env: Mapping[str, str] | None = None) -> str:
    """Remove the [[projects]] entry named after the slug when it covers the root; any other is kept."""
    from cos_memory import project_access
    from cos_memory.config import ConfigError, resolve_paths
    allowed = memory_projects(env)
    if allowed is None:
        return "COS Memory の設定を読めないため [[projects]] は変更なし"
    if not any(pid == project.slug for pid, _ in allowed) or in_memory(project, [
            (pid, paths) for pid, paths in allowed if pid == project.slug]) is None:
        return f"COS Memory の [[projects]] に {project.slug}（{project.root}）は無い"
    config = resolve_paths(None if env is None else dict(env)).config
    try:
        project_access.remove(config, project.slug)
    except (ConfigError, OSError) as exc:
        return f"COS Memory の [[projects]] {project.slug} を消せない（{exc}）"
    return f"COS Memory の [[projects]] から {project.slug} を消した（{config}）"


def tree_index(project: Project, env: Mapping[str, str] | None = None) -> Path:
    """The project's conversation-tree entry; the layout is owned by COS Memory, so it may not exist yet."""
    if project.tree:
        return Path(project.tree).expanduser()
    environ = os.environ if env is None else env
    home = environ.get("COS_MEMORY_HOME") or str(Path(environ.get("HOME", str(Path.home()))) / ".cos-memory")
    return Path(home) / "conversation" / "projects" / project.slug / "index.md"


def worktrees(root: Path) -> list[str] | None:
    try:
        out = subprocess.run(["git", "-C", str(root), "worktree", "list", "--porcelain"],
                             text=True, capture_output=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return None
    return [line.removeprefix("worktree ") for line in out.splitlines() if line.startswith("worktree ")]


def task_workspaces(project: Project, env: Mapping[str, str] | None = None) -> list[Path] | None:
    """Task Workspaces whose project_ids name the slug or whose repos live under the root."""
    try:
        root = task_workspace.default_root(env)
    except ValueError:
        return None
    if not root.is_dir():
        return []
    found = []
    for workspace in sorted(root.iterdir()):
        try:
            record = json.loads((workspace / "task" / "index.yaml").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        repos = [Path(p) for p in (record.get("repos") or {}).values() if isinstance(p, str)]
        if project.slug in (record.get("project_ids") or []) or any(
                repo == project.root or repo.is_relative_to(project.root) for repo in repos):
            found.append(workspace)
    return found


def unverified(workspaces: list[Path]) -> int:
    count = 0
    for workspace in workspaces:
        task = workspace / "task"
        count += (task / "launch-pending.json").exists()
        count += sum(not (task / "returns" / f"{launch.stem}-verification.json").exists()
                     for launch in (task / "launches").glob("*.json"))
    return count


def ledger_queue(root: Path) -> list[str] | None:
    """Open items of the queue sections of .aidd/README.md, the first next step and the BACKLOG count."""
    try:
        text = (root / ".aidd" / "README.md").read_text(encoding="utf-8")
    except OSError:
        return None
    items, section, backlog = [], None, 0
    for line in text.splitlines():
        if line.startswith("## "):
            section = line[3:].strip()
            continue
        item = line.strip()
        if not item.startswith("- ") or item == "- なし":
            continue
        if section == "BACKLOG":
            backlog += 1
        elif section in QUEUE_SECTIONS:
            items.append(f"{section}: {item[2:]}")
        elif section == "次の一手" and not any(i.startswith("次の一手:") for i in items):
            items.insert(0, f"次の一手: {item[2:]}")
    return items + ([f"BACKLOG: {backlog} 件"] if backlog else [])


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


def workspace_dir(home: Path, slug: str) -> Path:
    return registry(home) / slug


def extension_rules(home: Path, project_root: Path | None = None) -> str:
    """Read legacy and current user rules in increasing precedence, without migrating them."""
    paths = [home / "AGENTS.cos.md"]
    if project_root is not None:
        paths.append(project_root / "AGENTS.cos.md")
    return "推奨・利用者拡張（あれば順に読み、後を優先）：" + " → ".join(f"`{path}`" for path in paths)


def prepare_workspace(home: Path, project: Project, env: Mapping[str, str] | None = None, *,
                      choice: str | None = None, interactive: bool = False) -> Path:
    """Create ~/.cos/projects/<slug>/ whose rule files point at the shared rules and the registration."""
    home = home.absolute()
    directory = workspace_dir(home, project.slug)
    directory.mkdir(parents=True, exist_ok=True)
    install_scope(directory, "project", choice=choice, interactive=interactive)
    return directory


def _write(path: Path, text: str) -> None:
    try:
        if path.read_text(encoding="utf-8") == text:
            return
    except OSError:
        pass
    path.write_text(text, encoding="utf-8")


def _listing(label: str, values: list[str] | None, empty: str) -> list[str]:
    if values is None:
        return [f"- {label}: {UNKNOWN}"]
    if not values:
        return [f"- {label}: {empty}"]
    shown = [f"  - {value}" for value in values[:MAX_ITEMS]]
    if len(values) > MAX_ITEMS:
        shown.append(f"  - …ほか {len(values) - MAX_ITEMS} 件")
    return [f"- {label}:"] + shown


def scope_prompt(home: Path, project: Project, env: Mapping[str, str] | None = None) -> str:
    home = Path(os.path.abspath(home))
    workspaces = task_workspaces(project, env)
    lines = [
        f"このセッションは {project.name}（{project.slug}）用の COS Orchestrator。",
        f"COS_HOME は {home}。作業ディレクトリは {workspace_dir(home, project.slug)}、登録 project root は {project.root}（別の場所）。"
        f"最初に {workspace_dir(home, project.slug) / 'AGENTS.md'} を読み、その指示に従う。"
        f"次に {home / 'AGENTS.cos.md'}、{project.root / 'AGENTS.cos.md'} があれば順に読み、登録 {Path(os.path.abspath(project.registration))} を読む。",
        f"プロジェクト前提 {project.root / MARKER}（{project_context_state(project, env)}）を読み、説明・Memory入口とID・skillsを確認する。"
        "欠落・破損・不足は確認不能。Memoryの権限は既存の [[projects]] が正本。"
        "skills は実体がルート内の通常ファイルと確認できたものだけ必要に応じて読む。範囲外・欠落・不明なパスは明示的な確認なしに読まない。共有skillsへ登録・コピーしない。",
        "",
        "担当範囲:",
        f"- ルート: {project.root}",
        *_listing("worktree", worktrees(project.root), "なし"),
        *_listing("Task Workspace", None if workspaces is None else [str(w) for w in workspaces], "なし"),
    ]
    return "\n".join(lines)


def overview(home: Path, sessions: dict[str, dict] | None, title_for, *,
             env: Mapping[str, str] | None = None, orca: str = "orca") -> str:
    """The global orchestrator's view of every registered project; each unknown reads 確認不能."""
    projects = registered(home)
    if not projects:
        return f"登録済みプロジェクト: なし（{registry(home)} に登録が無い）"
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
        workspaces = task_workspaces(project, env)
        pending = UNKNOWN if workspaces is None else f"{unverified(workspaces)} 件"
        queue = ledger_queue(project.root)
        lines += [f"## {project.name}（{project.slug}）", f"- ルート: {project.root}",
                  f"- 登録: {project.registration}", f"- プロジェクト用セッション: {session}",
                  f"- 未照合の委任: {pending}", f"- 最新の定期実行: {latest_run(project.root, runs)}"]
        lines += _listing("台帳のキュー", queue, "空") if queue is not None else [
            f"- 台帳のキュー: {UNKNOWN}（{project.root / '.aidd' / 'README.md'} を読めない）"]
    return "\n".join(lines)
