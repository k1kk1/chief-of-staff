"""`cos status`: one screen of what each COS function runs on, projects and last launches, the morning run and gaps.

Read only: no config, DB or lock file is written, no model is called and no agent is started.
Missing facts read 確認不能, never a guess.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import socket
import sys
from typing import Callable, Mapping
from urllib.parse import urlparse

from cos_command import agents as launch_agents, functions as function_choice, state

from . import config, projects
from .start import UNKNOWN

LABELS = {"orchestrator": "オーケストレーター", "learn": "学習（learn）", "ct_summary": "会話木の要約"}
ORDER = ("orchestrator", "learn", "ct_summary")
MEMORY_FUNCTIONS = ("learn", "ct_summary")
FM_PATH = "/usr/bin/fm"
FM_DEFAULT_URL = "http://127.0.0.1:1976/v1"
CLI_COMMANDS = {"pi": "pi", "codex": "codex", "claude": "claude"}
SETUP_DOC = "docs/orchestrator/cos-orchestrator-setup.md"


@dataclass(frozen=True)
class Row:
    function: str
    agent: str | None
    model: str | None
    effort: str | None
    source: str
    unset: bool = False
    fix: str | None = None


@dataclass
class Probes:
    memory: Callable[[Path, Mapping[str, str]], dict] | None = None
    schedule: Callable[[Mapping[str, str]], list[str] | None] | None = None
    which: Callable[[str], str | None] = shutil.which
    exists: Callable[[str], bool] = os.path.exists
    port_open: Callable[[str, int], bool] | None = None
    fm_url: Callable[[Mapping[str, str]], str] | None = None
    memory_projects: Callable[[Mapping[str, str]], list | None] = projects.memory_projects
    cwd: Path | None = None
    alive: Callable[..., bool | None] | None = None  # process liveness for --attach registrations (read only)
    sessions: Callable[[], list] | None = None  # running agent processes (read only; macOS process scan)


def _memory_choices(cos_config: Path, env: Mapping[str, str]) -> dict:
    """learn / ct_summary as COS Memory itself picks them (cos_memory.function_select), read only."""
    from cos_memory.config import ConfigError, load_config, resolve_paths
    from cos_memory.function_select import select_function
    paths = resolve_paths(dict(env))
    if not paths.config.is_file():
        return {name: f"{UNKNOWN}（COS Memory の設定 {paths.config} が無い）" for name in MEMORY_FUNCTIONS}
    try:
        cfg = load_config(paths.config, require_projects=False)
    except (ConfigError, OSError) as exc:
        return {name: f"{UNKNOWN}（{paths.config}: {exc}）" for name in MEMORY_FUNCTIONS}
    found = {}
    for name in MEMORY_FUNCTIONS:
        try:
            found[name] = select_function(name, cfg, cos_config_path=cos_config)
        except (ConfigError, ValueError) as exc:
            found[name] = f"{UNKNOWN}（{exc}）"
    found["_memory_config"] = str(paths.config)
    return found


def _schedule_lines(env: Mapping[str, str]) -> list[str] | None:
    from cos_memory import schedule
    from cos_memory.config import ConfigError, load_config, resolve_paths
    paths = resolve_paths(dict(env))
    try:
        cfg = load_config(paths.config, require_projects=False)
        return schedule.status_lines(cfg, paths)
    except (ConfigError, OSError):
        return None


def _port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


def _fm_url(env: Mapping[str, str]) -> str:
    path = Path(env.get("HOME", str(Path.home()))) / ".pi" / "agent" / "models.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))["providers"]["fm"]["baseUrl"]
    except (OSError, ValueError, KeyError, TypeError):
        return FM_DEFAULT_URL


def orchestrator_row(cfg: dict, function: str, config_file: Path) -> Row:
    try:
        choice = config.resolve_function(cfg, function)
    except ValueError:
        return Row(function, None, None, None, "", unset=True,
                   fix=f"{config_file} に [default] agent（または [functions.{function}]）を設定（参照: {SETUP_DOC}）")
    entry = (cfg.get("functions") or {}).get(function) or {}
    common = (cfg.get("functions") or {}).get(function_choice.COMMON, {}).get("agent")
    if choice.source == "functions":
        source = f"[functions.{function}]"
    elif common == choice.agent:
        source = "[functions.default]"
    else:
        source = "[default] agent"
    if not entry.get("model") and (cfg["agents"].get(choice.agent) or {}).get("model"):
        source += f" + [agents.{choice.agent}]"
    elif not choice.model:
        source += "（モデルはエージェントの既定）"
    return Row(function, choice.agent, choice.model, choice.effort, source)


def memory_row(function: str, picked, memory_config: str | None, cos_config: Path) -> Row:
    if isinstance(picked, str):
        return Row(function, None, None, None, picked,
                   fix=f"{memory_config or '~/.cos/memory.toml'} を作成（参照: {SETUP_DOC}）")
    allowed = "|".join(sorted(function_choice.AGENTS_BY_FUNCTION[function]))
    if picked.source == "builtin":
        return Row(function, picked.provider, picked.model, picked.effort, "", unset=True,
                   fix=f"{cos_config} に [functions.{function}] agent = \"<{allowed}>\" を設定")
    source = {"override": "--provider", "functions": f"[functions.{function}]",
              "default": "[functions.default]",
              "review": f"COS Memory 設定 [review]（{memory_config or '~/.cos/memory.toml'}）"
              }.get(picked.source, picked.source)
    return Row(function, picked.provider, picked.model, picked.effort, source)


def collect(home: Path, workspace: Path, env: Mapping[str, str], probes: Probes | None = None) -> dict:
    probes = probes or Probes()
    path = home / "config.toml"
    missing: list[tuple[str, str]] = []
    try:
        cfg = config.load(path)
    except ValueError as exc:
        cfg = {"default": {}, "agents": {}, "projects": {}, "functions": {}, "source": None}
        missing.append((f"{path} を読めない（{exc}）", f"{SETUP_DOC} を参照して修正"))
    else:
        if cfg["source"] is None:
            missing.append((f"{path} が無い", f"{SETUP_DOC} の原本例を参考に {path} を作成"))
        elif orchestrator_row(cfg, "orchestrator", path).unset:
            missing.append((f"{LABELS['orchestrator']}のエージェントが未設定（[default] agent が無い）",
                            f"{path} に [default] agent を設定"))

    rules = projects.missing_rules(workspace)
    if rules:
        missing.append((f"製品ルール {'・'.join(str(workspace / name) for name in rules)} が無い",
                        "cos start 実行時に自動配置される"))

    from cos_memory.config import ConfigError, validate_home
    try:
        validate_home(home)
    except ConfigError as exc:
        missing.append((f"COS_HOME {home}: {exc}", f"{SETUP_DOC} を参照して修正"))

    from cos_memory.config import resolve_paths as memory_resolve_paths
    mem_paths = memory_resolve_paths(dict(env))
    if probes.memory_projects(env) is None:
        missing.append((f"COS Memory の設定 {mem_paths.config} が無いか読めない",
                        f"{SETUP_DOC} の原本例を参考に {mem_paths.config} を作成"))

    memory = (probes.memory or _memory_choices)(path, env)
    rows = [orchestrator_row(cfg, "orchestrator", path)]
    rows += [memory_row(name, memory.get(name, UNKNOWN), memory.get("_memory_config"), path) for name in MEMORY_FUNCTIONS]

    from cos_command import attach
    sessions = attach.memoized(probes.sessions or attach.default_sessions())

    here = probes.cwd
    current = projects.find_for_path(home, workspace, here) if here else (None, None)
    listed = []
    all_projects = projects.registered(workspace)
    for project in all_projects:
        listed.append((project, _last_launch(home, "project", project.slug, probes.alive, sessions, workspace),
                       current[0] == "project" and current[1].slug == project.slug))
    schedule = (probes.schedule or _schedule_lines)(env)

    orch_row = rows[0]
    if orch_row.agent is not None:
        try:
            launch_agents.spec(orch_row.agent)
        except launch_agents.UnsupportedAgent as exc:
            missing.append((f"{LABELS[orch_row.function]}の {exc}", f"{path} の [default] agent を変更"))
    for row in rows:
        command = CLI_COMMANDS.get(row.agent or "")
        if command and not probes.which(command):
            missing.append((f"{LABELS[row.function]}の {command} が PATH に無い", f"{command} を入れる"))
    direct = [LABELS[row.function] for row in rows if row.agent == "apple-fm"]
    if direct and not probes.exists(FM_PATH):
        missing.append((f"{'・'.join(direct)}が Apple FM を使う設定だが {FM_PATH} が無い",
                        "Apple Intelligence に対応した macOS で有効にする"))
    served = [LABELS[row.function] for row in rows if row.agent != "apple-fm" and (row.model or "").startswith("fm/")]
    if served:
        url = urlparse((probes.fm_url or _fm_url)(env))
        if not (probes.port_open or _port_open)(url.hostname or "127.0.0.1", url.port or 1976):
            missing.append((f"{'・'.join(served)}が fm/* のモデルを使う設定だが fm serve が起動していない（{url.geturl()}）",
                            "fm serve を起動"))

    allowed = probes.memory_projects(env)
    if allowed is not None:
        if not allowed:
            missing.append((f"{mem_paths.config} に [[projects]] が無い（取り込みと学習が動かない）",
                            f"{mem_paths.config} に [[projects]] を追記"))
        for project in all_projects:
            if not projects.in_memory(project, allowed):
                missing.append((f"{project.slug} が {mem_paths.config} の [[projects]] に無い",
                                f"{mem_paths.config} の [[projects]] に {project.root} を追記"))

    entry_policy = {role: config.memory_entry_policy(cfg, role)
                    for role in config.MEMORY_ENTRY_DEFAULTS}
    return {"rows": rows, "config": str(path), "memory_config": str(mem_paths.config),
            "cos_home": str(home), "cos_workspace": str(workspace),
            "memory_entry": entry_policy,
            "global": _last_launch(home, "global", None, probes.alive, sessions, workspace),
            "global_here": current[0] == "global", "projects": listed,
            "registry": str(projects.registry(workspace)),
            "schedule": schedule, "missing": missing}


def _last_launch(home: Path, scope: str, project: str | None, alive=None, sessions=None,
                 workspace: Path | None = None) -> str:
    """The newest `cos start` record for this scope, plus 稼働中 while its scope lock is held, or 要確認 when a
    registered (--attach) agent may still run but its guard no longer holds the lock. Never writes."""
    from cos_command import attach
    record = state.last(home, scope=scope, project=project)
    line = state.describe(record).removeprefix("前回起動: ") if record else "起動記録なし"
    held = state.active_lock(home, scope=scope, project=project)
    accounted: set[int] = set()  # cos start (and its agent), the registered agent, a guard-lost agent
    if held is not None:
        accounted |= {value for key, value in held.items() if key in ("pid", "agent_pid") and isinstance(value, int)}
    if held is not None and held.get("mode") == state.ATTACH_MODE:
        line = (f"稼働中（登録 agent={held.get('agent', '?')} agent_pid={held.get('agent_pid', '?')} "
                f"guard={held.get('pid', '?')}） " + line)
    elif held is not None:
        line = f"稼働中（pid={held.get('pid', '?')} agent={held.get('agent', '?')}） " + line
    else:
        live = attach.live_attachment(home, scope=scope, project=project, alive=alive or attach.procinfo.alive)
        if live is not None:
            line = f"要確認: {attach.describe_live(*live, project)}。cos start は拒否する " + line
            if isinstance(live[0].get("agent_pid"), int):
                accounted.add(live[0]["agent_pid"])
    if sessions is not None and workspace is not None:
        seen = attach.unaccounted(sessions, workspace, project, exclude=accounted, with_unchecked=scope == "global")
        if seen.found or seen.unchecked or seen.error:
            label = f"project {project}" if project else "全体"
            line += "\n      " + attach.describe_unaccounted(seen, label)
    return line


def _pad(text: str, width: int) -> str:
    import unicodedata
    used = sum(2 if unicodedata.east_asian_width(ch) in "FW" else 1 for ch in text)
    return text + " " * max(0, width - used)


def _llm(row: Row) -> str:
    parts = [row.agent or "-", row.model or "モデル既定"] + ([f"effort {row.effort}"] if row.effort else [])
    return " ".join(parts)


def render(data: dict) -> str:
    lines = [f"機能ごとの LLM（設定 {data['config']}）"]
    width = 20
    for row in data["rows"]:
        label = _pad(LABELS[row.function], width)
        if row.unset:
            lines.append(f"  {label} 未設定（既定 {_llm(row) if row.agent else 'なし'}）")
        elif row.agent:
            lines.append(f"  {label} {_llm(row)} ← {row.source}")
        else:
            lines.append(f"  {label} {row.source}")
        if row.fix and (row.unset or row.agent is None):
            lines.append(f"  {' ' * width} 直し方: {row.fix}")
    lines += ["", f"配置（COS_HOME={data['cos_home']} / COS_WORKSPACE={data['cos_workspace']}）"]
    lines += ["", "通常セッションの記憶入口（設定 memory_entry）"]
    for role, label in (("global", "全体"), ("project", "project"), ("worker", "作業エージェント")):
        policy = data["memory_entry"][role]
        enabled = lambda key: "on" if policy[key] else "off"
        lines.append(f"  {label}: view={enabled('view')} map={enabled('map')} delta={enabled('delta')} map_limit={policy['map_limit']}")
    lines += ["", f"プロジェクトとオーケストレーター（登録 {data['registry']}）",
              f"  全体  前回起動 {data['global']}" + ("  ← 今のフォルダ" if data["global_here"] else "")]
    if not data["projects"]:
        lines.append(f"  登録済みプロジェクト: なし（{data['registry']}/<slug>/project.md を作成して登録）")
    for project, session, here in data["projects"]:
        lines.append(f"  {project.slug}  {project.root}  前回起動 {session}" + ("  ← 今のフォルダ" if here else ""))
    lines += ["", "毎朝の定期実行（launchd）"]
    lines += [f"  {line}" for line in data["schedule"]] if data["schedule"] is not None else [f"  {UNKNOWN}"]
    if data["schedule"] and any("plist=なし" in line or "launchd=登録なし" in line for line in data["schedule"]):
        lines.append("  未登録（任意: cos schedule install で毎朝の自動学習）")
    lines += ["", "足りないもの"]
    lines += [f"  - {what} → {fix}" for what, fix in data["missing"]] or ["  なし"]
    return "\n".join(lines)


def main(argv: list[str] | None = None, *, env: Mapping[str, str] | None = None,
         probes: Probes | None = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(prog="cos status", description=(
        "Show config, registered projects, last orchestrator launches, schedule and missing prerequisites. Read only."))
    parser.parse_args(argv)
    environ = os.environ if env is None else env
    probes = probes or Probes()
    if probes.cwd is None:
        probes.cwd = Path.cwd()
    print(render(collect(config.cos_home(environ), config.cos_workspace(environ), environ, probes)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
