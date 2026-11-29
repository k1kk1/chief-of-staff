"""可逆な通常セッション用hook登録。個人設定は明示的なAPI呼び出し時だけ変更する。"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

MARKER = "cos-memory-managed-hook-v1"
ENTRY_MODULE = "cos_memory.chat.entry"


class InstallError(ValueError):
    """設定が不正、衝突、または安全に変更できない。"""


def _target(agent: str, home: Path, project_dir: str | Path | None) -> Path:
    if agent not in ("claude", "pi", "codex"):
        raise InstallError(f"unsupported agent: {agent}")
    if agent == "codex":
        raise InstallError("unsupported: Codex hook schema is not verified")
    if project_dir is not None:
        base = Path(project_dir).expanduser().absolute()
        if not base.is_dir() or base.is_symlink():
            raise InstallError("project directory is missing or is a symlink")
        return base / (".claude/settings.local.json" if agent == "claude" else ".pi/settings.json")
    return home / (".claude/settings.json" if agent == "claude" else ".pi/agent/settings.json")


def _load(path: Path) -> tuple[dict[str, Any], int]:
    if path.is_symlink() or path.parent.is_symlink():
        raise InstallError(f"symlink target refused: {path}")
    if not path.exists():
        return {}, 0o600
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError) as exc:
        raise InstallError(f"invalid JSON settings: {path}") from exc
    if not isinstance(value, dict):
        raise InstallError(f"settings must be an object: {path}")
    return value, path.stat().st_mode & 0o7777


def _atomic(path: Path, value: dict[str, Any], mode: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or path.parent.is_symlink():
        raise InstallError(f"symlink target refused: {path}")
    fd, temp = tempfile.mkstemp(prefix=".cos-hook-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temp, mode)
        os.replace(temp, path)
    except BaseException:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise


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
    """登録する。呼出し元が明示した合成/実HOMEのみ扱う。"""
    root = Path(home or Path.home()).expanduser().absolute()
    path = _target(agent, root, project_dir)
    key, payload = _registration(agent, pi_asset)
    data, mode = _load(path)
    old = data.get(key, {} if agent == "claude" else [])
    if agent == "claude":
        if not isinstance(old, dict):
            raise InstallError(f"unexpected hooks schema: {path}")
        session = old.get("SessionStart", [])
        if not isinstance(session, list) or any(not isinstance(x, dict) for x in session):
            raise InstallError(f"unexpected SessionStart schema: {path}")
        # Same marker is replaced; user hooks and other events remain untouched.
        kept = [x for x in session if not _is_ours(agent, x)]
        newhook = payload["SessionStart"][0]
        payload = dict(old)
        payload["SessionStart"] = kept + [newhook]
        data[key] = payload
    else:
        if not isinstance(old, list) or any(not isinstance(x, str) for x in old):
            raise InstallError(f"unexpected extensions schema: {path}")
        data[key] = [x for x in old if not _is_ours(agent, x, pi_asset)] + payload
    _atomic(path, data, mode)
    return path


def status(agent: str, *, home: str | Path | None = None, project_dir: str | Path | None = None,
           pi_asset: str | Path | None = None) -> bool:
    root = Path(home or Path.home()).expanduser().absolute()
    path = _target(agent, root, project_dir)
    key, _ = _registration(agent, pi_asset)
    data, _ = _load(path)
    if agent == "claude":
        hooks = data.get(key, {})
        return isinstance(hooks, dict) and any(_is_ours(agent, x) for x in hooks.get("SessionStart", []))
    extensions = data.get(key, [])
    return isinstance(extensions, list) and any(_is_ours(agent, x, pi_asset) for x in extensions)


def uninstall(agent: str, *, home: str | Path | None = None, project_dir: str | Path | None = None,
              pi_asset: str | Path | None = None) -> bool:
    root = Path(home or Path.home()).expanduser().absolute()
    path = _target(agent, root, project_dir)
    key, _ = _registration(agent, pi_asset)
    data, mode = _load(path)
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
        _atomic(path, data, mode)
    return changed
