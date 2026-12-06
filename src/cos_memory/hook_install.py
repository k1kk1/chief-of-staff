"""可逆な通常セッション用hook登録。個人設定は明示的なAPI呼び出し時だけ変更する。"""
from __future__ import annotations

import fcntl
import json
import os
import re
import secrets
import shlex
import stat
import tomllib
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
    # 選択されたHOME/project directory自体を信頼境界とし、上位のsymlinkは実体化して受け入れる。
    selected = Path(project_dir).expanduser() if project_dir is not None else home.expanduser()
    try:
        base = selected.resolve(strict=True)
    except OSError as exc:
        raise InstallError(f"scope directory is unavailable: {selected}") from exc
    if not base.is_dir():
        raise InstallError(f"scope is not a directory: {base}")
    if agent == "codex":
        suffix = Path(".codex/hooks.json")
    else:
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


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _load(path: Path, parent_fd: int, name: str) -> tuple[dict[str, Any], int, tuple[bytes | None, tuple[int, ...] | None]]:
    raw, info = _read_current(parent_fd, name, path)
    snapshot = (raw, _fingerprint(info) if info is not None else None)
    if raw is None:
        return {}, 0o600, snapshot
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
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


CODEX_SESSION_MATCHERS = ("startup", "resume", "compact", "clear")
CODEX_CONTEXT_LIMIT = 24_000


def codex_hook_settings(command: list[str]) -> dict[str, list[dict[str, Any]]]:
    """Build only the Codex project hooks whose schema was confirmed via app-server hooks/list."""
    marked_command = shlex.join(command) + f" # {MARKER}"

    def handler() -> dict[str, Any]:
        return {"type": "command", "command": marked_command, "async": False,
                "additionalContextLimit": CODEX_CONTEXT_LIMIT}

    return {
        "SessionStart": [{"matcher": matcher, "hooks": [handler()]}
                         for matcher in CODEX_SESSION_MATCHERS],
        "UserPromptSubmit": [{"hooks": [handler()]}],
    }


def _codex_owned(item: Any) -> bool:
    return (isinstance(item, dict) and item.get("type") == "command"
            and isinstance(item.get("command"), str) and MARKER in item["command"])


def _merge_codex_hooks(old: Any, payload: dict[str, list[dict[str, Any]]], path: Path) -> dict[str, Any]:
    if not isinstance(old, dict):
        raise InstallError(f"unexpected Codex hooks schema: {path}")
    updated = dict(old)
    for event, additions in payload.items():
        existing = old.get(event, [])
        if not isinstance(existing, list) or any(not isinstance(group, dict) for group in existing):
            raise InstallError(f"unexpected Codex {event} schema: {path}")
        groups = list(existing)
        for addition in additions:
            matcher = addition.get("matcher")
            handler = addition["hooks"][0]
            matching = []
            for index, group in enumerate(groups):
                old_matcher = group.get("matcher")
                if old_matcher is not None and not isinstance(old_matcher, str):
                    raise InstallError(f"unexpected Codex {event} matcher: {path}")
                old_handlers = group.get("hooks")
                if not isinstance(old_handlers, list) or any(not isinstance(item, dict) for item in old_handlers):
                    raise InstallError(f"unexpected Codex {event} handlers: {path}")
                if old_matcher == matcher:
                    matching.append(index)
            if not matching:
                groups.append(dict(addition))
                continue
            for position, index in enumerate(matching):
                group = groups[index]
                retained = [item for item in group["hooks"] if not _codex_owned(item)]
                if position == 0:
                    retained.append(handler)
                merged_group = dict(group)
                if matcher is None:
                    merged_group.pop("matcher", None)
                else:
                    merged_group["matcher"] = matcher
                merged_group["hooks"] = retained
                groups[index] = merged_group
        updated[event] = groups
    return updated


