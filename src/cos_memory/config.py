"""設定の読込と検証（詳細設計 §5）。検証に失敗したら ConfigError（終了コード 2）。"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import tomllib
from dataclasses import dataclass
from pathlib import Path

from .providers import EFFORTS
from .util import normalize_cwd, normalize_path, path_within, sha256_hex

ENV_HOME = "COS_MEMORY_HOME"
LEGACY_ENV_HOME = "AI_COMPANION_HOME"  # 旧名（当面の互換として読む ENV_HOME を優先）
DEFAULT_HOME = "~/.cos"

SCOPES = ("project", "global")

# ソース名 → agent_kind（アダプタのある種類だけ）
SOURCE_KINDS = {"codex": "codex", "claude_code": "claude_code"}

DEFAULT_SOURCES = {
    "codex": {"enabled": True, "root": "~/.codex/sessions", "globs": ["**/rollout-*.jsonl"]},
    "claude_code": {
        "enabled": True,
        "root": "~/.claude/projects",
        "globs": ["*/*.jsonl", "*/*/subagents/agent-*.jsonl"],
    },
}

DEFAULT_INGEST = {
    "max_read_bytes": 8 * 1024 * 1024,
    "max_line_bytes": 4 * 1024 * 1024,
    "max_body_bytes": 4096,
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
class IngestDef:
    max_read_bytes: int
    max_line_bytes: int
    max_body_bytes: int


@dataclass(frozen=True)
class HerdrDef:
    enabled: bool
    command: str


@dataclass(frozen=True)
class ReviewDef:
    provider: str
    max_concurrent: int
    daily_token_budget: int
    judge_max_input_tokens: int
    review_max_input_tokens: int
    merge_max_input_tokens: int
    models: tuple[tuple[str, str], ...]
    effort: str = ""          # 空は実行役の既定

    def model(self, tier: str) -> str:
        if tier not in ("judge", "review", "merge"):
            raise ValueError(f"未知の review tier: {tier}")
        return dict(self.models)[tier]


@dataclass(frozen=True)
class ConversationDef:
    """[conversation]：会話木の入力元（明示指定のみ）と1行の上限。"""
    hermes_db: str | None = None          # 入力 DB の絶対パス（読み取り専用で開く）
    hermes_sources: tuple[str, ...] = ("local",)   # 取り込む sessions.source 提案値
    claude_jsonl: str | None = None       # 明示指定された管理役 JSONL のみ
    line_max_bytes: int = 512             # 葉・連結の1行の上限（作者の設計値 COS では未検証）
    schedule_sync_limit: int = 5           # schedule run の ct sync 上限


@dataclass(frozen=True)
class Config:
    timezone: str
    nice: int
    projects: tuple[ProjectDef, ...]
    access: str
    sources: tuple[SourceDef, ...]
    ingest: IngestDef
    herdr: HerdrDef
    review: ReviewDef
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

    def projects_hash(self) -> str:
        """projects の指紋（§7.1 の再評価に使う meta.projects_hash）。"""
        data = {"projects": [[p.id, sorted(p.paths), p.scope] for p in sorted(self.projects, key=lambda x: x.id)],
                "access": self.access}
        return sha256_hex(json.dumps(data, ensure_ascii=False, separators=(",", ":")))[:32]

    def resolve_project(self, cwd: object) -> tuple[ProjectDef, str] | None:
        """cwd を許可 project へ解決する。パス要素単位の前方一致・複数一致は最長一致（§7.1）。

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

    def log_project(self, agent_kind: str, native_id: str) -> ProjectDef | None:
        """cwd が無いログの project。フルアクセス時だけ ログの安定 ID ごとに別 project にする（paths は空）。"""
        if self.access != "full":
            return None
        return ProjectDef(log_project_id(agent_kind, native_id), (), "project")


def log_project_id(agent_kind: str, native_id: str) -> str:
    return "log-" + sha256_hex(f"{agent_kind}|{native_id}")[:16]


