"""Start the global orchestrator, or one per registered project, with its entry in the first prompt.

The entry (conversation tree, scope or project overview) is passed as launch text, so it does not depend on
an agent's hooks or rule loading. A tab with the same title that is already open is reused, never doubled;
when a new one is started anyway (--new), [orca] stale_tab renames the old tab so only the new one keeps the title.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import selectors
import shlex
import tomllib
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Callable, Mapping

from cos_command.hosts import KNOWN, HostError, LaunchFailed, LaunchRequest, Receipt
from cos_command.hosts.orca import OrcaAdapter
from cos_memory.config import resolve_paths as memory_paths
from cos_memory.chat.entry import _mcp_call, _render_map
from cos_memory.hook_install import (CODEX_CONTEXT_LIMIT, CODEX_SESSION_MATCHERS,
                                    InstallError, codex_hook_settings, install as install_memory_hook,
                                    install_codex_mcp, install_mcp, status as memory_hook_status,
                                    status_codex_mcp, status_mcp, validate_codex_hooks,
                                    validate_codex_mcp)

from . import config, projects
from .function_launch import launch_choice
from .delegate import launch_outcome, session_id

TITLE = "COS Orchestrator | {agent}"  # cos start (cos_command) still names the tab after the agent
GLOBAL_TITLE = "COS Orchestrator | 全体"
PROJECT_TITLE = "COS Orchestrator | {project}"
UNKNOWN = "確認不能"
MAX_INDEX_CHARS = 16000
_STATE_KEYS = ("会話", "件数", "最新 view", "未要約")


def index_path(env: Mapping[str, str] | None = None) -> Path:
    environ = os.environ if env is None else env
    home = environ.get("COS_MEMORY_HOME") or str(Path(environ.get("HOME", str(Path.home()))) / ".cos-memory")
    return Path(home) / "conversation" / "index.md"


def entry_prompt(path: Path, *, now: datetime | None = None) -> str:
    """Describe the index, its update time and tree state; missing values read 確認不能."""
    now = now or datetime.now(timezone.utc)
    try:
        text = path.read_text(encoding="utf-8")
        modified = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
    except (OSError, UnicodeDecodeError) as exc:
        text, reason = None, f"{UNKNOWN}（{type(exc).__name__}: {path}）"
    if text is None:
        updated = state = reason
        body = f"{UNKNOWN}（index.md を読めない）"
    else:
        hours = (now - modified).total_seconds() / 3600
        updated = f"{modified.astimezone().isoformat(timespec='seconds')}（{hours:.1f} 時間前）"
        found = dict(re.findall(r"^- (" + "|".join(map(re.escape, _STATE_KEYS)) + r"): (.+)$", text, re.M))
        state = "・".join(f"{key} {found[key]}" for key in _STATE_KEYS if key in found) or UNKNOWN
        body = text if len(text) <= MAX_INDEX_CHARS else (
            text[:MAX_INDEX_CHARS] + f"\n…（{len(text) - MAX_INDEX_CHARS} 文字を省略。全文は {path}）")
    return (
        "COS Orchestrator として起動した。この入口は起動コマンドが渡しており、hook やルールの読込に依存しない。\n"
        "利用時のルールは作業ディレクトリの AGENTS.md。\n"
        f"- 会話木の入口: {path}\n"
        f"- 入口の更新時刻: {updated}\n"
        f"- 会話木の状態: {state}\n"
        "（更新時刻は index.md のもので、最終取込の時刻ではない。古い・確認不能なら会話木の内容で現在を断定しない）\n"
        "--- index.md ここから ---\n"
        f"{body.rstrip()}\n"
        "--- index.md ここまで ---\n"
        "オーナーの依頼を待つ。"
    )


def rename_tab(reply, title: str, orca: str = "orca") -> None:
    """Rename exactly the launched tab; never start a replacement launch."""
    outcome = launch_outcome(reply)
    receipt = Receipt(host="orca", agent="", status=KNOWN, kind=outcome.get("kind"),
                      session=session_id(reply), handle=outcome.get("handle") or outcome.get("terminalHandle"))
    try:
        OrcaAdapter(orca).rename(receipt, title)
    except HostError as exc:
        raise ValueError(str(exc)) from exc


def sessions(orca: str = "orca") -> dict[str, dict] | None:
    """Open Orca agents by tab title; None when Orca cannot be asked."""
    try:
        reply = json.loads(subprocess.run([orca, "agent", "list", "--json"], text=True, capture_output=True,
                                          check=True).stdout)
    except (OSError, ValueError, subprocess.CalledProcessError):
        return None
    agents = (reply.get("result") or {}).get("agents") if isinstance(reply, dict) else None
    if not isinstance(agents, list):
        return None
    return {agent["title"]: agent for agent in agents if isinstance(agent, dict) and agent.get("title")}


def ensure_orca_folder(directory: Path, orca: str = "orca") -> None:
    """Register the project workspace as an Orca folder workspace once, so the agent starts there."""
    target = directory.resolve()
    try:
        reply = json.loads(subprocess.run([orca, "worktree", "list", "--json"], text=True, capture_output=True,
                                          check=True).stdout)
        listed = (reply.get("result") or {}).get("worktrees") or []
        if any(Path(item.get("path", "")).resolve() == target for item in listed if isinstance(item, dict)):
            return
        subprocess.run([orca, "repo", "add", "--path", str(target), "--kind", "folder", "--json"],
                       text=True, capture_output=True, check=True)
    except (OSError, ValueError, AttributeError, subprocess.CalledProcessError) as exc:
        raise ValueError(f"could not register {target} as an Orca folder workspace: {exc}") from None


def project_title(slug: str) -> str:
    return PROJECT_TITLE.format(project=slug)


def memory_startup_fallback(scope: str, project: str | None, *, env: Mapping[str, str] | None = None,
                            print_mode: bool = False, run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
                            mcp_call=None) -> str:
    """Build an ephemeral prompt snapshot for Codex/Hermes when native hooks cannot supply context."""
    role = "project" if project else "global"
    if print_mode:
        return ("COS Memory hook/prompt fallback: --print は実DBを読まず、通常起動で同期後に設定済みの"
                "view/mapだけをpromptへ一時的に含める（会話・mapファイルは変更しない）。")
    try:
        cfg = config.load(config.config_path(env))
        policy = config.memory_entry_policy(cfg, role)
        paths = memory_paths(None if env is None else dict(env))
        cli_env = {**(os.environ if env is None else env), "COS_MEMORY_HOME": str(paths.home)}
        run([sys.executable, "-m", "cos_memory", "chat", "sync"], check=True,
            text=True, capture_output=True, env=cli_env)
        call = mcp_call or (lambda name, args: _mcp_call(
            "", name, args, memory_scope=scope, memory_project=project, memory_home=str(paths.home)))
        need_logs = bool(policy["view"] or (policy["map"] and policy["map_limit"]))
        limit = min(int(policy["map_limit"]), 20) if policy["map"] and policy["map_limit"] else 20
        logs = call("memory_logs", {"limit": limit}) if need_logs else []
        if isinstance(logs, dict):
            logs = logs.get("logs", logs.get("items", []))
        logs = [item for item in logs if isinstance(item, dict)] if isinstance(logs, list) else []
        sections = ["COS Memory prompt fallback（この入口はprompt内のみ・非永続）"]
        if policy["map"]:
            map_text = _render_map(logs, int(policy["map_limit"]))
            if map_text:
                sections.append(map_text)
        if policy["view"]:
            latest = next((item for item in logs if isinstance(item.get("total"), int) and item["total"] > 0), None)
            if latest and isinstance(latest.get("log_id"), str):
                value = call("memory_view", {"log": latest["log_id"], "budget": 9_000})
                if isinstance(value, dict) and "content" in value:
                    value = value["content"]
                if isinstance(value, dict):
                    value = value.get("text", "")
                if isinstance(value, str) and value and not value.startswith('{"error"'):
                    sections.append(value[:9_000])
        sections.append("memory_view / memory_logs / memory_search / memory_zoom で範囲内の記憶を確認する。")
        return "\n\n".join(sections)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, TypeError):
        return ("COS Memory prompt fallback: ローカル記憶を取得できなかった。会話・設定を変更せず、"
                "利用可能な memory_view / memory_logs / memory_search / memory_zoom を使う。")


def managed_entry_prompt(agent: str, scope: str, project: str | None) -> str:
    scope_text = f"project `{project}` と自セッションの会話" if project else "全 project の会話"
    approval = ("初回はこのCOS作業folderを信頼し、`cos-memory` MCP serverを承認してください。"
                "個人global設定は変更していません。")
    if agent == "pi":
        setup = "Pi project extension が各API requestにviewを注入します。"
    elif agent == "codex":
        setup = "Codex project hooks がstartup/resume/compact/clear と各promptへview/deltaを注入します。"
    else:
        setup = "Claude project hook が起動・resume・compact・各promptへview/deltaを注入します。"
    return (f"COS Memory入口はこの作業folderのproject設定から読み込む。{setup} "
            f"設定上の可視範囲は{scope_text}（{scope}）。実際の入口・範囲・MCPの利用可否を確認する。{approval} "
            "<memory log=...> を memory_view(log=...) で再読し、memory_logs / memory_search / memory_zoom で必要な記憶を探す。")


def memory_project_id(project: projects.Project | None, env: Mapping[str, str] | None = None) -> str | None:
    if project is None:
        return None
    allowed = projects.memory_projects(env)
    found = projects.in_memory(project, allowed) if allowed is not None else None
    return found if found and projects.SLUG.fullmatch(found) else None


@dataclass(frozen=True)
class MemoryEntryStatus:
    configured: bool = False
    enabled: bool = False
    trust_pending: bool = False


def _codex_probe(workdir: Path, expected_command: str, *, timeout: float = 5.0) -> bool:
    """Read-only app-server hooks/list probe; it never starts a Codex turn or executes hooks."""
    executable = shutil.which("codex")
    if not executable:
        return False
    cwd = workdir.resolve()
    try:
        process = subprocess.Popen(
            [executable, "app-server", "--listen", "stdio://"], cwd=cwd,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            bufsize=0,
        )
    except OSError:
        return False
    if process.stdin is None or process.stdout is None:
        process.kill()
        return False
    selector = selectors.DefaultSelector()
    selector.register(process.stdout, selectors.EVENT_READ)
    buffer = bytearray()
    notifications: list[dict] = []

    def send(message: dict) -> None:
        process.stdin.write((json.dumps(message, separators=(",", ":")) + "\n").encode())
        process.stdin.flush()

    def response(request_id: int) -> dict | None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            while b"\n" in buffer:
                line, _, remaining = buffer.partition(b"\n")
                buffer[:] = remaining
                try:
                    message = json.loads(line)
                except (ValueError, UnicodeError):
                    continue
                if not isinstance(message, dict):
                    continue
                method = message.get("method")
                if isinstance(method, str) and method.lower().endswith("configwarning"):
                    notifications.append(message)
                if message.get("id") == request_id:
                    return message
            remaining = deadline - time.monotonic()
            if not selector.select(max(0.0, remaining)):
                return None
            chunk = os.read(process.stdout.fileno(), 65536)
            if not chunk:
                return None
            buffer.extend(chunk)
        return None

    try:
        send({"method": "initialize", "id": 1,
              "params": {"clientInfo": {"name": "cos-memory-trust-probe", "version": "1"}}})
        initialized = response(1)
        if not initialized or "error" in initialized:
            return False
        send({"method": "initialized", "params": {}})
        send({"method": "hooks/list", "id": 2, "params": {"cwds": [str(cwd)]}})
        result = response(2)
        if not result or "error" in result or notifications:
            return False
        data = (result.get("result") or {}).get("data")
        entries = [item for item in data if isinstance(item, dict) and item.get("cwd") == str(cwd)] \
            if isinstance(data, list) else []
        if len(entries) != 1:
            return False
        entry = entries[0]
        if entry.get("errors") or entry.get("warnings"):
            return False
        hooks = entry.get("hooks")
        if not isinstance(hooks, list):
            return False
        requirements = [("sessionStart", matcher) for matcher in CODEX_SESSION_MATCHERS]
        requirements.append(("userPromptSubmit", None))
        for event, matcher in requirements:
            matches = [hook for hook in hooks if isinstance(hook, dict)
                       and hook.get("eventName") == event and hook.get("matcher") == matcher
                       and hook.get("source") == "project"
                       and hook.get("sourcePath") == str(cwd / ".codex/hooks.json")
                       and hook.get("enabled") is True
                       and hook.get("trustStatus") in ("trusted", "managed")
                       and hook.get("additionalContextLimit") == CODEX_CONTEXT_LIMIT
                       and hook.get("handlerType") == "command"
                       and hook.get("command") == expected_command]
            if len(matches) != 1:
                return False
        return True
    except (OSError, ValueError, TypeError, KeyError, AttributeError, BrokenPipeError,
            subprocess.SubprocessError):
        return False
    finally:
        selector.close()
        try:
            process.stdin.close()
        except OSError:
            pass
        try:
            if process.poll() is None:
                process.terminate()
            process.wait(timeout=1)
        except (OSError, subprocess.TimeoutExpired):
            try:
                process.kill()
                process.wait()
            except OSError:
                pass


def codex_trust_guidance(*, print_mode: bool = False) -> str:
    if print_mode:
        return ("Codex trust status was not checked by --print; the project file entry is unconfirmed. "
                "Only a normal `cos start` performs the read-only app-server check. If needed, trust this COS "
                "workfolder, review/approve its hooks with `/hooks` and approve the `cos-memory` MCP server, "
                "then run `cos start` again.")
    return ("Codex Memory hook trust is not confirmed; the project file entry is unconfirmed. "
            "In Codex, trust this COS workfolder, review/approve the project hooks with `/hooks`, "
            "and approve the `cos-memory` MCP server if prompted, then run `cos start` again. "
            "The check does not execute hooks.")


class MemoryScopeError(ValueError):
    """A project scope cannot be proved without changing user settings."""


def verify_project_memory(workdir: Path, agent: str, memory_id: str | None,
                          env: Mapping[str, str] | None = None) -> None:
    """Read existing project settings before any writes; reject uncertain or stale Memory scope."""
    guidance = "Memory の [[projects]] と作業フォルダの MCP/hook を利用者が確認し、対象 ID に一致させてから再起動してください"
    known_id = memory_id if memory_id and projects.SLUG.fullmatch(memory_id) else None
    paths = {"pi": (".pi/mcp.json", ".pi/settings.json"),
             "claude": (".mcp.json", ".claude/settings.json"),
             "claude_code": (".mcp.json", ".claude/settings.json"),
             "codex": (".codex/config.toml", ".codex/hooks.json")}.get(agent, ())
    memory_home = str(memory_paths(None if env is None else dict(env)).home)
    cos_home = str(config.cos_home(env))
    expected_args = ["-m", "cos_memory.chat.scope_mcp", "--scope", "project", "--project", known_id]

    def inspect(value):
        if isinstance(value, dict):
            args = value.get("args")
            if isinstance(args, list) and "cos_memory.chat.scope_mcp" in args:
                settings_env = value.get("env")
                if (args != expected_args or not isinstance(settings_env, dict)
                        or settings_env.get("COS_MEMORY_HOME") != memory_home
                        or settings_env.get("COS_HOME") != cos_home):
                    raise ValueError(f"既存 MCP の scope が一致しない。{guidance}")
            for key, child in value.items():
                if key == "cos-memory":
                    if (not isinstance(child, dict) or child.get("args") != expected_args
                            or child.get("command") != sys.executable
                            or not isinstance(child.get("env"), dict)
                            or child["env"].get("COS_MEMORY_HOME") != memory_home
                            or child["env"].get("COS_HOME") != cos_home):
                        raise ValueError(f"既存 MCP の scope が一致しない。{guidance}")
                inspect(child)
        elif isinstance(value, list):
            for item in value:
                inspect(item)
        elif isinstance(value, str) and agent == "pi" and value.endswith("/cos_memory/chat/cos-memory.ts"):
            if not known_id:
                raise ValueError(f"既存 Memory extension の scope が確認不能。{guidance}")
        elif isinstance(value, str) and ("cos_memory.chat.entry" in value or "cos-memory-managed-hook-v1" in value):
            try:
                tokens = shlex.split(value)
                valid = (tokens.count("--memory-scope") == 1 and tokens.count("--memory-project") == 1
                         and tokens[tokens.index("--memory-scope") + 1] == "project"
                         and tokens[tokens.index("--memory-project") + 1] == known_id
                         and f"COS_MEMORY_HOME={memory_home}" in tokens
                         and f"COS_HOME={cos_home}" in tokens)
            except (ValueError, IndexError):
                valid = False
            if not valid:
                raise ValueError(f"既存 Memory hook の scope が一致しない。{guidance}")

    for name in paths:
        path = workdir / name
        if not path.exists() and not path.is_symlink():
            continue
        try:
            text = path.read_text(encoding="utf-8")
            data = tomllib.loads(text) if path.suffix == ".toml" else json.loads(text)
            if not isinstance(data, dict):
                raise ValueError("settings are not a table")
            inspect(data)
        except (OSError, UnicodeDecodeError, ValueError, RuntimeError) as exc:
            raise MemoryScopeError(f"既存設定 {path} を確認できない（{exc}）。{guidance}") from exc


def managed_memory_config(workdir: Path, agent: str, *, project: str | None,
                          memory_project: str | None = None, install: bool,
                          env: Mapping[str, str] | None = None, probe_trust: bool = False,
                          trust_probe: Callable[[Path, str], bool] | None = None) -> MemoryEntryStatus:
    """Install or inspect only this COS workfolder's project-level agent settings."""
    if project:
        verify_project_memory(workdir, agent, memory_project, env)
    if (agent not in ("pi", "claude", "claude_code", "codex")
            or (project and not projects.SLUG.fullmatch(memory_project or ""))):
        return MemoryEntryStatus()
    if not install and not workdir.exists():
        return MemoryEntryStatus()
    scope = "project" if project else "full"
    memory_home = memory_paths(None if env is None else dict(env)).home
    command = sys.executable
    mcp_args = ["-m", "cos_memory.chat.scope_mcp", "--scope", scope]
    if project:
        mcp_args += ["--project", memory_project or project]
    cos_home = config.cos_home(env)
    mcp_env = {"COS_MEMORY_HOME": str(memory_home), "COS_HOME": str(cos_home)}

    role = "project" if project else "global"
    if agent == "codex":
        hook_command = ["env", f"COS_MEMORY_HOME={memory_home}", f"COS_HOME={cos_home}", command, "-m",
                        "cos_memory.chat.entry", "--hook", "--agent", "codex", "--entry-role", role,
                        "--memory-scope", scope]
        if project:
            hook_command += ["--memory-project", memory_project or project]
        expected_hook_command = codex_hook_settings(hook_command)["SessionStart"][0]["hooks"][0]["command"]
        if install:
            validate_codex_mcp(workdir, command=command, args=mcp_args, env=mcp_env)
            validate_codex_hooks(workdir, hook_command=hook_command)
            install_codex_mcp(workdir, command=command, args=mcp_args, env=mcp_env)
            install_memory_hook("codex", home=workdir, project_dir=workdir, hook_command=hook_command)
        configured = (status_codex_mcp(workdir, command=command, args=mcp_args, env=mcp_env)
                      and memory_hook_status("codex", home=workdir, project_dir=workdir,
                                             hook_command=hook_command))
        if not configured:
            return MemoryEntryStatus()
        if not probe_trust:
            return MemoryEntryStatus(configured=True, trust_pending=True)
        ready = (trust_probe or _codex_probe)(workdir, expected_hook_command)
        return MemoryEntryStatus(configured=True, enabled=bool(ready), trust_pending=not bool(ready))

    kind = "claude" if agent in ("claude", "claude_code") else "pi"
    mcp_path = ".mcp.json" if kind == "claude" else ".pi/mcp.json"
    if install:
        install_mcp(workdir, command=command, args=mcp_args, env=mcp_env, mcp_path=mcp_path)
        if kind == "claude":
            hook_command = ["env", f"COS_MEMORY_HOME={memory_home}", f"COS_HOME={cos_home}", command, "-m",
                            "cos_memory.chat.entry", "--hook", "--agent", "claude_code", "--entry-role", role,
                            "--memory-scope", scope]
            if project:
                hook_command += ["--memory-project", memory_project or project]
            install_memory_hook(kind, home=workdir, project_dir=workdir, hook_command=hook_command)
        else:
            asset = Path(__file__).resolve().parents[1] / "cos_memory" / "chat" / "cos-memory.ts"
            install_memory_hook(kind, home=workdir, project_dir=workdir, pi_asset=asset)
    if not status_mcp(workdir, command=command, args=mcp_args, env=mcp_env, mcp_path=mcp_path):
        return MemoryEntryStatus()
    if kind == "claude":
        enabled = memory_hook_status(kind, home=workdir, project_dir=workdir)
    else:
        asset = Path(__file__).resolve().parents[1] / "cos_memory" / "chat" / "cos-memory.ts"
        enabled = memory_hook_status(kind, home=workdir, project_dir=workdir, pi_asset=asset)
    return MemoryEntryStatus(configured=enabled, enabled=enabled)


