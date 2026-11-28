"""Safe, conservative edits to project/access settings in config.toml."""
from __future__ import annotations

import json
import os
import re
import tempfile
import tomllib
from pathlib import Path

from .config import ConfigError, parse_config
from .util import normalize_path

_HEADER = re.compile(r"^\s*\[\[projects\]\]\s*(?:#.*)?$")
_TABLE = re.compile(r"^\s*\[[^[]")


def _load(path: Path) -> tuple[str, dict]:
    try:
        text = path.read_text(encoding="utf-8")
        data = tomllib.loads(text)
    except (OSError, UnicodeError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"config.toml を安全に更新できない: {type(exc).__name__}") from None
    return text, data


def _save(path: Path, text: str) -> None:
    if path.is_symlink():
        raise ConfigError("config.toml がシンボリックリンクのため更新拒否")
    try:
        parsed = tomllib.loads(text)
        parse_config(parsed, require_projects=False)
    except (tomllib.TOMLDecodeError, ConfigError) as exc:
        raise ConfigError(f"更新後の config.toml が不正: {exc}") from None
    mode = path.stat().st_mode & 0o777
    fd, temp_name = tempfile.mkstemp(prefix=".config.toml.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temp_name, mode)
        os.replace(temp_name, path)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def add(path: Path, project_id: str, paths: list[str]) -> None:
    text, data = _load(path)
    cfg = parse_config(data, require_projects=False)
    if any(p.id == project_id for p in cfg.projects):
        raise ConfigError(f"project ID は既に登録されている: {project_id}")
    normalized = [normalize_path(p) for p in paths]
    if len(set(normalized)) != len(normalized):
        raise ConfigError("同じ project path が複数指定されている")
    if not normalized:
        raise ConfigError("project path が必要")
    for project in cfg.projects:
        if set(normalized) & set(project.paths):
            raise ConfigError("登録済み project と同一の path がある")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", project_id):
        raise ConfigError("project ID は英数字・._- の1〜64文字")
    addition = "\n[[projects]]\nid = " + json.dumps(project_id) + "\npaths = " + json.dumps(normalized) + '\nscope = "project"\n'
    _save(path, text.rstrip() + "\n" + addition)


def remove(path: Path, project_id: str) -> None:
    text, data = _load(path)
    cfg = parse_config(data, require_projects=False)
    if not any(p.id == project_id for p in cfg.projects):
        raise ConfigError(f"project ID が見つからない: {project_id}")
    lines = text.splitlines(keepends=True)
    starts = [i for i, line in enumerate(lines) if _HEADER.match(line)]
    target = None
    for start in starts:
        end = next((i for i in range(start + 1, len(lines))
                    if _HEADER.match(lines[i]) or _TABLE.match(lines[i])), len(lines))
        block = "".join(lines[start:end])
        try:
            block_data = tomllib.loads(block)
        except tomllib.TOMLDecodeError:
            raise ConfigError("projects ブロックが曖昧なため削除を拒否") from None
        entries = block_data.get("projects", [])
        if len(entries) != 1 or not isinstance(entries[0].get("id"), str):
            raise ConfigError("projects ブロックが曖昧なため削除を拒否")
        if entries[0]["id"] == project_id:
            if any(line.lstrip().startswith("#") for line in lines[start:end]):
                raise ConfigError("対象 projects ブロックにコメントがあるため削除を拒否")
            target = (start, end)
            break
    if target is None:
        raise ConfigError("対象 projects ブロックを特定できないため削除を拒否")
    del lines[target[0]:target[1]]
    _save(path, "".join(lines))


def set_access(path: Path, mode: str) -> None:
    if mode not in ("full", "registered"):
        raise ConfigError("access は full / registered のいずれか")
    text, data = _load(path)
    parse_config(data, require_projects=False)
    lines = text.splitlines(keepends=True)
    access_header = next((i for i, line in enumerate(lines) if line.strip() == "[access]"), None)
    if access_header is None:
        text = text.rstrip() + f"\n\n[access]\nmode = {json.dumps(mode)}\n"
    else:
        end = next((i for i in range(access_header + 1, len(lines)) if _TABLE.match(lines[i])), len(lines))
        found = [i for i in range(access_header + 1, end) if re.match(r"^\s*mode\s*=", lines[i])]
        if len(found) > 1:
            raise ConfigError("access.mode が重複しているため変更拒否")
        if found:
            old = lines[found[0]]
            match = re.match(r"^(\s*mode\s*=\s*).*?(\s+#.*)?(\r?\n?)$", old)
            if match is None:
                raise ConfigError("access.mode 行が曖昧なため変更拒否")
            lines[found[0]] = f"{match.group(1)}{json.dumps(mode)}{match.group(2) or ''}{match.group(3)}"
        else:
            lines.insert(end, f"mode = {json.dumps(mode)}\n")
        text = "".join(lines)
    _save(path, text)


def list_projects(path: Path) -> tuple[str, tuple[tuple[str, tuple[str, ...], str], ...]]:
    _, data = _load(path)
    cfg = parse_config(data, require_projects=False)
    return cfg.access, tuple((p.id, p.paths, p.scope) for p in cfg.projects)