@dataclass(frozen=True)
class Paths:
    home: Path
    config: Path
    db: Path
    lock: Path
    redact_key: Path
    logs: Path
    projection: Path
    backups: Path


def home_override(environ) -> str | None:
    """環境変数で指定された home（無ければ None）。"""
    return environ.get(ENV_HOME) or environ.get(LEGACY_ENV_HOME)


def resolve_paths(env: dict | None = None) -> Paths:
    """$COS_MEMORY_HOME（既定 ~/.cos）から各パスを決める。明示された旧homeは旧ファイル名を保つ。"""
    environ = os.environ if env is None else env
    override = home_override(environ)
    raw = override or DEFAULT_HOME
    home = Path(os.path.abspath(os.path.expanduser(raw)))
    # Until `cos setup` performs the staged move, an existing legacy default is
    # still readable. Explicit overrides always retain their original layout.
    if override is None:
        legacy_home = Path(os.path.abspath(os.path.expanduser("~/.cos-memory")))
        if not (home / "cos.sqlite3").exists() and (legacy_home / "companion.sqlite3").exists():
            home = legacy_home
    # Explicit legacy home overrides and the compatibility fallback keep old filenames.
    legacy_layout = override is not None or home.name == ".cos-memory"
    return Paths(
        home=home,
        config=home / ("config.toml" if legacy_layout else "memory.toml"),
        db=home / ("companion.sqlite3" if legacy_layout else "cos.sqlite3"),
        lock=home / "lock",
        redact_key=home / "redact.key",
        logs=home / "logs",
        projection=home / "projection",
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
            raise ConfigError(f"COS_MEMORY_HOME を作成できない: {exc}") from None
    try:
        info = home.lstat()
    except FileNotFoundError:
        raise ConfigError("ホームディレクトリが無い（先に init を実行する）") from None
    except OSError as exc:
        raise ConfigError(f"COS_MEMORY_HOME を確認できない: {exc}") from None
    if stat.S_ISLNK(info.st_mode):
        raise ConfigError("COS_MEMORY_HOME はシンボリックリンクにできない")
    if not stat.S_ISDIR(info.st_mode):
        raise ConfigError("COS_MEMORY_HOME はディレクトリでなければならない")
    if hasattr(os, "getuid") and info.st_uid != os.getuid():
        raise ConfigError("COS_MEMORY_HOME の所有者が現在のユーザーではない")
    if info.st_mode & 0o077:
        raise ConfigError("COS_MEMORY_HOME に group/other 権限がある（内容を確認して mode 0700 にする）")


def _table(data: dict, key: str, where: str = "") -> dict:
    value = data.get(key, {})
    if not isinstance(value, dict):
        raise ConfigError(f"[{where}{key}] は表（テーブル）でなければならない")
    return value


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
    general = _table(data, "general")
    timezone = general.get("timezone", "Asia/Tokyo")
    if not isinstance(timezone, str) or not timezone:
        raise ConfigError("general.timezone は文字列でなければならない")

    nice = general.get("nice", 10)
    if isinstance(nice, bool) or not isinstance(nice, int) or not 0 <= nice <= 19:
        raise ConfigError(f"general.nice は 0..19 の整数でなければならない: {nice!r}")
    projects = _parse_projects(data, require_projects)
    access_table = _table(data, "access")
    access = access_table.get("mode", "registered")
    if access not in ("registered", "full"):
        raise ConfigError("access.mode は 'registered' / 'full' のいずれか")
    sources = _parse_sources(data)
    ingest = _parse_ingest(data)

    herdr_table = _table(data, "herdr")
    herdr = HerdrDef(
        enabled=_bool(herdr_table, "enabled", True, "herdr."),
        command=_str(herdr_table, "command", "herdr", "herdr."),
    )
    review = _parse_review(data)
    conversation = _parse_conversation(data)
    return Config(timezone=timezone, nice=nice, projects=projects, access=access, sources=sources, ingest=ingest,
                  herdr=herdr, review=review, conversation=conversation)


def _parse_conversation(data: dict) -> ConversationDef:
    table = _table(data, "conversation")
    raw_db = table.get("hermes_db")
    hermes_db = None
    if raw_db is not None:
        if not isinstance(raw_db, str) or not raw_db.strip():
            raise ConfigError("conversation.hermes_db は空でない文字列でなければならない")
        hermes_db = os.path.abspath(os.path.expanduser(raw_db))
    raw_claude = table.get("claude_jsonl")
    claude_jsonl = None
    if raw_claude is not None:
        if not isinstance(raw_claude, str) or not raw_claude.strip():
            raise ConfigError("conversation.claude_jsonl は空でない文字列でなければならない")
        claude_jsonl = os.path.abspath(os.path.expanduser(raw_claude))
    sources = table.get("hermes_sources", list(ConversationDef.hermes_sources))
    if not isinstance(sources, list) or not sources or not all(isinstance(x, str) and x.strip() for x in sources):
        raise ConfigError("conversation.hermes_sources は空でない文字列の配列でなければならない")
    return ConversationDef(
        hermes_db=hermes_db,
        hermes_sources=tuple(dict.fromkeys(sources)),
        claude_jsonl=claude_jsonl,
        line_max_bytes=_positive_int(table, "line_max_bytes", ConversationDef.line_max_bytes, "conversation."),
        schedule_sync_limit=_positive_int(table, "schedule_sync_limit", ConversationDef.schedule_sync_limit, "conversation."),
    )


def _parse_review(data: dict) -> ReviewDef:
    table = _table(data, "review")
    provider = table.get("provider", "none")
    if not isinstance(provider, str) or provider not in ("none", "fake", "pi", "codex", "claude", "apple-fm"):
        raise ConfigError("review.provider は 'none' / 'fake' / 'pi' / 'codex' / 'claude' / 'apple-fm' のいずれか")
    effort = table.get("effort", "")
    if not isinstance(effort, str) or (effort and not effort.strip()):
        raise ConfigError("review.effort は空または空白でない文字列でなければならない")
    if effort and provider in EFFORTS and effort not in EFFORTS[provider]:
        raise ConfigError(f"review.effort は {provider} では {' / '.join(EFFORTS[provider])} のいずれか")
    limits = {name: _positive_int(table, name, default, "review.") for name, default in (
        ("max_concurrent", 1), ("daily_token_budget", 200000), ("judge_max_input_tokens", 1500),
        ("review_max_input_tokens", 4000), ("merge_max_input_tokens", 12000),
    )}
    models_table = _table(table, "models", "review.")
    models = []
    for tier in ("judge", "review", "merge"):
        value = models_table.get(tier, "")
        if not isinstance(value, str) or (value and not value.strip()):
            raise ConfigError(f"review.models.{tier} は空または空白でない文字列でなければならない")
        models.append((tier, value))
    unknown = set(models_table) - {"judge", "review", "merge"}
    if unknown:
        raise ConfigError(f"未知の review.models tier: {sorted(unknown)}")
    return ReviewDef(provider=provider, **limits, models=tuple(models), effort=effort)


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

    if not projects and require_projects:  # projects.paths が 1 つもない場合は起動を拒否（§5.1）
        raise ConfigError("[[projects]] の paths が 1 つもない（許可する project を config.toml に定義する）")
    return tuple(projects)


def _parse_sources(data: dict) -> tuple[SourceDef, ...]:
    table = _table(data, "sources")
    unknown = set(table) - set(SOURCE_KINDS)
    if unknown:
        raise ConfigError(f"未知のソース: {sorted(unknown)}（使えるのは {sorted(SOURCE_KINDS)}）")

    sources: list[SourceDef] = []
    for name, kind in SOURCE_KINDS.items():
        defaults = DEFAULT_SOURCES[name]
        section = table.get(name, {})
        if not isinstance(section, dict):
            raise ConfigError(f"[sources.{name}] は表でなければならない")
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
            enabled=_bool(section, "enabled", True, where),
            root=root,
            globs=tuple(globs),
        ))
    return tuple(sources)