def target(home: Path, project: projects.Project | None, open_sessions: dict[str, dict] | None,
           env: Mapping[str, str] | None = None, *, managed_entry: bool = False,
           trust_pending: bool = False, print_mode: bool = False,
           agent: str = "pi") -> tuple[str, Path, str]:
    """Tab title, working directory and entry prompt for global or project orchestrator."""
    home = Path(os.path.abspath(home))
    if project:
        memory_id = memory_project_id(project, env)
        entry = (managed_entry_prompt(agent, "project", memory_id) if managed_entry and memory_id
                 else "COS Memory のファイル入口・MCPの利用可否は確認不能。登録済み project ID と project scope を確認する。")
        prompt = projects.scope_prompt(home, project, env) + "\n\n" + entry
        if trust_pending and agent == "codex":
            prompt += "\n\n" + codex_trust_guidance(print_mode=print_mode)
        return project_title(project.slug), projects.workspace_dir(home, project.slug), prompt
    entry = (managed_entry_prompt(agent, "full", None) if managed_entry else entry_prompt(index_path(env)))
    if trust_pending and agent == "codex":
        entry += "\n\n" + codex_trust_guidance(print_mode=print_mode)
    rules = (f"COS_HOME と作業ディレクトリは {home}。最初に {home / 'AGENTS.md'} を読み、その指示に従う。"
             f"次に {home / 'AGENTS.cos.md'} があれば読む。登録 project に取り組む場合はその root の "
             "AGENTS.cos.md と .cos/project.toml があれば読む。")
    return GLOBAL_TITLE, home, rules + "\n\n" + entry + "\n\n" + projects.overview(home, open_sessions, project_title, env=env)


