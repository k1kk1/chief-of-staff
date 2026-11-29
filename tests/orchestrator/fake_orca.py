"""A synthetic Orca CLI that creates real Git worktrees under its own directory."""
from __future__ import annotations

from pathlib import Path
import sys

SCRIPT = r'''
import json, os, subprocess, sys, time
from pathlib import Path

home = Path(__file__).resolve().parent
argv = sys.argv[1:]
with open(home / "calls.jsonl", "a", encoding="utf-8") as log:
    log.write(json.dumps({"argv": argv, "cwd": os.getcwd()}) + "\n")
if os.environ.get("ORCA_CAPTURE"):
    Path(os.environ["ORCA_CAPTURE"]).write_text(json.dumps({"argv": argv, "cwd": os.getcwd()}))

def option(name):
    return argv[argv.index(name) + 1]

def refuse(code):
    print(json.dumps({"ok": False, "error": {"code": code, "message": code}}))
    sys.exit(1)

if argv[:2] == ["worktree", "create"]:
    if os.environ.get("ORCA_CREATE_REFUSE") == "1":
        refuse("repo_not_found")
    path = home.parent / "orca-worktrees" / option("--name")
    path.parent.mkdir(exist_ok=True)
    subprocess.run(["git", "-C", option("--repo").removeprefix("path:"), "worktree", "add", "-q",
                    "-b", option("--branch"), str(path), option("--base-branch")], check=True)
    print(json.dumps({"ok": True, "result": {"worktree": {
        "id": "synthetic-repo::" + str(path), "path": str(path),
        "branch": "refs/heads/" + option("--branch")}}}))
elif argv[:2] == ["agent", "installed"]:
    if os.environ.get("ORCA_INSTALLED_FAIL") == "1":
        sys.exit(1)
    print(json.dumps({"ok": True, "result": {"agents": [
        {"id": name, "name": name, "default": name == "claude"} for name in ("claude", "codex", "pi", "hermes")]}}))
elif argv[:2] in (["chat", "rename"], ["terminal", "rename"]):
    if os.environ.get("ORCA_RENAME_FAIL") == "1":
        refuse("rename_failed")
    print(json.dumps({"ok": True, "result": {}}))
elif argv[:2] == ["agent", "list"]:
    if os.environ.get("ORCA_LIST_FAIL") == "1":
        sys.exit(1)
    print(json.dumps({"ok": True, "result": {"agents": json.loads(os.environ.get("ORCA_AGENTS", "[]"))}}))
elif argv[:2] == ["worktree", "list"]:
    print(json.dumps({"ok": True, "result": {"worktrees": json.loads(os.environ.get("ORCA_WORKTREES", "[]"))}}))
elif argv[:2] == ["repo", "add"]:
    print(json.dumps({"ok": True, "result": {"repo": {"path": option("--path")}}}))
elif argv[:2] == ["automations", "runs"]:
    if os.environ.get("ORCA_RUNS_FAIL") == "1":
        sys.exit(1)
    print(json.dumps({"ok": True, "result": {"runs": json.loads(os.environ.get("ORCA_RUNS", "[]"))}}))
elif argv[:2] == ["agent", "read"]:
    print(json.dumps({"result": {"orcaSessionId": "synthetic-pi", "state": "done",
                                 "entries": [{"kind": "message", "role": "assistant", "text": "Pi verified output"}]}}))
else:
    count = Path(os.environ.get("ORCA_LAUNCH_COUNT", home / "launch-count.txt"))
    count.write_text(str(int(count.read_text()) + 1 if count.exists() else 1))
    if os.environ.get("ORCA_SLEEP") == "1":
        time.sleep(0.5)
    if os.environ.get("ORCA_LAUNCH_REFUSE") == "1":
        refuse("selector_not_found")
    if os.environ.get("ORCA_BAD_REPLY") == "1":
        print("not-json")
    else:
        kind = os.environ.get("ORCA_LAUNCH_KIND", "chat")
        outcome = {"kind": kind, "sessionId": "synthetic-pi"}
        if kind == "terminal":
            outcome["handle"] = "term_synthetic"
        print(json.dumps({"ok": True, "result": {"outcome": outcome}}))
'''


def install(bin_dir: Path) -> Path:
    """Write an executable `orca` into bin_dir; its calls are logged to calls.jsonl."""
    bin_dir.mkdir(exist_ok=True)
    orca = bin_dir / "orca"
    orca.write_text(f"#!{sys.executable}\n{SCRIPT}", encoding="utf-8")
    orca.chmod(0o755)
    return orca


def finish_setup(cos_home: Path, memory_home: Path) -> None:
    """What `cos setup` leaves behind besides config.toml, so `cos start` is allowed to run (COS-013)."""
    from cos_orchestrator import projects
    projects.place_rules(cos_home)
    memory_home.mkdir(parents=True, exist_ok=True)
    (memory_home / "config.toml").touch()


def calls(orca: Path) -> list[dict]:
    log = orca.parent / "calls.jsonl"
    if not log.exists():
        return []
    import json
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