def _parse_ingest(data: dict) -> IngestDef:
    table = _table(data, "ingest")
    ingest = IngestDef(
        max_read_bytes=_positive_int(table, "max_read_bytes", DEFAULT_INGEST["max_read_bytes"], "ingest."),
        max_line_bytes=_positive_int(table, "max_line_bytes", DEFAULT_INGEST["max_line_bytes"], "ingest."),
        max_body_bytes=_positive_int(table, "max_body_bytes", DEFAULT_INGEST["max_body_bytes"], "ingest."),
    )
    if ingest.max_line_bytes > ingest.max_read_bytes:  # §5.1
        raise ConfigError(
            f"ingest.max_line_bytes（{ingest.max_line_bytes}）が ingest.max_read_bytes（{ingest.max_read_bytes}）を超えている"
        )
    return ingest


def load_config(path: Path, *, require_projects: bool = True) -> Config:
    """記憶設定を読んで検証する。"""
    try:
        with open(path, "rb") as fh:
            data = tomllib.load(fh)
    except FileNotFoundError:
        raise ConfigError(f"{Path(path).name} が無い（先に init を実行する）") from None
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{Path(path).name} を解析できない: {exc}") from None
    except OSError as exc:
        raise ConfigError(f"{Path(path).name} を読めない: {exc.strerror}") from None
    return parse_config(data, require_projects=require_projects)


