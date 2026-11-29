"""Explicit cross-session references; uncertain associations remain unlinked."""
from __future__ import annotations
import json
import os
from datetime import datetime
from pathlib import Path


def default_workspace_roots(environ=None) -> list[Path]:
    env=os.environ if environ is None else environ
    override=env.get('CHIEF_OF_STAFF_WORKSPACE_ROOT')
    if override: return [Path(override).expanduser()]
    home=Path(env.get('HOME',str(Path.home()))).expanduser()
    cos_home=Path(env.get('COS_HOME',str(home/'.cos'))).expanduser()
    base=Path(env.get('XDG_DATA_HOME',str(home/'.local/share'))).expanduser()
    # New COS task directories are authoritative; retain read-only discovery of old workspaces.
    return [cos_home/'tasks',base/'chief-of-staff'/'workspaces']


def default_workspace_root(environ=None) -> Path:
    """Return the current COS task directory root."""
    return default_workspace_roots(environ)[0]


def attach(conn, source_log: str, source_seq: int, *, target_log: str | None, ref_type: str, candidate: str | None = None):
    state='linked' if target_log else 'unlinked'
    conn.execute('INSERT OR REPLACE INTO refs(source_log_id,source_seq,target_log_id,state,ref_type,candidate) VALUES (?,?,?,?,?,?)',
                 (source_log,source_seq,target_log,state,ref_type,candidate))


def from_leaf(conn, log_id: str, seq: int):
    return [dict(r) for r in conn.execute('SELECT * FROM refs WHERE source_log_id=? AND source_seq=? ORDER BY ref_type',(log_id,seq))]


def resolve_candidates(conn):
    """Link pending references only when candidate is an exact existing log_id."""
    pending=conn.execute("SELECT source_log_id,source_seq,ref_type,candidate FROM refs WHERE state='unlinked' AND candidate IS NOT NULL").fetchall()
    for source_log,source_seq,ref_type,candidate in pending:
        candidates=conn.execute('SELECT log_id FROM logs WHERE log_id=?',(candidate,)).fetchall()
        if len(candidates)==1:
            exists=conn.execute("SELECT 1 FROM refs WHERE source_log_id=? AND source_seq=? AND target_log_id=? AND ref_type=?",
                                (source_log,source_seq,candidate,ref_type)).fetchone()
            if exists:
                conn.execute("DELETE FROM refs WHERE source_log_id=? AND source_seq=? AND target_log_id IS NULL AND ref_type=?",
                             (source_log,source_seq,ref_type))
            else:
                conn.execute("UPDATE refs SET target_log_id=?,state='linked' WHERE source_log_id=? AND source_seq=? AND ref_type=?",
                             (candidate,source_log,source_seq,ref_type))


