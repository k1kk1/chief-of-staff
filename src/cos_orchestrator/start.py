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
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Callable, Mapping

from cos_command.hosts import KNOWN, HostError, LaunchFailed, LaunchRequest, Receipt
from cos_command.hosts.orca import OrcaAdapter
from cos_memory.config import resolve_paths as memory_paths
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


def managed_entry_prompt(agent: str, scope: str, project: str | None) -> str:
    scope_text = f"project `{project}` の会話だけ" if project else "全 project の会話"
    approval = ("初回はこのCOS作業folderを信頼し、`cos-memory` MCP serverを承認してください。"
                "個人global設定は変更していません。")
    if agent == "pi":
        setup = "Pi project extension が各API requestにviewを注入します。"
    elif agent == "codex":
        setup = "Codex project hooks がstartup/resume/compact/clear と各promptへview/deltaを注入します。"
    else:
        setup = "Claude project hook が起動・resume・compact・各promptへview/deltaを注入します。"
    return (f"COS Memory入口はこの作業folderのproject設定から読み込む。{setup} "
            f"可視範囲は{scope_text}（{scope}）。{approval} "
            "<memory log=...> を memory_view(log=...) で再読し、memory_logs / memory_search / memory_zoom で必要な記憶を探す。")


def memory_project_id(project: projects.Project | None, env: Mapping[str, str] | None = None) -> str | None:
    if project is None:
        return None
    allowed = projects.memory_projects(env)
    if allowed is None:
        return project.slug
    return projects.in_memory(project, allowed) or project.slug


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
        return ("Codex trust status was not checked by --print; the legacy index entry is retained. "
                "Only a normal `cos start` performs the read-only app-server check. If needed, trust this COS "
                "workfolder, review/approve its hooks with `/hooks` and approve the `cos-memory` MCP server, "
                "then run `cos start` again.")
    return ("Codex Memory hook trust is not confirmed; the legacy index entry is retained. "
            "In Codex, trust this COS workfolder, review/approve the project hooks with `/hooks`, "
            "and approve the `cos-memory` MCP server if prompted, then run `cos start` again. "
            "The check does not execute hooks.")


