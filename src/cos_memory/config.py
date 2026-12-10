"""memory.toml の読込と検証。知らない表・項目も含めて 検証に失敗したら ConfigError（終了コード 2）。"""

from __future__ import annotations

import os
import stat
import subprocess
import tomllib
from dataclasses import dataclass
from pathlib import Path

from .util import normalize_cwd, normalize_path, path_within, sha256_hex

ENV_HOME = "COS_HOME"
DEFAULT_HOME = "~/.cos"

SCOPES = ("project", "global")

# ソース名 → agent_kind（アダプタのある種類だけ）
SOURCE_KINDS = {"codex": "codex", "claude_code": "claude_code", "antigravity": "antigravity"}

DEFAULT_SOURCES = {
    "codex": {"enabled": True, "root": "~/.codex/sessions", "globs": ["**/rollout-*.jsonl"]},
    "claude_code": {
        "enabled": True,
        "root": "~/.claude/projects",
        "globs": ["*/*.jsonl", "*/*/subagents/agent-*.jsonl"],
    },
    "antigravity": {
        "enabled": True,
        "root": "~/.gemini/antigravity-cli/brain",
        "globs": ["*/.system_generated/logs/transcript.jsonl"],
    },
}


class ConfigError(Exception):
    """設定の誤り（終了コード 2）。"""


@dataclass(frozen=True)
class ProjectDef:
    id: str
    paths: tuple[str, ...]  # 正規化済みの絶対パス
    scope: str


@dataclass(frozen=True)
class SourceDef:
    name: str
    agent_kind: str
    enabled: bool
    root: str  # 正規化済みの絶対パス
    globs: tuple[str, ...]


@dataclass(frozen=True)
class ReviewDef:
    """[review]：learn の 1 日のトークン上限と 1 回の入力の上限。"""
    daily_token_budget: int = 200000
    review_max_input_tokens: int = 4000


@dataclass(frozen=True)
class ConversationDef:
    """[conversation]：Hermes の会話 DB（読み取り専用で開く）と 取り込む sessions.source。"""
    hermes_db: str | None = None
    hermes_sources: tuple[str, ...] = ("local",)


@dataclass(frozen=True)
class Config:
    timezone: str
    projects: tuple[ProjectDef, ...]
    access: str
    sources: tuple[SourceDef, ...]
    review: ReviewDef = ReviewDef()
    conversation: ConversationDef = ConversationDef()

    def source(self, agent_kind: str) -> SourceDef | None:
        for s in self.sources:
            if s.agent_kind == agent_kind:
                return s
        return None

    def enabled_kinds(self) -> tuple[str, ...]:
        return tuple(s.agent_kind for s in self.sources if s.enabled)

    def project_ids(self) -> tuple[str, ...]:
        return tuple(p.id for p in self.projects)

    def resolve_project(self, cwd: object) -> tuple[ProjectDef, str] | None:
        """cwd を許可 project へ解決する。パス要素単位の前方一致・複数一致は最長一致。

        戻り値は (project, 正規化した cwd)。解決できなければ None。
        """
        norm = normalize_cwd(cwd)
        if norm is None:
            return None
        best: tuple[int, ProjectDef] | None = None
        for project in self.projects:
            for root in project.paths:
                if path_within(norm, root) and (best is None or len(root) > best[0]):
                    best = (len(root), project)
        if best is None:
            if self.access != "full":
                return None
            root = _full_project_root(norm) or norm   # root 不明は正規化 cwd ごとに別 project
            pid = "project-" + sha256_hex(root)[:16]
            conflict = next((p for p in self.projects if p.id == pid and root not in p.paths), None)
            if conflict:
                raise ConfigError(f"フルアクセス project ID が既存登録と衝突: {pid}")
            if any(root in p.paths for p in self.projects):
                registered = next(p for p in self.projects if root in p.paths)
                return registered, norm
            return ProjectDef(pid, (root,), "project"), norm
        return best[1], norm


@dataclass(frozen=True)
class Paths:
    home: Path
    config: Path
    db: Path
    lock: Path
    redact_key: Path
    logs: Path
    backups: Path


def resolve_paths(env: dict | None = None) -> Paths:
    """$COS_HOME（既定 ~/.cos）から各パスを決める。"""
    environ = os.environ if env is None else env
    raw = environ.get(ENV_HOME) or str(Path(environ.get("HOME", str(Path.home()))) / ".cos")
    home = Path(os.path.abspath(os.path.expanduser(raw)))
    return Paths(
        home=home,
        config=home / "memory.toml",
        db=home / "cos.sqlite3",
        lock=home / "lock",
        redact_key=home / "redact.key",
        logs=home / "logs",
        backups=home / "backups",
    )


