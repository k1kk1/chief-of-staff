"""可逆な通常セッション用hook登録。個人設定は明示的なAPI呼び出し時だけ変更する。"""
from __future__ import annotations

import json
import os
import secrets
import stat
from pathlib import Path
from typing import Any

MARKER = "cos-memory-managed-hook-v1"
ENTRY_MODULE = "cos_memory.chat.entry"
_DIR_FLAGS = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_CLOEXEC", 0)
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)


class InstallError(ValueError):
    """設定が不正、衝突、または安全に変更できない。"""


def _target(agent: str, home: Path, project_dir: str | Path | None) -> tuple[Path, Path]:
    if agent not in ("claude", "pi", "codex"):
        raise InstallError(f"unsupported agent: {agent}")
    if agent == "codex":
        raise InstallError("unsupported: Codex hook schema is not verified")
    # 明示されたHOME/project directory自体を信頼境界とし、標準の /tmp -> /private/tmp
    # など境界より上のsymlinkはrealpath化して受け入れる。境界より下は拒否する。
    selected = Path(project_dir).expanduser() if project_dir is not None else home.expanduser()
    try:
        base = selected.resolve(strict=True)
    except OSError as exc:
        raise InstallError(f"scope directory is unavailable: {selected}") from exc
    if not base.is_dir():
        raise InstallError(f"scope is not a directory: {base}")
    suffix = (Path(".claude/settings.local.json") if agent == "claude" else Path(".pi/settings.json")) if project_dir is not None else (
        Path(".claude/settings.json") if agent == "claude" else Path(".pi/agent/settings.json"))
    return base / suffix, base