def _registration(agent: str, pi_asset: str | Path | None,
                  hook_command: list[str] | None = None) -> tuple[str, Any]:
    if agent == "codex":
        command = hook_command or ["python3", "-m", ENTRY_MODULE, "--hook", "--agent", "codex"]
        return "hooks", codex_hook_settings(command)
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
        old = data.get(key, {} if agent in ("claude", "codex") else [])
        if agent == "codex":
            data[key] = _merge_codex_hooks(old, payload, path)
        elif agent == "claude":
            if not isinstance(old, dict):
                raise InstallError(f"unexpected hooks schema: {path}")
            hooks_config = dict(old)
            for event, additions in payload.items():
                existing = old.get(event, [])
                if not isinstance(existing, list) or any(not isinstance(x, dict) for x in existing):
                    raise InstallError(f"unexpected {event} schema: {path}")
                hooks_config[event] = [x for x in existing if not _is_ours(agent, x)] + additions
            data[key] = hooks_config
        elif agent == "pi":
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


def _is_codex_scope_mcp(value: Any) -> bool:
    if not _is_scope_mcp(value) or not isinstance(value.get("command"), str) or not value["command"]:
        return False
    args = value["args"]
    valid_args = (args == ["-m", "cos_memory.chat.scope_mcp", "--scope", "full"]
                  or (len(args) == 6
                      and args[:4] == ["-m", "cos_memory.chat.scope_mcp", "--scope", "project"]
                      and args[4] == "--project" and isinstance(args[5], str) and bool(args[5])))
    env = value.get("env", {})
    return valid_args and isinstance(env, dict) and all(isinstance(k, str) and isinstance(v, str)
                                                        for k, v in env.items())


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


def _atomic_raw(path: Path, parent_fd: int, name: str, raw: bytes, mode: int,
                snapshot: tuple[bytes | None, tuple[int, ...] | None]) -> None:
    temp = f".cos-config-{secrets.token_hex(12)}.tmp"
    fd = -1
    try:
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _NOFOLLOW, 0o600, dir_fd=parent_fd)
        with os.fdopen(fd, "wb") as stream:
            fd = -1
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temp, mode, dir_fd=parent_fd, follow_symlinks=False)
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


def _toml_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def validate_codex_hooks(project_dir: str | Path | None = None, *, home: str | Path | None = None,
                         hook_command: list[str]) -> bool:
    """Validate an existing user or project hooks document before another file is written."""
    path, base = _target("codex", Path(home or Path.home()), project_dir)
    try:
        with _locked_target(path, base, create=False) as (parent_fd, filename):
            data, _, _ = _load(path, parent_fd, filename)
    except FileNotFoundError:
        return False
    _merge_codex_hooks(data.get("hooks", {}), codex_hook_settings(hook_command), path)
    return status("codex", home=base, project_dir=project_dir, hook_command=hook_command)


def _codex_mcp_target(project_dir: str | Path | None, home: str | Path | None) -> tuple[Path, Path]:
    _, base = _target("codex", Path(home or Path.home()), project_dir)
    return base / ".codex" / "config.toml", base


def validate_codex_mcp(project_dir: str | Path | None = None, *, home: str | Path | None = None,
                       command: str, args: list[str], env: dict[str, str],
                       name: str = "cos-memory") -> bool:
    """Refuse malformed or colliding Codex TOML before changing hooks.json."""
    path, base = _codex_mcp_target(project_dir, home)
    try:
        with _locked_target(path, base, create=False) as (parent_fd, filename):
            raw, _ = _read_current(parent_fd, filename, path)
    except FileNotFoundError:
        return False
    original = raw.decode("utf-8") if raw is not None else ""
    try:
        parsed = tomllib.loads(original)
    except (tomllib.TOMLDecodeError, UnicodeError) as exc:
        raise InstallError(f"invalid Codex TOML settings: {path}") from exc
    servers = parsed.get("mcp_servers", {})
    if not isinstance(servers, dict):
        raise InstallError(f"unexpected Codex mcp_servers schema: {path}")
    current = servers.get(name)
    expected = {"command": command, "args": list(args), "env": dict(env)}
    if current is not None and current != expected and not _is_codex_scope_mcp(current):
        raise InstallError(f"Codex MCP server name is already in use: {name}")
    if current is None and re.search(r"(?m)^\s*mcp_servers\s*=", original):
        raise InstallError(f"cannot safely merge inline Codex mcp_servers table: {path}")
    return current == expected or _is_codex_scope_mcp(current)