def validate_home(home: Path, *, create: bool = False) -> None:
    """専用 home の実体・所有者・権限を検証する。既存権限は自動変更しない。"""
    home = Path(home)
    if create and not home.exists() and not home.is_symlink():
        try:
            home.mkdir(parents=True, mode=0o700)
            os.chmod(home, 0o700)
        except FileExistsError:
            pass
        except OSError as exc:
            raise ConfigError(f"COS_HOME を作成できない: {exc}") from None
    try:
        info = home.lstat()
    except FileNotFoundError:
        raise ConfigError(f"ホームディレクトリ {home} が無い（docs/orchestrator/cos-orchestrator-setup.md を参照）") from None
    except OSError as exc:
        raise ConfigError(f"COS_HOME を確認できない: {exc}") from None
    if stat.S_ISLNK(info.st_mode):
        raise ConfigError("COS_HOME はシンボリックリンクにできない")
    if not stat.S_ISDIR(info.st_mode):
        raise ConfigError("COS_HOME はディレクトリでなければならない")
    if hasattr(os, "getuid") and info.st_uid != os.getuid():
        raise ConfigError("COS_HOME の所有者が現在のユーザーではない")
    if info.st_mode & 0o077:
        raise ConfigError("COS_HOME に group/other 権限がある（内容を確認して mode 0700 にする）")


def _known(table: dict, allowed, where: str) -> dict:
    unknown = sorted(set(table) - set(allowed))
    if unknown:
        raise ConfigError(f"{where} に知らない項目がある: {', '.join(unknown)}（使えるのは {', '.join(allowed)}）")
    return table


def _table(data: dict, key: str, allowed) -> dict:
    value = data.get(key, {})
    if not isinstance(value, dict):
        raise ConfigError(f"[{key}] は表（テーブル）でなければならない")
    return _known(value, allowed, f"[{key}]")


def _positive_int(table: dict, key: str, default: int, where: str) -> int:
    value = table.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ConfigError(f"{where}{key} は 1 以上の整数でなければならない: {value!r}")
    return value


def _bool(table: dict, key: str, default: bool, where: str) -> bool:
    value = table.get(key, default)
    if not isinstance(value, bool):
        raise ConfigError(f"{where}{key} は真偽値でなければならない: {value!r}")
    return value


def _str(table: dict, key: str, default: str, where: str) -> str:
    value = table.get(key, default)
    if not isinstance(value, str) or not value:
        raise ConfigError(f"{where}{key} は空でない文字列でなければならない: {value!r}")
    return value


def _full_project_root(cwd: str) -> str | None:
    """Git root か project marker のある最上位フォルダ。見つからなければ None。"""
    resolved = str(Path(cwd).resolve())
    try:
        result = subprocess.run(["git", "-C", resolved, "rev-parse", "--show-toplevel"],
                                capture_output=True, text=True, timeout=3, check=False)
        if result.returncode == 0 and result.stdout.strip():
            return str(Path(result.stdout.strip()).resolve())
    except (OSError, subprocess.SubprocessError):
        pass
    markers = ("pyproject.toml", "package.json", "Cargo.toml", "go.mod", "pom.xml",
               "build.gradle", "composer.json", "Gemfile", "setup.py", "Makefile", ".project")
    current = Path(resolved)
    for parent in (current, *current.parents):
        if any((parent / marker).is_file() for marker in markers):
            return str(parent)
    return None


def parse_config(data: dict, *, require_projects: bool = True) -> Config:
    """tomllib で読んだ辞書を検証して Config にする。"""
    _known(data, ("general", "projects", "access", "sources", "review", "conversation"), "memory.toml")
    timezone = _str(_table(data, "general", ("timezone",)), "timezone", "Asia/Tokyo", "general.")
    projects = _parse_projects(data, require_projects)
    access = _table(data, "access", ("mode",)).get("mode", "registered")
    if access not in ("registered", "full"):
        raise ConfigError("access.mode は 'registered' / 'full' のいずれか")
    review = _table(data, "review", ("daily_token_budget", "review_max_input_tokens"))
    return Config(
        timezone=timezone, projects=projects, access=access, sources=_parse_sources(data),
        review=ReviewDef(**{key: _positive_int(review, key, getattr(ReviewDef, key), "review.")
                            for key in ("daily_token_budget", "review_max_input_tokens")}),
        conversation=_parse_conversation(data))