def managed_memory_config(workdir: Path, agent: str, *, project: str | None,
                          memory_project: str | None = None, install: bool,
                          env: Mapping[str, str] | None = None, probe_trust: bool = False,
                          trust_probe: Callable[[Path, str], bool] | None = None) -> MemoryEntryStatus:
    """Install or inspect only this COS workfolder's project-level agent settings."""
    if agent not in ("pi", "claude", "claude_code", "codex"):
        return MemoryEntryStatus()
    scope = "project" if project else "full"
    memory_home = memory_paths(None if env is None else dict(env)).home
    command = sys.executable
    mcp_args = ["-m", "cos_memory.chat.scope_mcp", "--scope", scope]
    if project:
        mcp_args += ["--project", memory_project or project]
    cos_home = config.cos_home(env)
    mcp_env = {"COS_MEMORY_HOME": str(memory_home), "COS_HOME": str(cos_home)}

    if agent == "codex":
        hook_command = ["env", f"COS_MEMORY_HOME={memory_home}", f"COS_HOME={cos_home}", command, "-m",
                        "cos_memory.chat.entry", "--hook", "--agent", "codex", "--memory-scope", scope]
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
            hook_command = ["env", f"COS_MEMORY_HOME={memory_home}", command, "-m",
                            "cos_memory.chat.entry", "--hook", "--agent", "claude_code",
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
    if project:
        entry = (managed_entry_prompt(agent, "project", project.slug) if managed_entry
                 else entry_prompt(projects.tree_index(project, env)))
        prompt = projects.scope_prompt(home, project, env) + "\n\n" + entry
        if trust_pending and agent == "codex":
            prompt += "\n\n" + codex_trust_guidance(print_mode=print_mode)
        return project_title(project.slug), projects.workspace_dir(home, project.slug), prompt
    entry = (managed_entry_prompt(agent, "full", None) if managed_entry else entry_prompt(index_path(env)))
    if trust_pending and agent == "codex":
        entry += "\n\n" + codex_trust_guidance(print_mode=print_mode)
    return GLOBAL_TITLE, home, entry + "\n\n" + projects.overview(home, open_sessions, project_title, env=env)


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


def route(home: Path, cwd: Path, *, ask=None, register: bool = False, slug: str | None = None,
          prog: str = "start") -> str | None | int:
    """Pick the orchestrator for the directory `cos start` runs in: a slug, None for 全体, or an exit code.

    A registered root or its worktree opens that project's orchestrator; ~/.cos opens 全体. An unregistered
    folder is registered or sent to 全体 only on an answer from `ask` (or --register); without a way to ask,
    the guidance is printed and nothing starts.
    """
    kind, project = projects.find_for_path(home, cwd)
    if kind == "project":
        print(f"{prog}: {cwd} は登録済みプロジェクト {project.slug} の中 → {project_title(project.slug)} を開く",
              file=sys.stderr)
        return project.slug
    if kind == "global":
        return None
    root = projects.registration_root(cwd)
    slug = slug or projects.suggest_slug(root)
    if not register:
        if ask is None:
            print(f"{prog}: {cwd} は未登録のフォルダ。何も起動していない\n"
                  f"  登録してプロジェクト用を開く: cos start --register（slug は {slug}。変えるなら --project <slug>）\n"
                  "  全体用を開く: cos start --global", file=sys.stderr)
            return 2
        answer = ask(f"{cwd} は未登録のフォルダ（ルート {root}）。\n"
                     f"  1) {slug} として登録し プロジェクト用を開く\n  2) 全体用を開く\n"
                     "  それ以外) やめる\n選択 [1/2]: ").strip()
        if answer == "2":
            return None
        if answer != "1":
            print(f"{prog}: 何も起動していない", file=sys.stderr)
            return 1
        slug = ask(f"slug [{slug}]: ").strip() or slug
    try:
        project = projects.register(home, root, slug, note=f"{datetime.now().date()} cos start で登録")
    except (OSError, ValueError) as exc:
        print(f"{prog}: {exc}; nothing was started", file=sys.stderr)
        return 1
    print(f"{prog}: {project.registration} に登録した（ルート {root}）。委任先などは登録ファイルに追記する",
          file=sys.stderr)
    print(f"{prog}: {projects.sync_memory(project)}", file=sys.stderr)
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
    adapter = OrcaAdapter()
    if args.print:
        try:
            memory_status = managed_memory_config(workdir, choice["agent"], project=slug,
                                                  memory_project=memory_project_id(project), install=False,
                                                  probe_trust=False, trust_probe=trust_probe)
        except (InstallError, OSError, ValueError):
            memory_status = MemoryEntryStatus()
        if memory_status.trust_pending:
            print(f"{prog}: {codex_trust_guidance(print_mode=True)}", file=sys.stderr)
        title, workdir, prompt = target(home, project, open_sessions,
                                        managed_entry=memory_status.enabled,
                                        trust_pending=memory_status.trust_pending, print_mode=True,
                                        agent=choice["agent"])
        request = LaunchRequest(agent=choice["agent"], prompt=prompt, options=tuple(config.launch_options(choice)[2:]),
                                worktree=args.worktree or f"path:{workdir.resolve()}", cwd=None)
        print(json.dumps({"title": title, "workdir": str(workdir), "argv": adapter.launch_argv(request)},
                         ensure_ascii=False, indent=2))
        return 0
    if not args.new and (code := already_open(title, open_sessions)) is not None:
        return code
    if project:
        try:
            projects.prepare_workspace(home, project)
            if not args.worktree:
                ensure_orca_folder(workdir)
        except (OSError, ValueError) as exc:
            print(f"start: {exc}; nothing was started", file=sys.stderr)
            return 1
    try:
        memory_status = managed_memory_config(workdir, choice["agent"], project=slug,
                                              memory_project=memory_project_id(project), install=True,
                                              probe_trust=True, trust_probe=trust_probe)
    except (InstallError, OSError, ValueError) as exc:
        memory_status = MemoryEntryStatus()
        print(f"start: project memory settings were not installed ({type(exc).__name__}); using legacy index entry",
              file=sys.stderr)
    if memory_status.trust_pending:
        print(f"start: {codex_trust_guidance()}", file=sys.stderr)
    title, workdir, prompt = target(home, project, open_sessions,
                                    managed_entry=memory_status.enabled,
                                    trust_pending=memory_status.trust_pending,
                                    agent=choice["agent"])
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
