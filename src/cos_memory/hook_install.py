"""可逆な通常セッション用hook登録。個人設定は明示的なAPI呼び出し時だけ変更する。"""
from __future__ import annotations

import fcntl
import json
import os
import secrets
import stat
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

MARKER = "cos-memory-managed-hook-v1"
ENTRY_MODULE = "cos_memory.chat.entry"
_DIR_FLAGS = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_CLOEXEC", 0)
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)


class InstallError(ValueError):
    """設定が不正、衝突、または安全に変更できない。"""


class ConcurrentUpdateError(InstallError):
    """設定が読み込み後に変更された。上書きせず中止する。"""


def _target(agent: str, home: Path, project_dir: str | Path | None) -> tuple[Path, Path]:
    if agent not in ("claude", "pi", "codex"):
        raise InstallError(f"unsupported agent: {agent}")
    if agent == "codex":
        raise InstallError("unsupported: Codex hook schema is not verified")
    # 選択されたHOME/project directory自体を信頼境界とし、上位のsymlinkは実体化して受け入れる。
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
    """baseをfd境界にし、配下の各ディレクトリをO_NOFOLLOWで辿る。"""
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


def _fingerprint(info: os.stat_result) -> tuple[int, ...]:
    return (info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid,
            info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _read_current(parent_fd: int, name: str, path: Path) -> tuple[bytes | None, os.stat_result | None]:
    try:
        fd = os.open(name, os.O_RDONLY | _NOFOLLOW | getattr(os, "O_CLOEXEC", 0), dir_fd=parent_fd)
    except FileNotFoundError:
        return None, None
    except OSError as exc:
        raise InstallError(f"unsafe settings file: {path}") from exc
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode):
            raise InstallError(f"settings is not a regular file: {path}")
        chunks = []
        while True:
            part = os.read(fd, 65536)
            if not part:
                break
            chunks.append(part)
        after = os.fstat(fd)
        if _fingerprint(before) != _fingerprint(after):
            raise ConcurrentUpdateError(f"settings changed while reading: {path}")
        return b"".join(chunks), after
    finally:
        os.close(fd)


def _load(path: Path, parent_fd: int, name: str) -> tuple[dict[str, Any], int, tuple[bytes | None, tuple[int, ...] | None]]:
    raw, info = _read_current(parent_fd, name, path)
    snapshot = (raw, _fingerprint(info) if info is not None else None)
    if raw is None:
        return {}, 0o600, snapshot
    try:
        value = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeError) as exc:
        raise InstallError(f"invalid JSON settings: {path}") from exc
    if not isinstance(value, dict):
        raise InstallError(f"settings must be an object: {path}")
    return value, info.st_mode & 0o7777, snapshot


def _verify_snapshot(parent_fd: int, name: str, path: Path,
                     snapshot: tuple[bytes | None, tuple[int, ...] | None]) -> None:
    current_raw, current_info = _read_current(parent_fd, name, path)
    expected_raw, expected_info = snapshot
    current_fingerprint = _fingerprint(current_info) if current_info is not None else None
    if current_raw != expected_raw or current_fingerprint != expected_info:
        raise ConcurrentUpdateError(f"settings changed during update; refusing to overwrite: {path}")


@contextmanager
def _locked_target(path: Path, base: Path, *, create: bool) -> Iterator[tuple[int, str]]:
    try:
        parent_fd, name = _open_parent(path, base, create=create)
    except FileNotFoundError:
        raise
    try:
        # Directory inode lock serializes all COS writers without leaving a lock file in user settings.
        fcntl.flock(parent_fd, fcntl.LOCK_EX)
        yield parent_fd, name
    finally:
        try:
            fcntl.flock(parent_fd, fcntl.LOCK_UN)
        finally:
            os.close(parent_fd)