def _parse_conversation(data: dict) -> ConversationDef:
    table = _table(data, "conversation", ("hermes_db", "hermes_sources"))
    raw_db = table.get("hermes_db")
    hermes_db = None
    if raw_db is not None:
        if not isinstance(raw_db, str) or not raw_db.strip():
            raise ConfigError("conversation.hermes_db は空でない文字列でなければならない")
        hermes_db = os.path.abspath(os.path.expanduser(raw_db))
    sources = table.get("hermes_sources", list(ConversationDef.hermes_sources))
    if not isinstance(sources, list) or not sources or not all(isinstance(x, str) and x.strip() for x in sources):
        raise ConfigError("conversation.hermes_sources は空でない文字列の配列でなければならない")
    return ConversationDef(hermes_db=hermes_db, hermes_sources=tuple(dict.fromkeys(sources)))


def _parse_projects(data: dict, require_projects: bool = True) -> tuple[ProjectDef, ...]:
    raw = data.get("projects", [])
    if not isinstance(raw, list) or not all(isinstance(p, dict) for p in raw):
        raise ConfigError("[[projects]] は表の配列でなければならない")

    projects: list[ProjectDef] = []
    seen_ids: set[str] = set()
    owner_of_path: dict[str, str] = {}
    for index, item in enumerate(raw, start=1):
        pid = item.get("id")
        if not isinstance(pid, str) or not pid.strip():
            raise ConfigError(f"[[projects]] #{index}: id は空でない文字列でなければならない")
        if pid in seen_ids:
            raise ConfigError(f"[[projects]] の id が重複している: {pid}")
        seen_ids.add(pid)
        _known(item, ("id", "paths", "scope"), f"[[projects]] {pid}")

        scope = item.get("scope", "project")
        if scope not in SCOPES:
            raise ConfigError(f"[[projects]] {pid}: scope は {SCOPES} のいずれか: {scope!r}")

        paths_raw = item.get("paths")
        if not isinstance(paths_raw, list) or not paths_raw or not all(isinstance(p, str) and p for p in paths_raw):
            raise ConfigError(f"[[projects]] {pid}: paths は空でない文字列の配列でなければならない")
        normalized: list[str] = []
        for raw_path in paths_raw:
            try:
                norm = normalize_path(raw_path)
            except ValueError as exc:
                raise ConfigError(f"[[projects]] {pid}: {exc}") from None
            owner = owner_of_path.get(norm)
            if owner is not None and owner != pid:
                raise ConfigError(f"同じ正規化パスを複数の project が持つ: {norm}（{owner} と {pid}）")
            owner_of_path[norm] = pid
            if norm not in normalized:
                normalized.append(norm)
        projects.append(ProjectDef(id=pid, paths=tuple(normalized), scope=scope))

    if not projects and require_projects:
        raise ConfigError("[[projects]] の paths が 1 つもない（memory.toml に許可する project を定義する。参照: docs/orchestrator/cos-orchestrator-setup.md）")
    return tuple(projects)


def _parse_sources(data: dict) -> tuple[SourceDef, ...]:
    table = _table(data, "sources", tuple(SOURCE_KINDS))

    sources: list[SourceDef] = []
    for name, kind in SOURCE_KINDS.items():
        defaults = DEFAULT_SOURCES[name]
        section = table.get(name, {})
        if not isinstance(section, dict):
            raise ConfigError(f"[sources.{name}] は表でなければならない")
        _known(section, ("enabled", "root", "globs"), f"[sources.{name}]")
        where = f"sources.{name}."
        root_raw = _str(section, "root", defaults["root"], where)
        try:
            root = normalize_path(root_raw)
        except ValueError as exc:
            raise ConfigError(f"{where}root: {exc}") from None
        globs = section.get("globs", defaults["globs"])
        if not isinstance(globs, list) or not globs or not all(isinstance(g, str) and g for g in globs):
            raise ConfigError(f"{where}globs は空でない文字列の配列でなければならない")
        for g in globs:
            if g.startswith("/") or ".." in g.split("/"):
                raise ConfigError(f"{where}globs は root からの相対パターンでなければならない: {g!r}")
        sources.append(SourceDef(
            name=name,
            agent_kind=kind,
            enabled=_bool(section, "enabled", defaults["enabled"], where),
            root=root,
            globs=tuple(globs),
        ))
    return tuple(sources)


def load_config(path: Path, *, require_projects: bool = True) -> Config:
    """記憶設定を読んで検証する。"""
    try:
        with open(path, "rb") as fh:
            data = tomllib.load(fh)
    except FileNotFoundError:
        raise ConfigError(f"{path} が無い（docs/orchestrator/cos-orchestrator-setup.md を参照して作成してください）") from None
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{Path(path).name} を解析できない: {exc}") from None
    except OSError as exc:
        raise ConfigError(f"{Path(path).name} を読めない: {exc.strerror}") from None
    return parse_config(data, require_projects=require_projects)