def install_codex_mcp(project_dir: str | Path | None = None, *, home: str | Path | None = None,
                      command: str, args: list[str], env: dict[str, str],
                      name: str = "cos-memory", managed: bool = False) -> Path:
    """Install a Codex stdio MCP table by appending TOML; optionally mark it for reversible removal."""
    path, base = _codex_mcp_target(project_dir, home)
    expected = {"command": command, "args": list(args), "env": dict(env)}
    with _locked_target(path, base, create=True) as (parent_fd, filename):
        raw, info = _read_current(parent_fd, filename, path)
        snapshot = (raw, _fingerprint(info) if info is not None else None)
        original = raw.decode("utf-8") if raw is not None else ""
        try:
            parsed = tomllib.loads(original)
        except (tomllib.TOMLDecodeError, UnicodeError) as exc:
            raise InstallError(f"invalid Codex TOML settings: {path}") from exc
        servers = parsed.get("mcp_servers", {})
        if not isinstance(servers, dict):
            raise InstallError(f"unexpected Codex mcp_servers schema: {path}")
        current = servers.get(name)
        if current == expected or _is_codex_scope_mcp(current):
            return path
        if current is not None:
            raise InstallError(f"Codex MCP server name is already in use: {name}")
        if re.search(r"(?m)^\s*mcp_servers\s*=", original):
            raise InstallError(f"cannot safely merge inline Codex mcp_servers table: {path}")
        header = f"[mcp_servers.{_toml_string(name)}]" + (f" # {MARKER}" if managed else "")
        lines = [header, f"command = {_toml_string(command)}"]
        lines.append("args = [" + ", ".join(_toml_string(arg) for arg in args) + "]")
        env_items = ", ".join(f"{_toml_string(key)} = {_toml_string(value)}"
                               for key, value in sorted(env.items()))
        lines.append(f"env = {{ {env_items} }}")
        appended = "\n" if original and not original.endswith("\n") else ""
        appended += ("\n" if original.strip() else "") + "\n".join(lines) + "\n"
        _atomic_raw(path, parent_fd, filename, (original + appended).encode("utf-8"),
                    info.st_mode & 0o7777 if info else 0o600, snapshot)
    return path