CONFIG_TEMPLATE = """\
# cos-memory の設定（init が作成した雛形）。詳細は docs/memory/detailed-design-v1.0.md §5.1
[general]
timezone = "Asia/Tokyo"
nice = 10                       # learning/review 開始時に一度適用する唯一の優先度設定（0..19）

# 取り込む project。この配下の cwd を持つログだけを取り込む（`~` 展開・正規化・パス要素単位の前方一致）
# 既定では何も許可しない。下の例のコメントを外して id と paths を自分の project に編集する（編集するまで discover 等は拒否される）
# [[projects]]
# id = "my-project"
# paths = ["~/src/my-project"]
# scope = "project"             # project / global の共有可否は承認時に判定

[sources.codex]
enabled = true
root = "~/.codex/sessions"
globs = ["**/rollout-*.jsonl"]

[sources.claude_code]
enabled = true
root = "~/.claude/projects"
globs = ["*/*.jsonl", "*/*/subagents/agent-*.jsonl"]   # セッションとサブエージェント

[ingest]
max_read_bytes = 8388608        # 1 回の取込で読む上限（8 MiB）`ingest --max-bytes` で上書き
max_line_bytes = 4194304        # 1 行の上限 超える行は quarantine（oversize）
max_body_bytes = 4096           # P1：本文を切り詰める上限

[herdr]
enabled = true
command = "herdr"

[review]
provider = "pi"                 # none / pi / codex / claude / apple-fm（learn が呼ぶ実行役 init だけでは何も送らない learn --provider --model --effort で1回だけ上書き）
# effort = "low"                # 未設定は実行役の既定（pi は medium・codex は low claude は指定なし apple-fm は off）
max_concurrent = 1
daily_token_budget = 200000     # 未検証 placeholder。料金・支出上限の根拠にしない
judge_max_input_tokens = 1500
review_max_input_tokens = 4000
merge_max_input_tokens = 12000

[review.models]
judge = ""
review = "openai/gpt-6-luna"   # 実行役の既定モデルを使うときは空にする
merge = ""

[mask]
max_lines = 40
max_bytes = 4096

[curator]
stale_days = 90

# 会話木（COS Memory）。入力元は明示指定したものだけを取り込む
# [conversation]
# hermes_db = "<管理役の DB のパス>"
# claude_jsonl = "<管理役の Claude Code JSONL のパス>"
# hermes_sources = ["local"]    # 取り込む sessions.source
# line_max_bytes = 512          # 葉・連結の1行の上限
# schedule_sync_limit = 5       # schedule run の ct sync 上限（1 以上）
"""
