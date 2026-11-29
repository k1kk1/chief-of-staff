"""Claude Code の SessionStart フック（AIDD-051）：公開中の project 知識を起動時の文脈へ渡す。

`hook context claude` は何があっても標準出力に何も出さず終了コード 0 で終える（DB は読み取り専用・移行なし・ロックなし）。
`hook install / uninstall claude` は <project>/.claude/settings.local.json の自分のフックだけを足す・外す。
"""

from __future__ import annotations

import json
import os
import select
import shlex
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

from . import session_start as ss
from .config import ENV_HOME, ConfigError, home_override, load_config, resolve_paths
from .store.migrate import SCHEMA_VERSION, current_version
from .util import installed_script

MARKER = "cos_memory hook context claude"
INSTALLED_MARKER = "cos hook context claude"
LEGACY_INSTALLED_MARKER = "cos-memory hook context claude"  # 廃止前の登録分を認識して安全に解除する
MATCHER = "startup|clear|compact"
HOOK_TIMEOUT = 10
MAX_CONTEXT_CHARS = 9000
MAX_STDIN_BYTES = 1_000_000
STDIN_DEADLINE_S = 1.5
SETTINGS_REL = Path(".claude") / "settings.local.json"


# --- hook context claude --------------------------------------------------------------------------

def _read_stdin_data(deadline_s: float = STDIN_DEADLINE_S) -> dict:
    """SessionStart JSON を短い期限で読み取る。"""
    try:
        fd = sys.stdin.fileno()
    except (AttributeError, ValueError, OSError):      # 差し替えられた stdin（fileno なし）
        raw = sys.stdin.read(MAX_STDIN_BYTES)
        raw = raw.encode("utf-8") if isinstance(raw, str) else raw
        try:
            value = json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else raw)
            return value if isinstance(value, dict) else {}
        except (ValueError, UnicodeDecodeError):
            return {}
    if os.isatty(fd):
        return {}
    end = time.monotonic() + deadline_s
    buf = b""
    while len(buf) < MAX_STDIN_BYTES:
        left = end - time.monotonic()
        if left <= 0:
            break
        ready, _, _ = select.select([fd], [], [], left)
        if not ready:
            break
        chunk = os.read(fd, 65536)
        if not chunk:
            break
        buf += chunk
        try:
            value = json.loads(buf.decode("utf-8"))
            if isinstance(value, dict):
                return value
        except (ValueError, UnicodeDecodeError):
            pass
    try:
        value = json.loads(buf.decode("utf-8"))
        return value if isinstance(value, dict) else {}
    except (ValueError, UnicodeDecodeError):
        return {}


def _read_hook_data() -> dict:
    try:
        return _read_stdin_data()
    except Exception:  # noqa: BLE001
        return {}


def _newest_first(conn: sqlite3.Connection, items: list[tuple[str, str, str]]) -> list[tuple[str, str, str]]:
    """公開中の版の作成日時が新しい順（同時刻は id の降順）。"""
    created: dict[str, str] = {}
    for row in conn.execute("SELECT memory_id AS id, MAX(created_at) AS t FROM memory_entries WHERE status='published' GROUP BY memory_id"):
        created[row["id"]] = row["t"] or ""
    for row in conn.execute("SELECT skill_id AS id, MAX(created_at) AS t FROM skill_versions WHERE status='published' GROUP BY skill_id"):
        created[row["id"]] = row["t"] or ""
    return sorted(items, key=lambda it: (created.get(it[1], ""), it[1]), reverse=True)


def compose_context(project_id: str, items, origins, unc, limit: int = MAX_CONTEXT_CHARS) -> str:
    """知識 1 件（未確認の行を含む）の単位で limit 文字まで入れ 省いた件数を末尾に 1 行書く。"""
    header = ss.build_instructions(project_id, [], origins, unc)
    reserve = 60                      # 省略の 1 行の分
    text = header
    omitted = 0
    for item in items:
        block = ss.build_instructions(project_id, [item], origins, unc)[len(header):]
        if len(text) + len(block) + reserve <= limit:
            text += block
        else:
            omitted += 1
    if omitted:
        text += f"（文字数の上限のため {omitted} 件を省略）\n"
    return text


def build_context(cwd: str) -> str | None:
    paths = resolve_paths()
    cfg = load_config(paths.config)
    hit = cfg.resolve_project(cwd)
    if hit is None or not paths.db.exists():
        return None
    conn = sqlite3.connect(f"file:{paths.db}?mode=ro", uri=True, timeout=1.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA query_only=ON")
        if current_version(conn) != SCHEMA_VERSION:
            return None
        project_id = hit[0].id
        items = _newest_first(conn, ss.published_items(conn, project_id))
        if not items:
            return None
        text = compose_context(project_id, items, ss.origin_labels(conn, items), ss.uncertainty_labels(conn, items))
    finally:
        conn.close()
    return text


def run_context() -> int:
    """標準出力は成功時の JSON 1 行だけ。例外は全て握りつぶし 終了コード 0。"""
    try:
        hook_data = _read_hook_data()
        from .conversation.claude_sessions import register
        register(resolve_paths().home, hook_data, os.environ.get("ORCA_AGENT_SESSION_ID"))
        cwd = hook_data.get("cwd") if isinstance(hook_data.get("cwd"), str) else os.getcwd()
        text = build_context(cwd)
        if text:
            out = {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}}
            data = (json.dumps(out, ensure_ascii=False) + "\n").encode("utf-8")
            sys.stdout.buffer.write(data)
            sys.stdout.buffer.flush()
    except BaseException:  # noqa: BLE001 どんな失敗でも Claude Code の起動を妨げない
        pass
    return 0