def _reconcile_cos_tasks(conn, root: Path, redactor=None) -> int:
    """Resolve current ~/.cos/tasks/<task> entries from task.md and cwd metadata."""
    root=Path(root).expanduser()
    if not root.is_dir() or root.is_symlink(): return 0
    linked=0
    for task_dir in root.iterdir():
        task_file=task_dir/'task.md'; returns=task_dir/'returns'
        if task_dir.is_symlink() or task_file.is_symlink() or not task_file.is_file(): continue
        try: text=task_file.read_text(encoding='utf8')
        except OSError: continue
        workdir=None
        for line in text.splitlines():
            line=line.strip().lstrip('-* ').strip()
            if line.startswith('作業フォルダ:'):
                value=line.split(':',1)[1].strip()
                candidate=Path(value).expanduser()
                if candidate.is_absolute():
                    try: workdir=candidate.resolve()
                    except (OSError,RuntimeError): workdir=None
                break
        if workdir is None: continue
        launches=task_dir/'launches'
        if not launches.is_dir() or launches.is_symlink(): continue
        launch_records=[]
        invalid_launch=False
        for launch_path in launches.glob('*.json'):
            if launch_path.is_symlink():
                invalid_launch=True; continue
            try: record=json.loads(launch_path.read_text(encoding='utf8'))
            except (OSError,ValueError):
                invalid_launch=True; continue
            if (not isinstance(record,dict) or not all(isinstance(record.get(key),str) and record[key].strip()
                    for key in ('session_id','agent','project')) or launch_path.stem!=record['session_id']):
                invalid_launch=True; continue
            launch_records.append(record)
        # Current task.md format does not guarantee launch identity; cwd alone is not evidence.
        if invalid_launch or len(launch_records)!=1: continue
        launch=launch_records[0]
        project=launch['project']
        workdir=workdir.resolve()
        workers=[]
        for log_id,agent,log_project,cwd in conn.execute('SELECT log_id,agent,project,cwd FROM logs').fetchall():
            if (log_id.rsplit(':',1)[-1]!=launch['session_id'] or agent!=launch['agent']
                    or log_project!=project or not isinstance(cwd,str)): continue
            try:
                cwd_path=Path(cwd).resolve()
                if cwd_path==workdir or cwd_path.is_relative_to(workdir): workers.append(log_id)
            except (OSError,RuntimeError): continue
        if len(workers)!=1: continue
        worker=workers[0]
        delegates=conn.execute("SELECT m.log_id,m.seq,b.body,l.project FROM messages m JOIN message_bodies b USING(body_id) JOIN logs l USING(log_id) WHERE m.kind='delegate'").fetchall()
        delegate_candidates=[]
        for row in delegates:
            if row['project']!=project: continue
            for line in row['body'].splitlines():
                if not line.strip().startswith('作業フォルダ:'): continue
                value=Path(line.split(':',1)[1].strip()).expanduser()
                try: same_workdir=value.is_absolute() and value.resolve()==workdir
                except (OSError,RuntimeError): same_workdir=False
                if same_workdir:
                    delegate_candidates.append((row['log_id'],row['seq']))
                    break
        if len(delegate_candidates)==1:
            source_log,source_seq=delegate_candidates[0]
            confirmed=conn.execute("SELECT target_log_id FROM refs WHERE source_log_id=? AND source_seq=? AND ref_type='delegate' AND state='linked'",(source_log,source_seq)).fetchone()
            if confirmed is None or confirmed[0]==worker:
                attach(conn,source_log,source_seq,target_log=worker,ref_type='delegate'); linked+=1
        if not returns.is_dir() or returns.is_symlink(): continue
        for returned_path in returns.iterdir():
            if returned_path.is_symlink() or not returned_path.is_file() or returned_path.suffix!='.md': continue
            try: body=returned_path.read_text(encoding='utf8')
            except OSError: continue
            safe=redactor.redact_text(body)[0] if redactor else body
            leaves=conn.execute("SELECT m.log_id,m.seq FROM messages m JOIN message_bodies b USING(body_id) JOIN logs l USING(log_id) WHERE m.kind='return' AND b.body=? AND l.project=?",(safe,project)).fetchall()
            if len(leaves)!=1: continue
            source_log,source_seq=leaves[0]
            confirmed=conn.execute("SELECT target_log_id FROM refs WHERE source_log_id=? AND source_seq=? AND ref_type='return' AND state='linked'",(source_log,source_seq)).fetchone()
            worker=workers[0]
            if confirmed is None or confirmed[0]==worker:
                attach(conn,source_log,source_seq,target_log=worker,ref_type='return'); linked+=1
    return linked


