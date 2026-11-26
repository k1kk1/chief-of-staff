"""Knowledge references back to conversation leaves and existing digest evidence."""

import json
import os
from pathlib import Path
import subprocess


def read_workspace_status(root=None, *, run=None):
    """Read live Orca state for registered task launch receipts without changing Workspace files."""
    run = run or subprocess.run
    try:
        if root is None:
            configured = os.environ.get("CHIEF_OF_STAFF_WORKSPACE_ROOT")
            if configured:
                root = Path(configured).expanduser()
            else:
                home = Path(os.environ.get("HOME", str(Path.home())))
                data_home = os.environ.get("XDG_DATA_HOME")
                base = Path(data_home).expanduser() if data_home else home / ".local" / "share"
                root = base / "chief-of-staff" / "workspaces"
        else:
            root = Path(root).expanduser()
        if not root.is_absolute() or root.is_symlink():
            raise ValueError("Task Workspace root は絶対パスかつ非 symlink が必要")
        root = root.resolve(strict=False)
        if not root.exists():
            return [], "Task Workspace が見つからない"
        results = []
        for workspace in sorted(root.iterdir()):
            task_dir = workspace / "task"
            launches = task_dir / "launches"
            if workspace.is_symlink() or task_dir.is_symlink() or launches.is_symlink() or not launches.is_dir():
                continue
            for receipt in sorted(launches.glob("*.json")):
                if receipt.is_symlink() or not receipt.is_file():
                    continue
                session_id = receipt.stem
                proc = run(["orca", "agent", "read", session_id, "--limit", "10", "--json"],
                           text=True, capture_output=True)
                if proc.returncode:
                    raise ValueError(f"Orca session {session_id} を読めない")
                result = json.loads(proc.stdout)["result"]
                if result.get("orcaSessionId") != session_id or not isinstance(result.get("state"), str):
                    raise ValueError(f"Orca session {session_id} の応答が不正")
                repo_states = []
                repo_root = workspace / "repo"
                if repo_root.is_dir() and not repo_root.is_symlink():
                    for repo in sorted(repo_root.iterdir()):
                        if repo.is_symlink() or not repo.is_dir():
                            continue
                        git = run(["git", "-C", str(repo), "status", "--porcelain=v1", "--untracked-files=all"],
                                  text=True, capture_output=True)
                        if git.returncode:
                            raise ValueError(f"task {workspace.name} の repo 状態を読めない")
                        repo_states.append((repo.name, "dirty" if git.stdout.strip() else "clean"))
                results.append((workspace.name, session_id, result["state"], repo_states))
        if not results:
            return [], "確認対象の Pi セッションがない"
        return results, None
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        return [], str(exc) or type(exc).__name__


def knowledge_state(conn, knowledge_id, version=None):
    rows = conn.execute("""SELECT kind,id,version,status,scope,text FROM (
      SELECT 'memory' kind,memory_id id,version,status,scope,statement text FROM memory_entries WHERE memory_id=?
      UNION ALL SELECT 'skill',s.skill_id,v.version,v.status,s.scope,s.name FROM skills s JOIN skill_versions v USING(skill_id) WHERE s.skill_id=?)
      ORDER BY version""", (knowledge_id, knowledge_id)).fetchall()
    if version is not None:
        rows = [r for r in rows if str(r['version']) == str(version)]
    return rows


def origin_rows(conn, knowledge_id, version=None):
    sql = """SELECT r.seq,r.conv_id,i.session_id,i.message_uid,r.version FROM ct_refs r
      JOIN ct_items i ON i.conv_id=r.conv_id AND i.seq=r.seq
      WHERE r.ref_type='knowledge' AND r.ref_id=?"""
    args = [knowledge_id]
    if version is not None:
        sql += " AND r.version=?"; args.append(str(version))
    return conn.execute(sql + " ORDER BY r.conv_id,r.seq", args).fetchall()


def evidence_rows(conn, knowledge_id, version=None):
    sql = """SELECT o.version,o.origin,o.provider,o.model,o.effort,o.author,o.note,p.digest_id,
      d.session_id,e.source_id,e.generation,e.byte_start,z.byte_end
      FROM knowledge_origins o LEFT JOIN provenance p ON p.knowledge_id=o.knowledge_id AND p.version=o.version
      LEFT JOIN digests d ON d.digest_id=p.digest_id
      LEFT JOIN events e ON e.event_id=d.first_event_id
      LEFT JOIN events z ON z.event_id=d.last_event_id
      WHERE o.knowledge_id=?"""
    args = [knowledge_id]
    if version is not None:
        sql += " AND o.version=?"; args.append(str(version))
    return conn.execute(sql + " ORDER BY o.version,p.digest_id", args).fetchall()