def already_open(title: str, open_sessions: dict[str, dict] | None, prog: str = "start") -> int | None:
    """Exit code when the launch must not happen (open tab, or Orca cannot tell); None to go on."""
    if open_sessions is None:
        print(f"{prog}: could not list Orca agents, so an open {title!r} cannot be ruled out; nothing was "
              "started. Check Orca, then retry or pass --new", file=sys.stderr)
        return 1
    if title in open_sessions:
        found = open_sessions[title]
        print(f"{prog}: {title!r} is already open (orca_session_id:{found.get('orcaSessionId')}, "
              f"{found.get('workspace') or found.get('worktreeId')}, {found.get('state')}); "
              "use that tab. Nothing was started", file=sys.stderr)
        return 0
    return None


def stale_name(pattern: str, title: str, found: dict, now: datetime | None = None) -> str:
    """The old tab's new name: {title} is its title, {until} its last update (else now) in local time."""
    try:
        until = datetime.fromtimestamp(float(found["updatedAt"]) / 1000, timezone.utc)
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        until = now or datetime.now(timezone.utc)
    return pattern.format(title=title, until=until.astimezone().strftime("%m/%d %H:%M"))


def retire_stale(title: str, open_sessions: dict[str, dict] | None, pattern: str | None, adapter, *,
                 now: datetime | None = None, prog: str = "start") -> str | None:
    """Rename the open tab named `title` before the new tab takes that name; it is never closed.

    Nothing happens without a pattern or such a tab. Returns a warning when the old tab kept its name.
    """
    if not pattern or not open_sessions or title not in open_sessions:
        return None
    found = open_sessions[title]
    session = str(found.get("orcaSessionId") or "").removeprefix("orca_session_id:")
    name = stale_name(pattern, title, found, now)
    if not session:
        warning = f"the previous {title!r} has no orcaSessionId, so it was not renamed to {name!r}"
    else:
        try:
            adapter.rename(Receipt(host="orca", agent="", status=KNOWN, kind="chat", session=session), name)
        except HostError as exc:
            warning = f"the previous {title!r} (orca_session_id:{session}) was not renamed to {name!r}: {exc}"
        else:
            print(f"{prog}: renamed the previous {title!r} (orca_session_id:{session}) to {name!r}", file=sys.stderr)
            return None
    print(f"{prog}: {warning}; two tabs now share the title, rename the old one by hand", file=sys.stderr)
    return warning


