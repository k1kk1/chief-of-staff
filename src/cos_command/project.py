"""`cos project list` / `cos project remove`: the registered projects (COS-019) and COS Memory's [[projects]].

A folder is registered when `cos` runs in it; these two undo a wrong one. add, merge and access stay
COS Memory's commands (cos_memory.cli), so `cos project` is one name for both lists.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Mapping

from cos_orchestrator import config as agent_config
from cos_orchestrator import projects

MEMORY_ACTIONS = ("add", "merge", "access")


def show(env: Mapping[str, str]) -> int:
    home = agent_config.cos_home(env)
    found = projects.registered(home)
    allowed = projects.memory_projects(env)
    print(f"登録済みプロジェクト（{projects.registry(home)}）:")
    if not found:
        print("  なし（プロジェクトのフォルダで cos を打つと登録される）")
    covered = set()
    for project in found:
        memory = None if allowed is None else projects.in_memory(project, allowed)
        covered.add(memory)
        marker = projects.marker_state(project) or "目印あり"
        listed = projects.UNKNOWN if allowed is None else (memory or "なし")
        print(f"  {project.slug}  {project.root}  {marker}  [[projects]] {listed}")
    if allowed is None:
        print(f"COS Memory の [[projects]]: {projects.UNKNOWN}（設定を読めない）")
    else:
        others = [(pid, paths) for pid, paths in allowed if pid not in covered]
        if others:
            print("COS Memory の [[projects]] だけにあるもの:")
            for pid, paths in others:
                print(f"  {pid}  paths={json.dumps(list(paths), ensure_ascii=False)}")
    if found:
        print("間違えて登録したら: cos project remove <slug>")
    return 0


def remove(env: Mapping[str, str], name: str) -> int:
    home = agent_config.cos_home(env)
    if any(project.slug == name for project in projects.registered(home)):
        try:
            notes = projects.unregister(home, name, env)
        except (OSError, ValueError) as exc:
            print(f"cos project remove: {exc}", file=sys.stderr)
            return 1
        print("\n".join(f"project remove: {note}" for note in notes))
        return 0
    allowed = projects.memory_projects(env) or []
    if any(pid == name for pid, _ in allowed):  # a [[projects]] entry made without registration (cos project add)
        from cos_memory import project_access
        from cos_memory.config import ConfigError, resolve_paths
        config = resolve_paths(dict(env)).config
        try:
            project_access.remove(config, name)
        except (ConfigError, OSError) as exc:
            print(f"cos project remove: {exc}", file=sys.stderr)
            return 1
        print(f"project remove: COS Memory の [[projects]] から {name} を消した（{config}）\n"
              "project remove: 学習済みの知識と取り込んだ会話の記録は残す")
        return 0
    print(f"cos project remove: {name} は登録にも COS Memory の [[projects]] にも無い（cos project list で確認）",
          file=sys.stderr)
    return 2


def main(argv: list[str] | None = None, *, env: Mapping[str, str] | None = None) -> int:
    environ = os.environ if env is None else env
    parser = argparse.ArgumentParser(prog="cos project", description=(
        "List or remove registered projects. A folder is registered when cos runs in it. "
        "add, merge and access manage COS Memory's [[projects]] (cos project add --help)"))
    actions = parser.add_subparsers(dest="action")
    actions.add_parser("list", help="registrations, their markers and COS Memory's [[projects]]")
    removing = actions.add_parser("remove", help="remove the marker, the registration and its [[projects]] entry; "
                                                 "knowledge and conversation records stay")
    removing.add_argument("slug")
    args = parser.parse_args(argv)
    if args.action == "remove":
        return remove(environ, args.slug)
    return show(environ)