def reconcile_task_workspaces(conn, root: Path, redactor=None) -> int:
    """Use launch receipts + matching worker cwd + a unique nearest delegate leaf.

    A link is made only when the launched native session ID identifies one log, its cwd
    is inside the exact Task Workspace, and one delegate leaf includes that absolute path.
    Ties, missing metadata, and absent candidates stay unlinked.
    """
    root=Path(root).expanduser()
    if not root.is_dir() or root.is_symlink(): return 0
    linked=_reconcile_cos_tasks(conn,root,redactor)
    for workspace in root.iterdir():
        task=workspace/'task'; index=task/'index.yaml'; launches=task/'launches'
        if workspace.is_symlink() or task.is_symlink() or index.is_symlink() or launches.is_symlink() or not index.is_file() or not launches.is_dir(): continue
        try: meta=json.loads(index.read_text(encoding='utf8'))
        except (OSError,ValueError): continue
        if not isinstance(meta,dict) or meta.get('task_id')!=workspace.name: continue
        returns=task/'returns'
        for receipt_path in launches.glob('*.json'):
            if receipt_path.is_symlink(): continue
            try: receipt=json.loads(receipt_path.read_text(encoding='utf8'))
            except (OSError,ValueError): continue
            if not isinstance(receipt,dict): continue
            session=receipt.get('session_id')
            if not isinstance(session,str) or receipt_path.stem!=session: continue
            worker_rows=conn.execute('SELECT log_id,cwd FROM logs').fetchall()
            workers=[]
            for log_id,cwd in worker_rows:
                if log_id.rsplit(':',1)[-1]!=session or not isinstance(cwd,str): continue
                if receipt.get('agent') and not log_id.startswith(f"session:{receipt['agent']}:"): continue
                try:
                    cwd_path=Path(cwd).resolve()
                    repo_root=(workspace/'repo').resolve()
                    inside=cwd_path.is_relative_to(repo_root) and cwd_path!=repo_root
                except OSError: inside=False
                if inside: workers.append(log_id)
            if len(workers)!=1: continue
            worker=workers[0]
            delegate_rows=conn.execute("SELECT m.log_id,m.seq,m.occurred_at,b.body,l.project FROM messages m JOIN message_bodies b USING(body_id) JOIN logs l USING(log_id) WHERE m.kind='delegate'").fetchall()
            worker_project=conn.execute('SELECT project FROM logs WHERE log_id=?',(worker,)).fetchone()[0]
            project_ids=meta.get('project_ids')
            candidates=[(log_id,seq,at) for log_id,seq,at,body,project in delegate_rows
                        if str(workspace.resolve()) in body
                        and not (project and worker_project and project!=worker_project)
                        and not (isinstance(project_ids,list) and project and project not in project_ids)
                        and not (isinstance(project_ids,list) and worker_project and worker_project not in project_ids)]
            launched=receipt.get('launched_at')
            try: launched_at=datetime.fromisoformat(launched.replace('Z','+00:00'))
            except (AttributeError,TypeError,ValueError): launched_at=None
            timed=[]
            if launched_at is not None:
                for log_id,seq,at in candidates:
                    try: delta=abs((datetime.fromisoformat(at.replace('Z','+00:00'))-launched_at).total_seconds())
                    except (AttributeError,TypeError,ValueError): continue
                    timed.append((delta,log_id,seq))
            timed.sort()
            if len(timed)==1:
                _,source_log,source_seq=timed[0]
                confirmed=conn.execute("SELECT target_log_id FROM refs WHERE source_log_id=? AND source_seq=? AND ref_type='delegate' AND state='linked'",(source_log,source_seq)).fetchone()
                if confirmed is None or confirmed[0]==worker:
                    attach(conn,source_log,source_seq,target_log=worker,ref_type='delegate')
                    linked+=1
            elif worker:
                # The worker log still exposes its unresolved candidate; never pick by title/cwd alone.
                first=conn.execute('SELECT seq FROM messages WHERE log_id=? ORDER BY seq LIMIT 1',(worker,)).fetchone()
                if first is not None:
                    attach(conn,worker,first[0],target_log=None,ref_type='delegate',candidate=f'{workspace.resolve()}#{session}')
            if returns.is_dir() and not returns.is_symlink():
                return_path=returns/f'{session}.json'
                if return_path.is_file() and not return_path.is_symlink():
                    try: returned=json.loads(return_path.read_text(encoding='utf8'))
                    except (OSError,ValueError): returned={}
                    if (isinstance(returned,dict) and returned.get('session_id')==session
                            and returned.get('verified') is False and isinstance(returned.get('report'),str)
                            and returned['report'].strip()):
                        safe_report=redactor.redact_text(returned['report'])[0] if redactor else returned['report']
                        leaves=conn.execute("SELECT m.log_id,m.seq FROM messages m JOIN message_bodies b USING(body_id) WHERE m.kind='return' AND b.body=?",(safe_report,)).fetchall()
                        if worker and len(leaves)==1:
                            source_log,source_seq=leaves[0]
                            confirmed=conn.execute("SELECT target_log_id FROM refs WHERE source_log_id=? AND source_seq=? AND ref_type='return' AND state='linked'",(source_log,source_seq)).fetchone()
                            if confirmed is None or confirmed[0]==worker:
                                attach(conn,source_log,source_seq,target_log=worker,ref_type='return')
                                first=conn.execute('SELECT seq FROM messages WHERE log_id=? ORDER BY seq LIMIT 1',(worker,)).fetchone()
                                if first is not None:
                                    conn.execute("DELETE FROM refs WHERE source_log_id=? AND source_seq=? AND target_log_id IS NULL AND ref_type='return'",(worker,first[0]))
                                linked+=1
                        elif worker:
                            worker_session=worker.rsplit(':',1)[-1]
                            if leaves:
                                for source_log,source_seq in leaves:
                                    # Candidate ambiguity cannot safely identify any old link to replace.
                                    attach(conn,source_log,source_seq,target_log=None,ref_type='return',candidate=f'session:{worker_session}')
                            else:
                                first=conn.execute('SELECT seq FROM messages WHERE log_id=? ORDER BY seq LIMIT 1',(worker,)).fetchone()
                                if first is not None:
                                    attach(conn,worker,first[0],target_log=None,ref_type='return',candidate=f'session:{worker_session}')
    return linked


def to_worker(conn, log_id: str):
    return [dict(r) for r in conn.execute('SELECT * FROM refs WHERE target_log_id=? ORDER BY source_log_id,source_seq',(log_id,))]