# --- hook install / uninstall -----------------------------------------------------------------------

def hook_command() -> str:
    script = installed_script()
    parts = [] if script else [f"PYTHONPATH={shlex.quote(str(Path(__file__).resolve().parent.parent))}"]
    home = home_override(os.environ)
    if home:
        parts.append(f"{ENV_HOME}={shlex.quote(home)}")
    parts += [shlex.quote(script)] if script else [shlex.quote(sys.executable), "-m", "cos_memory"]
    parts += ["hook", "context", "claude"]
    return " ".join(parts)


def _settings_path(project_dir: str | None) -> Path:
    base = Path(os.path.abspath(os.path.expanduser(project_dir or os.getcwd())))
    if not base.is_dir():
        raise ConfigError(f"フォルダが無い: {base}")
    return base / SETTINGS_REL


def _load_settings(path: Path, *, must_exist: bool) -> dict | None:
    if path.parent.is_symlink() or path.is_symlink():
        raise ConfigError(f"シンボリックリンクのため変更しない: {path}")
    if not path.exists():
        if must_exist:
            return None
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ConfigError(f"{path} を JSON として読めない（変更しない）") from None
    if not isinstance(data, dict):
        raise ConfigError(f"{path} が JSON のオブジェクトでない（変更しない）")
    return data


def _is_own(hook: object) -> bool:
    command = hook.get("command") if isinstance(hook, dict) else None
    return isinstance(command, str) and any(marker in command for marker in
                                             (MARKER, INSTALLED_MARKER, LEGACY_INSTALLED_MARKER))


def _session_list(data: dict, path: Path) -> list | None:
    hooks = data.get("hooks")
    if hooks is None:
        return None
    if not isinstance(hooks, dict):
        raise ConfigError(f"{path} の hooks の型が想定外（変更しない）")
    lst = hooks.get("SessionStart")
    if lst is None:
        return None
    if not isinstance(lst, list):
        raise ConfigError(f"{path} の hooks.SessionStart の型が想定外（変更しない）")
    for entry in lst:
        if not isinstance(entry, dict) or not isinstance(entry.get("hooks", []), list):
            raise ConfigError(f"{path} の hooks.SessionStart の要素の型が想定外（変更しない）")
    return lst


def _strip_own(lst: list) -> tuple[list, int | None, int]:
    """自分のフックを除いた一覧・最初に見つけた位置・除いた数。空になった要素は取り除く。"""
    out: list = []
    first: int | None = None
    removed = 0
    for entry in lst:
        hooks = entry.get("hooks", [])
        kept = [h for h in hooks if not _is_own(h)]
        if len(kept) != len(hooks):
            removed += len(hooks) - len(kept)
            if first is None:
                first = len(out)
            if not kept:
                continue
            entry = dict(entry, hooks=kept)
        out.append(entry)
    return out, first, removed


def _write_atomic(path: Path, data: dict) -> None:
    path.parent.mkdir(exist_ok=True)
    try:
        mode = path.stat().st_mode & 0o7777
    except FileNotFoundError:
        mode = 0o600
    fd, tmp = tempfile.mkstemp(prefix=".settings.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def install(project_dir: str | None) -> Path:
    path = _settings_path(project_dir)
    paths = resolve_paths()
    cfg = load_config(paths.config)
    if cfg.resolve_project(str(path.parent.parent)) is None:
        raise ConfigError("このフォルダは許可 project に含まれない（config の paths を確認する）")
    data = _load_settings(path, must_exist=False) or {}
    lst = _session_list(data, path) or []
    rest, first, _ = _strip_own(lst)
    entry = {"matcher": MATCHER, "hooks": [{"type": "command", "command": hook_command(), "timeout": HOOK_TIMEOUT}]}
    rest.insert(len(rest) if first is None else min(first, len(rest)), entry)
    hooks = data.get("hooks") if isinstance(data.get("hooks"), dict) else {}
    hooks["SessionStart"] = rest
    data["hooks"] = hooks
    _write_atomic(path, data)
    return path


def uninstall(project_dir: str | None) -> tuple[Path, bool]:
    path = _settings_path(project_dir)
    data = _load_settings(path, must_exist=True)
    if data is None:
        return path, False
    lst = _session_list(data, path)
    if lst is None:
        return path, False
    rest, _, removed = _strip_own(lst)
    if not removed:
        return path, False
    if rest:
        data["hooks"]["SessionStart"] = rest
    else:
        del data["hooks"]["SessionStart"]
        if not data["hooks"]:
            del data["hooks"]
    _write_atomic(path, data)
    return path, True
