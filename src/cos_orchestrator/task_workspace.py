"""Hermes task-workspace metadata, Git worktrees, and Pi return receipts."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from typing import Mapping
import uuid

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
_FIELDS = ("Goal", "Context", "Constraints", "Done when")


def _name(value: str) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError("invalid task ID or repo alias")
    return value


def _inputs(brief: dict, project_ids: list[str], repos: dict[str, Path]) -> tuple[dict, list[str], dict[str, str]]:
    if not isinstance(brief, dict) or set(brief) != set(_FIELDS):
        raise ValueError("brief requires Goal, Context, Constraints, Done when")
    if any(not isinstance(brief[field], str) or not brief[field].strip() for field in _FIELDS):
        raise ValueError("brief fields must be nonempty text")
    if not project_ids or not isinstance(project_ids, list):
        raise ValueError("project_ids must be a nonempty list")
    projects = [_name(project) for project in project_ids]
    if len(set(projects)) != len(projects) or not repos or not isinstance(repos, dict):
        raise ValueError("projects and repos must be unique and nonempty")
    sources = {}
    for alias, path in repos.items():
        _name(alias)
        source = Path(path).resolve(strict=True)
        if not source.is_dir():
            raise ValueError("repository path must be a directory")
        sources[alias] = str(source)
    if len(set(sources.values())) != len(sources):
        raise ValueError("repository paths must be distinct")
    return brief.copy(), projects, sources


def _root(path: Path) -> Path:
    root = Path(path).expanduser()
    if not root.is_absolute() or root.is_symlink():
        raise ValueError("workspace root must be an absolute, non-symlink directory")
    root = root.resolve(strict=False)  # catch symlinks in parents before writing
    if any((parent / ".git").exists() or
           ((parent / "HEAD").is_file() and (parent / "objects").is_dir()
            and (parent / "refs").is_dir() and (parent / "config").is_file())
           for parent in (root, *root.parents)):
        raise ValueError("workspace root must be outside Git repositories")
    return root


def _safe_root(path: Path, sources: dict[str, str]) -> Path:
    root = _root(path)
    if any(root.is_relative_to(source) for source in sources.values()):
        raise ValueError("workspace root must be outside source repositories")
    return root


def default_root(env: Mapping[str, str] | None = None) -> Path:
    """Keep management workspaces outside registered source repositories."""
    environ = os.environ if env is None else env
    override = environ.get("CHIEF_OF_STAFF_WORKSPACE_ROOT")
    if override:
        return _root(Path(override))
    home = Path(environ.get("HOME", str(Path.home())))
    if not home.is_absolute():
        raise ValueError("HOME must be absolute")
    data_home = environ.get("XDG_DATA_HOME")
    base = Path(data_home) if data_home else home / ".local" / "share"
    return _root(base / "chief-of-staff" / "workspaces")


def create_task(root: Path, brief: dict, project_ids: list[str], repos: dict[str, Path],
                *, task_id: str | None = None) -> Path:
    """Create one task directory; similar text never silently resumes a task."""
    initial, projects, sources = _inputs(brief, project_ids, repos)
    task_id = _name(task_id or f"task-{uuid.uuid4().hex}")
    root = _safe_root(root, sources)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    workspace = root / task_id
    workspace.mkdir(mode=0o700)  # exclusive: an existing ID must not be overwritten
    task = workspace / "task"
    task.mkdir(mode=0o700)
    for part in ("changes", "launches", "returns", "notes"):
        (task / part).mkdir(mode=0o700)
    (workspace / "repo").mkdir(mode=0o700)
    record = {
        "schema_version": 1,
        "task_id": task_id,
        "project_ids": projects,
        "repos": sources,
        "brief": initial,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    # JSON is a YAML 1.2 subset. The stdlib can read it without a YAML parser.
    with open(task / "index.yaml", "x", encoding="utf-8", opener=lambda p, f: os.open(p, f, 0o600)) as out:
        json.dump(record, out, ensure_ascii=False, indent=2)
        out.write("\n")
    with open(task / "overview.md", "x", encoding="utf-8", opener=lambda p, f: os.open(p, f, 0o600)) as out:
        out.write(f"# Task Overview\n\n- task_id: {task_id}\n- state: created\n- last_verified_at: 未確認\n")
    return workspace


def resume_task(root: Path, task_id: str, brief: dict, project_ids: list[str], repos: dict[str, Path]) -> Path:
    """Resume an exact task only when its immutable identity still matches."""
    expected, projects, sources = _inputs(brief, project_ids, repos)
    workspace = _safe_root(root, sources) / _name(task_id)
    index = workspace / "task" / "index.yaml"
    if workspace.is_symlink() or (workspace / "task").is_symlink() or index.is_symlink():
        raise ValueError("workspace metadata cannot be a symlink")
    try:
        record = json.loads(index.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        raise ValueError("invalid task metadata") from None
    if not isinstance(record, dict) or not isinstance(record.get("brief"), dict):
        raise ValueError("invalid task metadata")
    if (record.get("schema_version") != 1 or record.get("task_id") != task_id
            or record.get("project_ids") != projects or record.get("repos") != sources
            or record.get("brief") != expected):
        raise ValueError("task identity mismatch; start a linked task or record a brief amendment")
    return workspace


def _git(source: Path, *args: str) -> str:
    proc = subprocess.run(["git", "-C", str(source), *args], text=True, capture_output=True)
    if proc.returncode:
        raise ValueError(f"git command failed: {' '.join(args)}") from None
    return proc.stdout.rstrip()  # keep the leading status column of porcelain output


def _common_dir(repo: Path) -> Path:
    path = Path(_git(repo, "rev-parse", "--git-common-dir"))
    return (path if path.is_absolute() else repo / path).resolve()


def _check_worktree(target: Path, source: Path, branch: str) -> None:
    if not target.is_absolute() or target.is_symlink() or not target.is_dir():
        raise ValueError("task worktree must be an absolute, non-symlink directory")
    if (Path(_git(target, "rev-parse", "--show-toplevel")).resolve() != target.resolve()
            or _git(target, "rev-parse", "--abbrev-ref", "HEAD") != branch
            or _common_dir(target) != _common_dir(source)):
        raise ValueError("task worktree belongs to another repository or branch")


def attach_worktree(workspace: Path, alias: str, *, orca: str = "orca") -> Path:
    """Attach the source HEAD to an Orca-managed task branch; never copy uncommitted state.

    Uncommitted source changes are recorded in task/source-changes/<alias>.json instead.
    """
    workspace = Path(workspace)
    alias = _name(alias)
    task_id = _name(workspace.name)
    if workspace.is_symlink() or (workspace / "task").is_symlink() or (workspace / "repo").is_symlink():
        raise ValueError("workspace directories cannot be symlinks")
    index = workspace / "task" / "index.yaml"
    if index.is_symlink():
        raise ValueError("workspace metadata cannot be a symlink")
    try:
        record = json.loads(index.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        raise ValueError("invalid task metadata") from None
    if not isinstance(record, dict) or record.get("schema_version") != 1 or record.get("task_id") != task_id:
        raise ValueError("invalid task metadata")
    sources = record.get("repos")
    if not isinstance(sources, dict) or alias not in sources or not isinstance(sources[alias], str):
        raise ValueError("repository alias is not registered in task metadata")
    source = Path(sources[alias]).resolve(strict=True)
    _safe_root(workspace.parent, {alias: str(source)})
    if Path(_git(source, "rev-parse", "--show-toplevel")).resolve() != source:
        raise ValueError("registered source is not a Git worktree root")
    branch = f"cos/{task_id}/{alias}"
    _git(source, "check-ref-format", "--branch", branch)
    legacy = workspace / "repo" / alias
    if legacy.exists() or legacy.is_symlink():
        # Orca cannot launch agents in worktrees it did not create.
        raise ValueError(f"{legacy} is not Orca-managed; remove it and branch {branch} before retry")
    receipts = workspace / "task" / "worktrees"
    if receipts.is_symlink():
        raise ValueError("workspace metadata cannot be a symlink")
    receipts.mkdir(mode=0o700, exist_ok=True)
    receipt = receipts / f"{alias}.json"
    if receipt.exists() or receipt.is_symlink():
        if receipt.is_symlink():
            raise ValueError("workspace metadata cannot be a symlink")
        try:
            target = Path(json.loads(receipt.read_text(encoding="utf-8"))["path"])
        except (json.JSONDecodeError, KeyError, TypeError):
            raise ValueError("invalid task worktree metadata") from None
        _check_worktree(target, source, branch)
        _record_source_changes(workspace, alias, source)
        return target
    _record_source_changes(workspace, alias, source)
    proc = subprocess.run([orca, "worktree", "create", "--repo", f"path:{source}",
                           "--name", f"cos-{task_id}-{alias}", "--branch", branch,
                           "--base-branch", _git(source, "rev-parse", "HEAD"),
                           "--no-parent", "--setup", "skip", "--json"],
                          text=True, capture_output=True)
    try:
        reply = json.loads(proc.stdout)
    except json.JSONDecodeError:
        reply = None
    if isinstance(reply, dict) and reply.get("ok") is False:
        error = reply.get("error")
        raise ValueError(f"orca refused the task worktree: {error.get('code') if isinstance(error, dict) else error}")
    try:
        if proc.returncode or reply.get("ok") is not True:
            raise TypeError
        worktree = reply["result"]["worktree"]
        target = Path(worktree["path"])
    except (AttributeError, KeyError, TypeError):
        raise ValueError("orca worktree reply is unknown; inspect `orca worktree list` before retry") from None
    _check_worktree(target, source, branch)
    with open(receipt, "x", encoding="utf-8", opener=lambda p, f: os.open(p, f, 0o600)) as out:
        json.dump({"alias": alias, "path": str(target), "branch": branch,
                   "orca_worktree_id": worktree.get("id")}, out, ensure_ascii=False)
        out.write("\n")
    return target


def _record_source_changes(workspace: Path, alias: str, source: Path) -> None:
    """Snapshot owner changes that stay in the source and are absent from the task worktree."""
    folder = workspace / "task" / "source-changes"
    if folder.is_symlink():
        raise ValueError("workspace metadata cannot be a symlink")
    folder.mkdir(mode=0o700, exist_ok=True)
    status = _git(source, "status", "--porcelain=v1", "--untracked-files=all")
    record = {"alias": alias, "source": str(source), "captured_at": datetime.now(timezone.utc).isoformat(),
              "changes": status.splitlines()}
    # Each delegation refreshes the snapshot; replace atomically so readers never see a partial file.
    fd, temp = tempfile.mkstemp(dir=folder, prefix=f".{alias}.", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(record, out, ensure_ascii=False, indent=2)
            out.write("\n")
        os.replace(temp, folder / f"{alias}.json")
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def source_changes(workspace: Path, alias: str) -> list[str]:
    """Return the last recorded uncommitted source changes for a repository alias."""
    path = Path(workspace) / "task" / "source-changes" / f"{_name(alias)}.json"
    if path.is_symlink():
        raise ValueError("workspace metadata cannot be a symlink")
    try:
        changes = json.loads(path.read_text(encoding="utf-8"))["changes"]
    except (json.JSONDecodeError, KeyError, TypeError):
        raise ValueError("invalid source change metadata") from None
    if not isinstance(changes, list) or not all(isinstance(line, str) for line in changes):
        raise ValueError("invalid source change metadata")
    return changes


def record_launch(workspace: Path, session_id: str, *, agent: str | None = None) -> Path:
    """Keep the agent session ID with this task before any return is accepted."""
    session_id = _name(session_id)
    receipt = {"session_id": session_id, "launched_at": datetime.now(timezone.utc).isoformat()}
    if agent is not None:
        receipt["agent"] = _name(agent)
    task = Path(workspace) / "task"
    pending = task / "launch-pending.json"
    destination = task / "launches" / f"{session_id}.json"
    if pending.is_symlink() or not pending.is_file() or destination.exists() or destination.is_symlink():
        raise ValueError("launch reservation is missing or session ID already exists")
    with pending.open("w", encoding="utf-8") as out:
        json.dump(receipt, out)
        out.write("\n")
        out.flush()
        os.fsync(out.fileno())
    os.replace(pending, destination)
    _overview(Path(workspace), "delegated", "未確認")
    return destination


def reserve_launch(workspace: Path) -> Path:
    """Durably reserve one task before Orca is called; unknown outcomes remain blocked."""
    ensure_task_idle(workspace)
    task = Path(workspace) / "task"
    pending = task / "launch-pending.json"
    with open(pending, "x", encoding="utf-8", opener=lambda p, f: os.open(p, f, 0o600)) as out:
        json.dump({"reserved_at": datetime.now(timezone.utc).isoformat()}, out)
        out.write("\n")
        out.flush()
        os.fsync(out.fileno())
    try:
        _check_prior_launches(task)
    except (OSError, ValueError):
        pending.unlink()  # this process has not called Orca yet
        raise
    return pending


def ensure_task_idle(workspace: Path) -> None:
    """Refuse a duplicate Pi launch while a return awaits review."""
    task = Path(workspace) / "task"
    pending = task / "launch-pending.json"
    if pending.exists() or pending.is_symlink():
        raise ValueError("Pi launch outcome is pending; inspect Orca before retry")
    _check_prior_launches(task)


def _check_prior_launches(task: Path) -> None:
    for launch in (task / "launches").glob("*.json"):
        session_id = _name(launch.stem)
        result = task / "returns" / f"{session_id}.json"
        verification = task / "returns" / f"{session_id}-verification.json"
        if launch.is_symlink() or not result.is_file() or verification.is_symlink() or not verification.is_file():
            raise ValueError("task already has a Pi session awaiting return or verification")
        try:
            outcome = json.loads(verification.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            raise ValueError("invalid Pi verification metadata") from None
        if not isinstance(outcome, dict) or outcome.get("done_when_met") is not False:
            raise ValueError("task is complete; record a brief amendment before restarting")


def _overview(workspace: Path, state: str, verified_at: str) -> None:
    path = workspace / "task" / "overview.md"
    if path.is_symlink():
        raise ValueError("overview cannot be a symlink")
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     prefix="overview-", delete=False) as out:
        out.write(f"# Task Overview\n\n- task_id: {_name(workspace.name)}\n"
                  f"- state: {state}\n- last_verified_at: {verified_at}\n")
        staged = Path(out.name)
    os.replace(staged, path)


def record_return(workspace: Path, session_id: str, report: str, *, verified: bool) -> Path:
    """Record a Pi return privately; never call an unverified claim complete."""
    workspace = Path(workspace)
    session_id = _name(session_id)
    launch = workspace / "task" / "launches" / f"{session_id}.json"
    if launch.is_symlink() or not launch.is_file():
        raise ValueError("session is not associated with this task")
    if verified:
        raise ValueError("Done when verification must be recorded separately")
    if not isinstance(report, str) or not report.strip():
        raise ValueError("Pi report is empty")
    destination = workspace / "task" / "returns" / f"{session_id}.json"
    with open(destination, "x", encoding="utf-8", opener=lambda p, f: os.open(p, f, 0o600)) as out:
        json.dump({"session_id": session_id, "report": report, "verified": False}, out, ensure_ascii=False)
        out.write("\n")
    _overview(workspace, "awaiting_verification", "未確認")
    return destination


def verify_return(workspace: Path, session_id: str, *, done_when_met: bool, evidence: list[str]) -> Path:
    """Hermes records its own Done when check, separate from the Pi report."""
    workspace = Path(workspace)
    session_id = _name(session_id)
    if not isinstance(done_when_met, bool) or not evidence or any(
            not isinstance(item, str) or not item.strip() for item in evidence):
        raise ValueError("verification needs a decision and evidence")
    launch = workspace / "task" / "launches" / f"{session_id}.json"
    report = workspace / "task" / "returns" / f"{session_id}.json"
    if launch.is_symlink() or not launch.is_file() or report.is_symlink() or not report.is_file():
        raise ValueError("Pi return has not been recorded for this session")
    try:
        launch_data = json.loads(launch.read_text(encoding="utf-8"))
        report_data = json.loads(report.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("invalid Pi launch or return receipt") from exc
    if (not isinstance(launch_data, dict) or launch_data.get("session_id") != session_id
            or not isinstance(report_data, dict) or report_data.get("session_id") != session_id
            or report_data.get("verified") is not False
            or not isinstance(report_data.get("report"), str) or not report_data["report"].strip()):
        raise ValueError("Pi return does not match the launched session")
    verified_at = datetime.now(timezone.utc).isoformat()
    destination = workspace / "task" / "returns" / f"{session_id}-verification.json"
    with open(destination, "x", encoding="utf-8", opener=lambda p, f: os.open(p, f, 0o600)) as out:
        json.dump({"session_id": session_id, "done_when_met": done_when_met,
                   "evidence": evidence, "verified_at": verified_at}, out, ensure_ascii=False)
        out.write("\n")
    _overview(workspace, "completed" if done_when_met else "blocked", verified_at)
    return destination


def collect_pi_return(workspace: Path, session_id: str, *, orca: str = "orca") -> Path:
    """Fetch only an associated, completed Pi session; leave its claim unverified."""
    workspace = Path(workspace)
    session_id = _name(session_id)
    launch = workspace / "task" / "launches" / f"{session_id}.json"
    if launch.is_symlink() or not launch.is_file():
        raise ValueError("session is not associated with this task")
    proc = subprocess.run([orca, "agent", "read", session_id, "--limit", "10", "--json"],
                          text=True, capture_output=True)
    if proc.returncode:
        raise ValueError("could not read Pi session")
    try:
        result = json.loads(proc.stdout)["result"]
        if result["orcaSessionId"] != session_id or result["state"] != "done":
            raise ValueError("Pi session is not complete or identity differs")
        reports = [entry["text"] for entry in result["entries"]
                   if entry.get("kind") == "message" and entry.get("role") == "assistant"
                   and isinstance(entry.get("text"), str) and entry["text"].strip()]
        if not reports:
            raise ValueError("Pi session has no final report")
    except (KeyError, TypeError, json.JSONDecodeError) as exc:
        raise ValueError("invalid Pi session response") from exc
    return record_return(workspace, session_id, reports[-1], verified=False)