def route(home: Path, cwd: Path, *, register: bool = False, slug: str | None = None, dry_run: bool = False,
          prog: str = "start", env: Mapping[str, str] | None = None) -> str | None | int:
    """Pick the orchestrator for the directory `cos start` runs in: a slug, None for 全体, or an exit code.

    A registered root or its worktree opens that project's orchestrator; ~/.cos opens 全体. Any other folder
    is registered without a question (COS-019): its root gets the marker .cos/project.toml, and `/`, the home
    folder and temporary folders open 全体 instead. `cos project remove <slug>` undoes a registration.
    """
    kind, project = projects.find_for_path(home, cwd)
    if kind == "project":
        print(f"{prog}: {cwd} は登録済みプロジェクト {project.slug} の中 → {project_title(project.slug)} を開く",
              file=sys.stderr)
        if (not dry_run and not projects.not_registrable(home, project.root, env)
                and (note := projects.ensure_marked(project, env))):
            print(f"{prog}: {note}", file=sys.stderr)
        return project.slug
    if kind == "global":
        return None
    root = projects.registration_root(cwd)
    if projects.removal_marker(home, root).exists() and not register:
        print(f"{prog}: {root} は登録解除済み。自動登録しない（再登録は cos start --register）", file=sys.stderr)
        return None
    reason = projects.not_registrable(home, cwd, env) or projects.not_registrable(home, root, env)
    if reason and not register:
        print(f"{prog}: {cwd} は{reason}のため登録しない → {GLOBAL_TITLE} を開く", file=sys.stderr)
        return None
    if dry_run:
        print(f"{prog}: {cwd} は未登録（ルート {root}）。--print では登録しない。cos start で登録して開く",
              file=sys.stderr)
        return 2
    try:
        project, notes = projects.adopt(home, cwd, slug, note=f"{datetime.now().date()} cos start で登録", env=env)
    except (OSError, ValueError) as exc:
        print(f"{prog}: {exc}; nothing was started", file=sys.stderr)
        return 1
    print(f"{prog}: {notes[0]}。間違いなら cos project remove {project.slug}", file=sys.stderr)
    for note in notes[1:]:
        print(f"{prog}: {note}", file=sys.stderr)
    return project.slug