def _atomic(path: Path, parent_fd: int, name: str, value: dict[str, Any], mode: int,
            snapshot: tuple[bytes | None, tuple[int, ...] | None]) -> None:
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
        # 同一dirfd上でrename直前にbyte contentとinode/metadataを再照合する。
        # flockはCOS writer間のみ有効。外部writerはlockを無視でき、POSIX renameにCASはないため
        # この照合直後からreplaceまでの短い競合窓は完全には閉じられない。
        _verify_snapshot(parent_fd, name, path, snapshot)
        os.replace(temp, name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
    except BaseException:
        if fd >= 0:
            os.close(fd)
        try:
            os.unlink(temp, dir_fd=parent_fd)
        except OSError:
            pass
        raise


def _registration(agent: str, pi_asset: str | Path | None,
                  hook_command: list[str] | None = None) -> tuple[str, Any]:
    if agent == "claude":
        from .chat.entry import claude_settings
        command = hook_command or ["python3", "-m", ENTRY_MODULE, "--hook", "--agent", "claude_code"]
        hooks = claude_settings(command)["hooks"]
        for event_hooks in hooks.values():
            for matcher in event_hooks:
                for hook in matcher.get("hooks", []):
                    hook["command"] += f" # {MARKER}"
        return "hooks", hooks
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
            pi_asset: str | Path | None = None, hook_command: list[str] | None = None) -> Path:
    """登録する。外部変更を検出した場合は上書きせず中止する。"""
    root = Path(home or Path.home()).expanduser()
    path, base = _target(agent, root, project_dir)
    key, payload = _registration(agent, pi_asset, hook_command)
    with _locked_target(path, base, create=True) as (parent_fd, name):
        data, mode, snapshot = _load(path, parent_fd, name)
        old = data.get(key, {} if agent == "claude" else [])
        if agent == "claude":
            if not isinstance(old, dict):
                raise InstallError(f"unexpected hooks schema: {path}")
            hooks_config = dict(old)
            for event, additions in payload.items():
                existing = old.get(event, [])
                if not isinstance(existing, list) or any(not isinstance(x, dict) for x in existing):
                    raise InstallError(f"unexpected {event} schema: {path}")
                hooks_config[event] = [x for x in existing if not _is_ours(agent, x)] + additions
            data[key] = hooks_config
        else:
            if not isinstance(old, list) or any(not isinstance(x, str) for x in old):
                raise InstallError(f"unexpected extensions schema: {path}")
            data[key] = [x for x in old if not _is_ours(agent, x, pi_asset)] + payload
        _atomic(path, parent_fd, name, data, mode, snapshot)
    return path


def _scope_directory(project_dir: str | Path) -> Path:
    selected = Path(project_dir).expanduser()
    try:
        base = selected.resolve(strict=True)
    except OSError as exc:
        raise InstallError(f"scope directory is unavailable: {selected}") from exc
    if not base.is_dir():
        raise InstallError(f"scope is not a directory: {base}")
    return base


def _is_scope_mcp(value: Any) -> bool:
    return (isinstance(value, dict) and isinstance(value.get("args"), list)
            and "cos_memory.chat.scope_mcp" in value["args"])


def install_mcp(project_dir: str | Path, *, command: str, args: list[str],
                env: dict[str, str] | None = None, name: str = "cos-memory",
                mcp_path: str = ".mcp.json") -> Path:
    """Add/update the COS-owned stdio MCP entry in project `.mcp.json`, preserving other servers."""
    base = _scope_directory(project_dir)
    if mcp_path not in (".mcp.json", ".pi/mcp.json"):
        raise InstallError("unsupported project MCP configuration path")
    path = base / mcp_path
    desired = {"type": "stdio", "command": command, "args": list(args)}
    if env:
        desired["env"] = dict(env)
    with _locked_target(path, base, create=True) as (parent_fd, filename):
        data, mode, snapshot = _load(path, parent_fd, filename)
        servers = data.get("mcpServers", {})
        if not isinstance(servers, dict):
            raise InstallError(f"unexpected mcpServers schema: {path}")
        current = servers.get(name)
        if current is not None and not _is_scope_mcp(current):
            if not (isinstance(current, dict) and current.get("command") == command
                    and current.get("args") == list(args)):
                raise InstallError(f"MCP server name is already in use: {name}")
        updated = dict(servers)
        if current == desired:
            return path
        if current is not None:
            merged = {**current, **desired}
            if env and isinstance(current.get("env"), dict):
                merged["env"] = {**current["env"], **env}
            updated[name] = merged
        else:
            updated[name] = desired
        data["mcpServers"] = updated
        _atomic(path, parent_fd, filename, data, mode, snapshot)
    return path