def status_codex_mcp(project_dir: str | Path | None = None, *, home: str | Path | None = None,
                     command: str, args: list[str], env: dict[str, str],
                     name: str = "cos-memory") -> bool:
    path, base = _codex_mcp_target(project_dir, home)
    try:
        with _locked_target(path, base, create=False) as (parent_fd, filename):
            raw, _ = _read_current(parent_fd, filename, path)
    except FileNotFoundError:
        return False
    if raw is None:
        return False
    try:
        parsed = tomllib.loads(raw.decode("utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeError) as exc:
        raise InstallError(f"invalid Codex TOML settings: {path}") from exc
    servers = parsed.get("mcp_servers", {})
    expected = {"command": command, "args": list(args), "env": dict(env)}
    current = servers.get(name) if isinstance(servers, dict) else None
    return current == expected or _is_codex_scope_mcp(current)


def uninstall_codex_mcp(project_dir: str | Path | None = None, *, home: str | Path | None = None,
                        command: str, args: list[str], env: dict[str, str],
                        name: str = "cos-memory") -> bool:
    """Remove only an exact COS-marked MCP table; preserve user-owned or edited TOML sections."""
    path, base = _codex_mcp_target(project_dir, home)
    header = f"[mcp_servers.{_toml_string(name)}] # {MARKER}"
    expected = {"command": command, "args": list(args), "env": dict(env)}
    try:
        with _locked_target(path, base, create=False) as (parent_fd, filename):
            raw, info = _read_current(parent_fd, filename, path)
            if raw is None:
                return False
            try:
                original = raw.decode("utf-8")
                parsed = tomllib.loads(original)
            except (tomllib.TOMLDecodeError, UnicodeError) as exc:
                raise InstallError(f"invalid Codex TOML settings: {path}") from exc
            servers = parsed.get("mcp_servers", {})
            if not isinstance(servers, dict) or servers.get(name) != expected:
                return False
            lines = original.splitlines(keepends=True)
            start = next((i for i, line in enumerate(lines) if line.rstrip("\r\n") == header), None)
            if start is None:
                return False
            table_header = re.compile(r"^\s*\[\[?.+?\]\]?\s*(?:#.*)?(?:\r?\n)?$")
            end = next((i for i in range(start + 1, len(lines)) if table_header.match(lines[i])), len(lines))
            mode = info.st_mode & 0o7777 if info else 0o600
            snapshot = (raw, _fingerprint(info) if info is not None else None)
            updated = "".join(lines[:start] + lines[end:])
            _atomic_raw(path, parent_fd, filename, updated.encode("utf-8"), mode, snapshot)
        return True
    except FileNotFoundError:
        return False


def status(agent: str, *, home: str | Path | None = None, project_dir: str | Path | None = None,
           pi_asset: str | Path | None = None, hook_command: list[str] | None = None) -> bool:
    root = Path(home or Path.home()).expanduser()
    path, base = _target(agent, root, project_dir)
    key, _ = _registration(agent, pi_asset, hook_command)
    try:
        with _locked_target(path, base, create=False) as (parent_fd, name):
            data, _, _ = _load(path, parent_fd, name)
    except FileNotFoundError:
        return False
    if agent in ("claude", "codex"):
        hooks = data.get(key, {})
        if not isinstance(hooks, dict):
            return False
        if agent == "codex":
            required = [("SessionStart", matcher) for matcher in CODEX_SESSION_MATCHERS]
            required.append(("UserPromptSubmit", None))
            for event, matcher in required:
                groups = hooks.get(event)
                if not isinstance(groups, list):
                    return False
                found = any(
                    isinstance(group, dict) and group.get("matcher") == matcher
                    and isinstance(group.get("hooks"), list)
                    and any(_codex_owned(item)
                            and item.get("additionalContextLimit") == CODEX_CONTEXT_LIMIT
                            and item.get("async") is False
                            for item in group["hooks"])
                    for group in groups
                )
                if not found:
                    return False
            return True
        required = ("SessionStart", "UserPromptSubmit", "PreCompact")
        return all(isinstance(hooks.get(event), list)
                   and any(_is_ours(agent, item) for item in hooks[event]) for event in required)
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
            if agent in ("claude", "codex"):
                if old is None:
                    return False
                if not isinstance(old, dict):
                    raise InstallError(f"unexpected hooks schema: {path}")
                changed = False
                if agent == "codex":
                    for event in ("SessionStart", "UserPromptSubmit"):
                        previous = old.get(event, [])
                        if not isinstance(previous, list) or any(not isinstance(group, dict) for group in previous):
                            raise InstallError(f"unexpected Codex {event} schema: {path}")
                        kept_groups = []
                        for group in previous:
                            handlers = group.get("hooks")
                            if not isinstance(handlers, list) or any(not isinstance(item, dict) for item in handlers):
                                raise InstallError(f"unexpected Codex {event} handlers: {path}")
                            kept = [item for item in handlers if not _codex_owned(item)]
                            if len(kept) != len(handlers):
                                changed = True
                                if kept:
                                    updated = dict(group)
                                    updated["hooks"] = kept
                                    kept_groups.append(updated)
                                elif set(group) - {"matcher", "hooks"}:
                                    updated = dict(group)
                                    updated["hooks"] = []
                                    kept_groups.append(updated)
                            else:
                                kept_groups.append(group)
                        if len(kept_groups) != len(previous) or changed:
                            if kept_groups:
                                old[event] = kept_groups
                            else:
                                old.pop(event, None)
                else:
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


# Antigravity reads workspace customizations from `.agents/plugins/<name>/` in its working directory
# (plugin.json + mcp_config.json + hooks.json). The `cos-memory` plugin directory is COS-owned.
ANTIGRAVITY_PLUGIN = Path(".agents/plugins/cos-memory")
ANTIGRAVITY_DOT_DIRS = (".agents", ".agent", "_agents", "_agent")
ANTIGRAVITY_HOOK_EVENTS = ("SessionStart", "PreInvocation")
ANTIGRAVITY_HOOK_NAME = "cos-memory-entry"


def antigravity_plugin_files(*, command: str, args: list[str], env: dict[str, str] | None,
                             hook_command: list[str]) -> dict[str, dict[str, Any]]:
    server: dict[str, Any] = {"command": command, "args": list(args)}
    if env:
        server["env"] = dict(env)
    handler = {"type": "command", "command": shlex.join(hook_command), "timeout": 30}
    return {
        "plugin.json": {"name": "cos-memory"},
        "mcp_config.json": {"mcpServers": {"cos-memory": server}},
        # Not "cos-memory": that key names the MCP server everywhere COS verifies existing settings.
        "hooks.json": {ANTIGRAVITY_HOOK_NAME: {event: [dict(handler)] for event in ANTIGRAVITY_HOOK_EVENTS}},
    }


def _antigravity_owned(name: str, value: dict[str, Any]) -> bool:
    if name == "plugin.json":
        return value.get("name") == "cos-memory"
    if name == "mcp_config.json":
        servers = value.get("mcpServers")
        return isinstance(servers, dict) and set(servers) == {"cos-memory"} and _is_scope_mcp(servers["cos-memory"])
    return set(value) == {ANTIGRAVITY_HOOK_NAME} and ENTRY_MODULE in json.dumps(value)


def install_antigravity(project_dir: str | Path, *, command: str, args: list[str],
                        env: dict[str, str] | None = None, hook_command: list[str]) -> Path:
    """Write the COS-owned Antigravity workspace plugin; refuse files that COS did not write."""
    base = _scope_directory(project_dir)
    files = antigravity_plugin_files(command=command, args=args, env=env, hook_command=hook_command)
    loaded = {}
    for name in files:  # check every file before writing any, so a foreign file changes nothing
        path = base / ANTIGRAVITY_PLUGIN / name
        try:
            with _locked_target(path, base, create=False) as (parent_fd, filename):
                current, _, _ = _load(path, parent_fd, filename)
        except FileNotFoundError:
            current = {}
        if current and not _antigravity_owned(name, current):
            raise InstallError(f"Antigravity plugin file is not managed by COS: {path}")
        loaded[name] = current
    for name, desired in files.items():
        if loaded[name] == desired:
            continue
        path = base / ANTIGRAVITY_PLUGIN / name
        with _locked_target(path, base, create=True) as (parent_fd, filename):
            current, mode, snapshot = _load(path, parent_fd, filename)
            if current and not _antigravity_owned(name, current):
                raise ConcurrentUpdateError(f"settings changed during update; refusing to overwrite: {path}")
            _atomic(path, parent_fd, filename, desired, mode, snapshot)
    return base / ANTIGRAVITY_PLUGIN


def status_antigravity(project_dir: str | Path, *, command: str, args: list[str],
                       env: dict[str, str] | None = None, hook_command: list[str]) -> bool:
    base = _scope_directory(project_dir)
    files = antigravity_plugin_files(command=command, args=args, env=env, hook_command=hook_command)
    for name, desired in files.items():
        path = base / ANTIGRAVITY_PLUGIN / name
        try:
            with _locked_target(path, base, create=False) as (parent_fd, filename):
                current, _, _ = _load(path, parent_fd, filename)
        except (FileNotFoundError, InstallError):
            return False
        if current != desired:
            return False
    return True


def antigravity_inherited_plugins(project_dir: str | Path) -> list[Path]:
    """COS Memory plugins in ancestors that Antigravity would also load (it walks up to the Git root)."""
    base = _scope_directory(project_dir)
    root = next((parent for parent in (base, *base.parents) if (parent / ".git").exists()), None)
    if root is None or root == base:
        return []
    found = []
    for parent in base.parents:
        found += [parent / dot / "plugins" / "cos-memory" for dot in ANTIGRAVITY_DOT_DIRS
                  if (parent / dot / "plugins" / "cos-memory").exists()]
        if parent == root:
            break
    return found