def main(argv: list[str] | None = None, *, prog: str = "cos_orchestrator start",
         trust_probe: Callable[[Path, str], bool] | None = None) -> int:
    parser = argparse.ArgumentParser(prog=prog,
                                     description="Start the global orchestrator in ~/.cos, or a project one in "
                                                 "~/.cos/projects/<slug>/ with --project")
    parser.add_argument("--project", help="registered project slug (~/.cos/projects/<slug>.md)")
    parser.add_argument("--agent", help="agent ID (default: config [default])")
    parser.add_argument("--model", help="override the configured model")
    parser.add_argument("--effort", help="override the configured effort")
    parser.add_argument("--worktree", help="Orca workspace selector (default: path:<working directory>)")
    parser.add_argument("--new", action="store_true",
                        help="start even if a session with the same tab title is open or cannot be checked")
    parser.add_argument("--print", action="store_true", help="print the launch command; do not start")
    parser.add_argument("--rules-choice", choices=("replace", "append"), help="explicit choice for existing scope AGENTS.md")
    args = parser.parse_args(argv)

    home = config.cos_home()
    project = None
    try:
        if args.project:
            project = projects.load(home, args.project)
        cfg = config.load()
        choice = launch_choice(cfg, "orchestrator", agent=args.agent, model=args.model,
                               effort=args.effort, project_ids=[args.project] if args.project else [])
    except ValueError as exc:
        parser.error(str(exc))
    open_sessions = sessions()
    slug = project.slug if project else None
    title = project_title(slug) if slug else GLOBAL_TITLE
    workdir = projects.workspace_dir(home, slug) if slug else home
    if project:
        try:
            verify_project_memory(workdir, choice["agent"], memory_project_id(project))
        except ValueError as exc:
            print(f"{prog}: {exc}; nothing was started", file=sys.stderr)
            return 1
    adapter = OrcaAdapter()
    if args.print:
        try:
            memory_status = managed_memory_config(workdir, choice["agent"], project=slug,
                                                  memory_project=memory_project_id(project), install=False,
                                                  probe_trust=False, trust_probe=trust_probe)
        except MemoryScopeError as exc:
            print(f"{prog}: {exc}; nothing was started", file=sys.stderr)
            return 1
        except (InstallError, OSError, ValueError) as exc:
            if project:
                print(f"{prog}: Memory 設定を確認できない ({exc}); nothing was started", file=sys.stderr)
                return 1
            memory_status = MemoryEntryStatus()
        if memory_status.trust_pending:
            print(f"{prog}: {codex_trust_guidance(print_mode=True)}", file=sys.stderr)
        title, workdir, prompt = target(home, project, open_sessions,
                                        managed_entry=memory_status.enabled,
                                        trust_pending=memory_status.trust_pending, print_mode=True,
                                        agent=choice["agent"])
        if choice["agent"] in ("codex", "hermes") and not memory_status.enabled and (not project or memory_project_id(project)):
            prompt += "\n\n" + memory_startup_fallback(
                "project" if project else "full", memory_project_id(project), print_mode=True)
        request = LaunchRequest(agent=choice["agent"], prompt=prompt, options=tuple(config.launch_options(choice)[2:]),
                                worktree=args.worktree or f"path:{workdir.resolve()}", cwd=None)
        print(json.dumps({"title": title, "workdir": str(workdir), "argv": adapter.launch_argv(request)},
                         ensure_ascii=False, indent=2))
        return 0
    if not args.new and (code := already_open(title, open_sessions)) is not None:
        return code
    try:
        if project:
            projects.prepare_workspace(home, project, choice=args.rules_choice, interactive=sys.stdin.isatty())
            if not args.worktree:
                ensure_orca_folder(workdir)
        else:
            projects.place_rules(home, choice=args.rules_choice, interactive=sys.stdin.isatty())
    except (OSError, ValueError) as exc:
        print(f"start: {exc}; nothing was started", file=sys.stderr)
        return 1
    try:
        memory_status = managed_memory_config(workdir, choice["agent"], project=slug,
                                              memory_project=memory_project_id(project), install=True,
                                              probe_trust=True, trust_probe=trust_probe)
    except MemoryScopeError as exc:
        print(f"{prog}: {exc}; nothing was started", file=sys.stderr)
        return 1
    except (InstallError, OSError, ValueError) as exc:
        if project:
            print(f"{prog}: Memory 設定を確認できない ({exc}); nothing was started", file=sys.stderr)
            return 1
        memory_status = MemoryEntryStatus()
        print(f"start: project memory settings were not installed ({type(exc).__name__}); entry is unconfirmed",
              file=sys.stderr)
    if memory_status.trust_pending:
        print(f"start: {codex_trust_guidance()}", file=sys.stderr)
    title, workdir, prompt = target(home, project, open_sessions,
                                    managed_entry=memory_status.enabled,
                                    trust_pending=memory_status.trust_pending,
                                    agent=choice["agent"])
    if choice["agent"] in ("codex", "hermes") and not memory_status.enabled and (not project or memory_project_id(project)):
        prompt += "\n\n" + memory_startup_fallback(
            "project" if project else "full", memory_project_id(project), env=os.environ)
    request = LaunchRequest(agent=choice["agent"], prompt=prompt, options=tuple(config.launch_options(choice)[2:]),
                            worktree=args.worktree or f"path:{workdir.resolve()}", cwd=workdir if workdir.is_dir() else None)
    try:
        receipt = adapter.start(request)
    except LaunchFailed as exc:
        sys.stdout.write(exc.stdout)
        sys.stderr.write(exc.stderr)
        if not exc.stdout and not exc.stderr:
            print(f"start: {exc}", file=sys.stderr)
        return exc.returncode
    sys.stdout.write(receipt.stdout)
    sys.stderr.write(receipt.stderr)
    retire_stale(title, open_sessions, config.stale_tab(cfg), adapter)
    try:
        adapter.rename(receipt, title)
    except HostError as exc:
        print(f"start: launch succeeded, but the tab was not named {title!r}; "
              f"rename it before talking, or the conversation tree will not record it: {exc}", file=sys.stderr)
        return 1
    print(f"started {title}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