def status_mcp(project_dir: str | Path, *, command: str, args: list[str],
               env: dict[str, str] | None = None, name: str = "cos-memory",
               mcp_path: str = ".mcp.json") -> bool:
    base = _scope_directory(project_dir)
    if mcp_path not in (".mcp.json", ".pi/mcp.json"):
        raise InstallError("unsupported project MCP configuration path")
    path = base / mcp_path
    try:
        with _locked_target(path, base, create=False) as (parent_fd, filename):
            data, _, _ = _load(path, parent_fd, filename)
    except FileNotFoundError:
        return False
    servers = data.get("mcpServers", {})
    server = servers.get(name) if isinstance(servers, dict) else None
    server_env = server.get("env", {}) if isinstance(server, dict) else {}
    return (isinstance(server, dict) and isinstance(server_env, dict) and server.get("type") == "stdio"
            and server.get("command") == command and server.get("args") == list(args)
            and all(server_env.get(key) == value for key, value in (env or {}).items()))


def status(agent: str, *, home: str | Path | None = None, project_dir: str | Path | None = None,
           pi_asset: str | Path | None = None) -> bool:
    root = Path(home or Path.home()).expanduser()
    path, base = _target(agent, root, project_dir)
    key, _ = _registration(agent, pi_asset)
    try:
        with _locked_target(path, base, create=False) as (parent_fd, name):
            data, _, _ = _load(path, parent_fd, name)
    except FileNotFoundError:
        return False
    if agent == "claude":
        hooks = data.get(key, {})
        required = ("SessionStart", "UserPromptSubmit", "PreCompact")
        return (isinstance(hooks, dict)
                and all(isinstance(hooks.get(event), list)
                        and any(_is_ours(agent, item) for item in hooks[event]) for event in required))
    extensions = data.get(key, [])
    return isinstance(extensions, list) and any(_is_ours(agent, x, pi_asset) for x in extensions)


def uninstall(agent: str, *, home: str | Path | None = None, project_dir: str | Path | None = None,
              pi_asset: str | Path | None = None) -> bool:
    root = Path(home or Path.home()).expanduser()
    path, base = _target(agent, root, project_dir)
    key, _ = _registration(agent, pi_asset)
    try:
        with _locked_target(path, base, create=False) as (parent_fd, name):
            data, mode, snapshot = _load(path, parent_fd, name)
            if snapshot[0] is None:
                return False
            old = data.get(key)
            if agent == "claude":
                if old is None:
                    return False
                if not isinstance(old, dict):
                    raise InstallError(f"unexpected hooks schema: {path}")
                changed = False
                for event in ("SessionStart", "UserPromptSubmit", "PreCompact"):
                    previous = old.get(event, [])
                    if not isinstance(previous, list):
                        raise InstallError(f"unexpected {event} schema: {path}")
                    new = [x for x in previous if not _is_ours(agent, x)]
                    if len(new) != len(previous):
                        changed = True
                        if new:
                            old[event] = new
                        else:
                            old.pop(event, None)
                if changed and not old:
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
                _atomic(path, parent_fd, name, data, mode, snapshot)
            return changed
    except FileNotFoundError:
        return False