def _open_parent(path: Path, base: Path, *, create: bool) -> tuple[int, str]:
    """baseをfd境界にし、配下の各ディレクトリをO_NOFOLLOWで辿る。返却fdは呼出元が閉じる。"""
    try:
        parts = path.relative_to(base).parts
    except ValueError as exc:
        raise InstallError("target escaped selected scope") from exc
    if not parts or any(part in ("", ".", "..") for part in parts):
        raise InstallError("invalid target path")
    try:
        fd = os.open(base, _DIR_FLAGS | _NOFOLLOW)
    except OSError as exc:
        raise InstallError(f"unsafe scope directory: {base}") from exc
    try:
        for part in parts[:-1]:
            try:
                next_fd = os.open(part, _DIR_FLAGS | _NOFOLLOW, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                try:
                    os.mkdir(part, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
                next_fd = os.open(part, _DIR_FLAGS | _NOFOLLOW, dir_fd=fd)
            except OSError as exc:
                raise InstallError(f"unsafe or non-directory path component: {part}") from exc
            os.close(fd)
            fd = next_fd
        return fd, parts[-1]
    except BaseException:
        os.close(fd)
        raise


def _load(path: Path, base: Path) -> tuple[dict[str, Any], int]:
    try:
        parent_fd, name = _open_parent(path, base, create=False)
    except FileNotFoundError:
        return {}, 0o600
    try:
        try:
            fd = os.open(name, os.O_RDONLY | _NOFOLLOW | getattr(os, "O_CLOEXEC", 0), dir_fd=parent_fd)
        except FileNotFoundError:
            return {}, 0o600
        except OSError as exc:
            raise InstallError(f"unsafe settings file: {path}") from exc
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise InstallError(f"settings is not a regular file: {path}")
            with os.fdopen(fd, "r", encoding="utf-8") as stream:
                fd = -1
                value = json.load(stream)
        except (OSError, ValueError, UnicodeError) as exc:
            raise InstallError(f"invalid JSON settings: {path}") from exc
        finally:
            if fd >= 0:
                os.close(fd)
        if not isinstance(value, dict):
            raise InstallError(f"settings must be an object: {path}")
        return value, info.st_mode & 0o7777
    finally:
        os.close(parent_fd)


def _atomic(path: Path, base: Path, value: dict[str, Any], mode: int) -> None:
    # 再度fd経由で全構成要素を検査し、symlink差替え時はNOFOLLOWで拒否する。
    parent_fd, name = _open_parent(path, base, create=True)
    temp = f".cos-hook-{secrets.token_hex(12)}.tmp"
    fd = -1
    try:
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _NOFOLLOW, 0o600, dir_fd=parent_fd)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            fd = -1
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temp, mode, dir_fd=parent_fd, follow_symlinks=False)
        os.replace(temp, name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
    except BaseException:
        if fd >= 0:
            os.close(fd)
        try:
            os.unlink(temp, dir_fd=parent_fd)
        except OSError:
            pass
        raise
    finally:
        os.close(parent_fd)


def _registration(agent: str, pi_asset: str | Path | None) -> tuple[str, Any]:
    if agent == "claude":
        command = f"python3 -m {ENTRY_MODULE} # {MARKER}"
        return "hooks", {"SessionStart": [{"matcher": "", "hooks": [{"type": "command", "command": command}]}]}
    if pi_asset is None:
        raise InstallError("Pi installation requires an explicit pi_asset path")
    asset = str(Path(pi_asset).expanduser().absolute())
    return "extensions", [asset]


def _is_ours(agent: str, item: Any, pi_asset: str | Path | None = None) -> bool:
    if agent == "claude":
        if not isinstance(item, dict):
            return False
        hooks = item.get("hooks")
        return isinstance(hooks, list) and any(isinstance(h, dict) and MARKER in str(h.get("command", "")) for h in hooks)
    return pi_asset is not None and isinstance(item, str) and item == str(Path(pi_asset).expanduser().absolute())


def install(agent: str, *, home: str | Path | None = None, project_dir: str | Path | None = None,
            pi_asset: str | Path | None = None) -> Path:
    """登録する。home/project_dirは呼出元が選択した信頼境界。"""
    root = Path(home or Path.home()).expanduser()
    path, base = _target(agent, root, project_dir)
    key, payload = _registration(agent, pi_asset)
    data, mode = _load(path, base)
    old = data.get(key, {} if agent == "claude" else [])
    if agent == "claude":
        if not isinstance(old, dict):
            raise InstallError(f"unexpected hooks schema: {path}")
        session = old.get("SessionStart", [])
        if not isinstance(session, list) or any(not isinstance(x, dict) for x in session):
            raise InstallError(f"unexpected SessionStart schema: {path}")
        kept = [x for x in session if not _is_ours(agent, x)]
        entry = payload["SessionStart"][0]
        hooks_config = dict(old)
        hooks_config["SessionStart"] = kept + [entry]
        data[key] = hooks_config
    else:
        if not isinstance(old, list) or any(not isinstance(x, str) for x in old):
            raise InstallError(f"unexpected extensions schema: {path}")
        data[key] = [x for x in old if not _is_ours(agent, x, pi_asset)] + payload
    _atomic(path, base, data, mode)
    return path


def status(agent: str, *, home: str | Path | None = None, project_dir: str | Path | None = None,
           pi_asset: str | Path | None = None) -> bool:
    root = Path(home or Path.home()).expanduser()
    path, base = _target(agent, root, project_dir)
    key, _ = _registration(agent, pi_asset)
    data, _ = _load(path, base)
    if agent == "claude":
        hooks = data.get(key, {})
        return isinstance(hooks, dict) and any(_is_ours(agent, x) for x in hooks.get("SessionStart", []))
    extensions = data.get(key, [])
    return isinstance(extensions, list) and any(_is_ours(agent, x, pi_asset) for x in extensions)


def uninstall(agent: str, *, home: str | Path | None = None, project_dir: str | Path | None = None,
              pi_asset: str | Path | None = None) -> bool:
    root = Path(home or Path.home()).expanduser()
    path, base = _target(agent, root, project_dir)
    key, _ = _registration(agent, pi_asset)
    data, mode = _load(path, base)
    if not path.exists():
        return False
    old = data.get(key)
    if agent == "claude":
        if old is None:
            return False
        if not isinstance(old, dict) or not isinstance(old.get("SessionStart", []), list):
            raise InstallError(f"unexpected hooks schema: {path}")
        new = [x for x in old.get("SessionStart", []) if not _is_ours(agent, x)]
        changed = len(new) != len(old.get("SessionStart", []))
        if changed:
            if new:
                old["SessionStart"] = new
            else:
                del old["SessionStart"]
            if not old:
                del data[key]
    else:
        if old is None:
            return False
        if not isinstance(old, list) or any(not isinstance(x, str) for x in old):
            raise InstallError(f"unexpected extensions schema: {path}")
        new = [x for x in old if not _is_ours(agent, x, pi_asset)]
        changed = len(new) != len(old)
        if changed:
            if new:
                data[key] = new
            else:
                del data[key]
    if changed:
        _atomic(path, base, data, mode)
    return changed
