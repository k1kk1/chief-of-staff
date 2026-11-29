"""`cos status`: one screen of what each COS function runs on, projects and sessions, the morning run and gaps.

Read only: no config or DB is written, no model is called and no agent is started. Every probe of the
machine (Orca, launchd, PATH, the fm serve port) is a parameter so tests replace it. Missing facts read
確認不能, never a guess.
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

from cos_command import functions as function_choice

from . import config, projects
from .setup import installed_agents
from .start import GLOBAL_TITLE, UNKNOWN, project_title, sessions

LABELS = {"orchestrator": "オーケストレーター", "delegate": "委任", "learn": "学習（learn）",
          "ct_summary": "会話木の要約"}
ORDER = ("orchestrator", "delegate", "learn", "ct_summary")  # cos setup asks in the same order
FLAGS = {name: f"--{name.replace('_', '-')}-agent" for name in ORDER}
MEMORY_FUNCTIONS = ("learn", "ct_summary")
FM_PATH = "/usr/bin/fm"
FM_DEFAULT_URL = "http://127.0.0.1:1976/v1"
CLI_COMMANDS = {"pi": "pi", "codex": "codex", "claude": "claude"}  # learn/ct_summary run these from PATH


@dataclass(frozen=True)
class Row:
    function: str
    agent: str | None
    model: str | None
    effort: str | None
    source: str  # where it was set, in the owner's words
    unset: bool = False
    fix: str | None = None


@dataclass
class Probes:
    sessions: Callable[[], dict | None] = sessions
    installed: Callable[[], list[str] | None] = installed_agents
    memory: Callable[[Path, Mapping[str, str]], dict] | None = None  # function -> Selection or error text
    schedule: Callable[[Mapping[str, str]], list[str] | None] | None = None
    which: Callable[[str], str | None] = shutil.which
    exists: Callable[[str], bool] = os.path.exists
    port_open: Callable[[str, int], bool] | None = None
    fm_url: Callable[[Mapping[str, str]], str] | None = None
    memory_projects: Callable[[Mapping[str, str]], list | None] = projects.memory_projects
    cwd: Path | None = None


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
    """Where Pi reaches `fm serve` (~/.pi/agent/models.json providers.fm.baseUrl)."""
    path = Path(env.get("HOME", str(Path.home()))) / ".pi" / "agent" / "models.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))["providers"]["fm"]["baseUrl"]
    except (OSError, ValueError, KeyError, TypeError):
        return FM_DEFAULT_URL


def orchestrator_row(cfg: dict, function: str) -> Row:
    try:
        choice = config.resolve_function(cfg, function)
    except ValueError:
        return Row(function, None, None, None, "", unset=True,
                   fix=f"cos setup {FLAGS[function]} <ID>（orca agent installed の ID）  無いと起動・委任が止まる")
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


def memory_row(function: str, picked, memory_config: str | None) -> Row:
    if isinstance(picked, str):
        return Row(function, None, None, None, picked, fix="cos setup（COS Memory の初期化）")
    allowed = "|".join(sorted(function_choice.AGENTS_BY_FUNCTION[function]))
    if picked.source == "builtin":
        return Row(function, picked.provider, picked.model, picked.effort, "", unset=True,
                   fix=f"cos setup {FLAGS[function]} <{allowed}>")
    source = {"override": "--provider", "functions": f"[functions.{function}]",
              "default": "[functions.default]",
              "review": f"COS Memory の互換設定 [review]（{memory_config or '~/.cos-memory/config.toml'}）"
              }.get(picked.source, picked.source)
    return Row(function, picked.provider, picked.model, picked.effort, source)


def setup_gaps(home: Path, env: Mapping[str, str], *,
               memory_projects: Callable[[Mapping[str, str]], list | None] = projects.memory_projects
               ) -> list[tuple[str, str]]:
    """What `cos setup` has not done yet, as (what, how to fix); empty means `cos start` may run.

    The same items open `cos status`'s 足りないもの: the config and an orchestrator agent, the shared rules and
    COS Memory's config. Only an unreadable config is fixed by hand; `cos setup` fixes the rest.
    """
    path = home / "config.toml"
    gaps = []
    try:
        cfg = config.load(path)
    except ValueError as exc:
        gaps.append((f"~/.cos/config.toml を読めない（{exc}）", "ファイルを直す"))
    else:
        if cfg["source"] is None:
            gaps.append((f"{path} が無い", "cos setup"))
        elif orchestrator_row(cfg, "orchestrator").unset:
            gaps.append((f"{LABELS['orchestrator']}のエージェントが未設定（[default] agent が無い）", "cos setup"))
    rules = projects.missing_rules(home)
    if rules:
        gaps.append((f"共通ルール {'・'.join(str(home / name) for name in rules)} が無い", "cos setup"))
    if memory_projects(env) is None:
        gaps.append(("COS Memory の設定を読めない", "cos setup"))
    return gaps


def setup_guidance(gaps: list[tuple[str, str]], prog: str) -> str:
    """Why nothing was started and what to run; printed when setup is not done and cannot be asked for."""
    lines = [f"{prog}: 初回の設定が済んでいないため 何も書かず 何も起動していない"]
    lines += [f"  - {what} → {fix}" for what, fix in gaps]
    if all(fix == "cos setup" for _, fix in gaps):
        lines.append("  端末で `cos` か `cos start`（設定のあと続けて起動）か `cos setup` を実行する。"
                     "質問なしで既定を使うなら `cos setup --yes`")
    return "\n".join(lines)


def collect(home: Path, env: Mapping[str, str], probes: Probes | None = None) -> dict:
    probes = probes or Probes()
    path = home / "config.toml"
    try:
        cfg = config.load(path)
        cfg_error = None
    except ValueError as exc:
        cfg, cfg_error = {"default": {}, "agents": {}, "projects": {}, "functions": {}, "orca": {},
                          "source": None}, str(exc)
    memory = (probes.memory or _memory_choices)(path, env)
    rows = [orchestrator_row(cfg, name) for name in ORDER[:2]]
    rows += [memory_row(name, memory.get(name, UNKNOWN), memory.get("_memory_config")) for name in MEMORY_FUNCTIONS]

    open_sessions = probes.sessions()
    here = probes.cwd
    current = projects.find_for_path(home, here) if here else (None, None)
    listed = []
    for project in projects.registered(home):
        listed.append((project, _session(open_sessions, project_title(project.slug)),
                       current[0] == "project" and current[1].slug == project.slug))
    schedule = (probes.schedule or _schedule_lines)(env)

    missing = setup_gaps(home, env, memory_projects=probes.memory_projects)  # (what, how to fix)
    installed = probes.installed()
    for row in rows[:2]:
        if row.agent is None:
            continue
        if installed is None:
            missing.append((f"{LABELS[row.function]}の {row.agent}: orca agent installed が{UNKNOWN}", "Orca を起動"))
        elif row.agent not in installed:
            missing.append((f"{LABELS[row.function]}の {row.agent} が orca agent installed に無い",
                            f"Orca にエージェントを入れるか cos setup {FLAGS[row.function]} <ID>"))
    for row in rows[2:]:
        command = CLI_COMMANDS.get(row.agent or "")
        if command and not probes.which(command):
            missing.append((f"{LABELS[row.function]}の {command} が PATH に無い", f"{command} を入れる"))
    direct = [LABELS[row.function] for row in rows if row.agent == "apple-fm"]  # fm respond, no server
    if direct and not probes.exists(FM_PATH):
        missing.append((f"{'・'.join(direct)}が Apple FM を使う設定だが {FM_PATH} が無い",
                        "Apple Intelligence に対応した macOS で有効にする"))
    served = [LABELS[row.function] for row in rows if row.agent != "apple-fm" and (row.model or "").startswith("fm/")]
    if served:  # Pi reaches fm/* models through `fm serve`
        url = urlparse((probes.fm_url or _fm_url)(env))
        if not (probes.port_open or _port_open)(url.hostname or "127.0.0.1", url.port or 1976):
            missing.append((f"{'・'.join(served)}が fm/* のモデルを使う設定だが fm serve が起動していない（{url.geturl()}）",
                            "fm serve を起動"))
    # Optional items (~/.cos/local, the morning schedule) are not missing: cos works without them.
    allowed = probes.memory_projects(env)
    if allowed is not None:
        if not allowed:
            missing.append(("COS Memory の [[projects]] が無い（取り込みと学習が動かない）",
                            "対象のフォルダで cos"))
        for project in projects.registered(home):
            if not projects.in_memory(project, allowed):
                missing.append((f"{project.slug} が COS Memory の [[projects]] に無い", "cos setup"))
    entry_policy = {role: config.memory_entry_policy(cfg, role)
                    for role in config.MEMORY_ENTRY_DEFAULTS}
    return {"rows": rows, "config": str(path), "stale_tab": config.stale_tab(cfg),
            "memory_entry": entry_policy,
            "global": _session(open_sessions, GLOBAL_TITLE),
            "global_here": current[0] == "global", "projects": listed, "registry": str(projects.registry(home)),
            "unregistered_here": str(here) if current[0] == "unregistered" else None,
            "markers": {project.slug: projects.marker_state(project) for project, _, _ in listed},
            "marker_here": projects.read_marker(projects.registration_root(here))
            if current[0] == "unregistered" else None,
            "schedule": schedule, "missing": missing}


def _session(open_sessions: dict | None, title: str) -> str:
    if open_sessions is None:
        return f"{UNKNOWN}（orca agent list を読めない）"
    if title in open_sessions:
        found = open_sessions[title]
        return f"起動中（{found.get('state') or '状態不明'} orca_session_id:{found.get('orcaSessionId')}）"
    return "未起動"


def _pad(text: str, width: int) -> str:
    """Pad to a terminal width where full-width characters count as two columns."""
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
    lines += ["", f"端末の設定（{data['config']}）",
              f"  {_pad('古いタブの付け替え', width)} "
              + (f"[orca] stale_tab = {json.dumps(data['stale_tab'], ensure_ascii=False)}" if data["stale_tab"] else "未設定（付け替えなし）")]
    lines += ["", "通常セッションの記憶入口（設定 memory_entry）"]
    for role, label in (("global", "全体"), ("project", "project"), ("worker", "作業エージェント")):
        policy = data["memory_entry"][role]
        enabled = lambda key: "on" if policy[key] else "off"
        lines.append(f"  {label}: view={enabled('view')} map={enabled('map')} delta={enabled('delta')} map_limit={policy['map_limit']}")
    lines += ["", f"プロジェクトとオーケストレーター（登録 {data['registry']}）",
              f"  全体  {data['global']}" + ("  ← 今のフォルダ" if data["global_here"] else "")]
    if not data["projects"]:
        lines.append("  登録済みプロジェクト: なし（プロジェクトのフォルダで cos を打つと登録される）")
    markers = data.get("markers", {})
    for project, session, here in data["projects"]:
        lines.append(f"  {project.slug}  {project.root}  {session}" + ("  ← 今のフォルダ" if here else ""))
        if markers.get(project.slug):  # COS-019: the marker in the root and the registration disagree
            lines.append(f"    食い違い: {markers[project.slug]}")
    if data["unregistered_here"]:
        lines.append(f"  今のフォルダ {data['unregistered_here']} は未登録（cos で登録して開く 全体用は cos start --global）")
        if data.get("marker_here"):
            lines.append(f"    食い違い: 目印 {data['marker_here']} があるが登録に無い（cos で同じ slug で登録し直す）")
    if data["projects"]:
        lines.append("  間違えて登録したら: cos project list → cos project remove <slug>")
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
        "Show which LLM each COS function uses and where it is set, registered projects and their orchestrator "
        "sessions, the morning run and what is missing. Read only. `cos status --ingest` is COS Memory's ingest "
        "status"))
    parser.parse_args(argv)
    environ = os.environ if env is None else env
    probes = probes or Probes()
    if probes.cwd is None:
        probes.cwd = Path.cwd()
    print(render(collect(config.cos_home(environ), environ, probes)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
