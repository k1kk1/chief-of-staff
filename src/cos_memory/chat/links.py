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
    return [cos_home/'tasks',base/'chief-of-staff'/'workspaces']


def default_workspace_root(environ=None) -> Path:
    """Return the current COS task directory root."""
    return default_workspace_roots(environ)[0]


def attach(conn, source_log: str, source_seq: int, *, target_log: str | None, ref_type: str, candidate: str | None = None, origin: str | None = None):
    state='linked' if target_log else 'unlinked'
    if target_log is None:
        # SQLite treats NULLs as distinct in the composite primary key.
        rows=conn.execute("SELECT rowid FROM refs WHERE source_log_id=? AND source_seq=? AND target_log_id IS NULL AND state='unlinked' AND ref_type=? AND candidate IS ? ORDER BY rowid",
                          (source_log,source_seq,ref_type,candidate)).fetchall()
        if candidate is not None and ref_type=='return':
            from .store import ensure_ref_evidence
            ensure_ref_evidence(conn)
            key=(source_log,source_seq,ref_type,candidate)
            evidence=conn.execute('SELECT origin FROM chat_ref_evidence WHERE source_log_id=? AND source_seq=? AND ref_type=? AND candidate=?',key).fetchone()
            kind=origin if origin in ('target','sender') else 'unknown'
            # Legacy rows lack provenance; preserve their conservative status.
            # For known observations an explicit target is stronger than a
            # sender hint, even if both yield the same pending candidate.
            if rows and (evidence is None or evidence[0]=='unknown' or kind=='unknown'):
                kind='unknown'
            elif evidence and evidence[0]=='target':
                kind='target'
            conn.execute('INSERT OR REPLACE INTO chat_ref_evidence VALUES (?,?,?,?,?)',(*key,kind))
        if rows:
            conn.executemany('DELETE FROM refs WHERE rowid=?', rows[1:])
            return
    conn.execute('INSERT OR REPLACE INTO refs(source_log_id,source_seq,target_log_id,state,ref_type,candidate) VALUES (?,?,?,?,?,?)',
                 (source_log,source_seq,target_log,state,ref_type,candidate))


def from_leaf(conn, log_id: str, seq: int):
    return [dict(r) for r in conn.execute('SELECT * FROM refs WHERE source_log_id=? AND source_seq=? ORDER BY ref_type',(log_id,seq))]


def _deduplicate_pending(conn):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='refs'").fetchone(): return
    conn.execute("""DELETE FROM refs WHERE rowid IN (
        SELECT rowid FROM refs WHERE target_log_id IS NULL AND state='unlinked'
        AND rowid NOT IN (SELECT MIN(rowid) FROM refs
            WHERE target_log_id IS NULL AND state='unlinked'
            GROUP BY source_log_id,source_seq,ref_type,candidate))""")


def resolve_candidates(conn):
    """Deduplicate old pending refs and resolve only unambiguous identities."""
    from .store import ensure_ref_evidence
    ensure_ref_evidence(conn)
    _deduplicate_pending(conn)
    pending=conn.execute("SELECT rowid,source_log_id,source_seq,ref_type,candidate FROM refs WHERE state='unlinked' AND target_log_id IS NULL AND candidate IS NOT NULL ORDER BY rowid").fetchall()
    for rowid,source_log,source_seq,ref_type,candidate in pending:
        evidence=conn.execute('SELECT origin FROM chat_ref_evidence WHERE source_log_id=? AND source_seq=? AND ref_type=? AND candidate=?',
                              (source_log,source_seq,ref_type,candidate)).fetchone() if ref_type=='return' else None
        if evidence and evidence[0]=='target':
            target=candidate if conn.execute('SELECT 1 FROM logs WHERE log_id=?',(candidate,)).fetchone() else None
        elif ref_type=='return':
            if not evidence or evidence[0]!='sender': continue
            # Return candidates can be native sender IDs, not exact log IDs.
            # Match the same agent/session rules used at ingestion, including
            # colon-containing IDs which can share a final component.
            parts=candidate.split(':',2)
            if len(parts)==3 and parts[0]=='session':
                prefix=f'session:{parts[1]}:'; sender=parts[2]
            elif ':' not in candidate:
                prefix=None; sender=candidate
            else:
                # Workspace reconciliation's session:<id> is ambiguous evidence.
                continue
            matches=[row[0] for row in conn.execute('SELECT log_id FROM logs')
                     if row[0].rsplit(':',1)[-1]==sender and (prefix is None or row[0].startswith(prefix))]
            target=matches[0] if len(matches)==1 else None
        else:
            target=candidate if conn.execute('SELECT 1 FROM logs WHERE log_id=?',(candidate,)).fetchone() else None
        if target is not None:
            exists=conn.execute("SELECT 1 FROM refs WHERE source_log_id=? AND source_seq=? AND target_log_id=? AND ref_type=?",
                                (source_log,source_seq,target,ref_type)).fetchone()
            if exists:
                # Only this exact resolved duplicate is redundant; other candidates and
                # already linked targets on the same leaf are independent evidence.
                conn.execute('DELETE FROM refs WHERE rowid=?',(rowid,))
            else:
                conn.execute("UPDATE refs SET target_log_id=?,state='linked' WHERE rowid=?",
                             (target,rowid))
            if evidence:
                conn.execute('DELETE FROM chat_ref_evidence WHERE source_log_id=? AND source_seq=? AND ref_type=? AND candidate=?',
                             (source_log,source_seq,ref_type,candidate))


def _parse_workdir(text: str) -> Path | None:
    found=[]
    for line in text.splitlines():
        line=line.strip().lstrip('-* ').strip()
        if not line.startswith('作業フォルダ:'): continue
        value=Path(line.split(':',1)[1].strip()).expanduser()
        try:
            if value.is_absolute(): found.append(value.resolve())
        except (OSError,RuntimeError):
            return None
    return found[0] if len(found)==1 else None


def _delegate_task_ref(body: str, task_dir: Path) -> bool:
    expected={f'委任: ~/.cos/tasks/{task_dir.name}',f'委任: {task_dir.expanduser()}'}
    refs=[]
    for line in body.splitlines():
        line=line.strip().lstrip('-* ').strip()
        if line.startswith('委任:'): refs.append(line)
    return len(refs)==1 and refs[0] in expected


def _reconcile_cos_tasks(conn, root: Path, redactor=None) -> int:
    """Link task.md/returns to every project-consistent log for its exclusive worktree."""
    root=Path(root).expanduser()
    if not root.is_dir() or root.is_symlink(): return 0
    tasks=[]
    for task_dir in root.iterdir():
        task_file=task_dir/'task.md'
        if task_dir.is_symlink() or task_file.is_symlink() or not task_file.is_file(): continue
        try: task_text=task_file.read_text(encoding='utf8')
        except OSError: continue
        workdir=_parse_workdir(task_text)
        if workdir is not None: tasks.append((task_dir,workdir,task_dir/'returns'))
    ownership={}
    for entry in tasks: ownership.setdefault(entry[1],[]).append(entry)
    linked=0
    delegates=conn.execute("SELECT m.log_id,m.seq,b.body,l.project FROM messages m JOIN message_bodies b USING(body_id) JOIN logs l USING(log_id) WHERE m.kind='delegate'").fetchall()
    logs=conn.execute('SELECT log_id,project,cwd FROM logs').fetchall()
    for task_dir,workdir,returns in tasks:
        # A worktree shared by multiple tasks cannot identify the intended task.
        if len(ownership.get(workdir,()))!=1: continue
        delegate_rows=[]
        for row in delegates:
            if not row['project'] or not _delegate_task_ref(row['body'],task_dir): continue
            if _parse_workdir(row['body'])==workdir:
                delegate_rows.append(row)
        projects={row['project'] for row in delegate_rows}
        # Unscoped or multi-project task evidence cannot determine a safe target set.
        if len(projects)!=1: continue
        project=next(iter(projects))
        source_logs={row['log_id'] for row in delegate_rows}
        workers=[]
        for log in logs:
            if log['log_id'] in source_logs or log['project']!=project or not isinstance(log['cwd'],str): continue
            try:
                cwd=Path(log['cwd']).resolve()
                if cwd==workdir or cwd.is_relative_to(workdir): workers.append(log['log_id'])
            except (OSError,RuntimeError): continue
        for source in delegate_rows:
            targets=[worker for worker in workers if worker!=source['log_id']]
            for worker in targets:
                confirmed=conn.execute("SELECT 1 FROM refs WHERE source_log_id=? AND source_seq=? AND target_log_id=? AND ref_type='delegate' AND state='linked'",
                                       (source['log_id'],source['seq'],worker)).fetchone()
                if confirmed: continue
                attach(conn,source['log_id'],source['seq'],target_log=worker,ref_type='delegate'); linked+=1
        if not returns.is_dir() or returns.is_symlink(): continue
        for returned_path in returns.iterdir():
            if returned_path.is_symlink() or not returned_path.is_file() or returned_path.suffix!='.md': continue
            try: body=returned_path.read_text(encoding='utf8')
            except OSError: continue
            safe=redactor.redact_text(body)[0] if redactor else body
            return_refs=(str(returned_path),f'~/.cos/tasks/{task_dir.name}/returns/{returned_path.name}',
                         f'{task_dir.expanduser()}/returns/{returned_path.name}')
            return_refs=tuple(redactor.redact_text(value)[0] if redactor else value for value in return_refs)
            possible=conn.execute("SELECT m.log_id,m.seq,b.body FROM messages m JOIN message_bodies b USING(body_id) JOIN logs l USING(log_id) WHERE m.kind='return' AND l.project=?",(project,)).fetchall()
            leaves=[(row['log_id'],row['seq']) for row in possible
                    if row['body']==safe or any(ref in row['body'] for ref in return_refs)]
            if len(leaves)!=1: continue
            for source_log,source_seq in leaves:
                for worker in workers:
                    confirmed=conn.execute("SELECT 1 FROM refs WHERE source_log_id=? AND source_seq=? AND target_log_id=? AND ref_type='return' AND state='linked'",(source_log,source_seq,worker)).fetchone()
                    if confirmed: continue
                    attach(conn,source_log,source_seq,target_log=worker,ref_type='return'); linked+=1
    return linked


def reconcile_task_workspaces(conn, root: Path, redactor=None) -> int:
    """Use launch receipts + matching worker cwd + a unique nearest delegate leaf.

    A link is made only when the launched native session ID identifies one log, its cwd
    is inside the exact Task Workspace, and one delegate leaf includes that absolute path.
    Ties, missing metadata, and absent candidates stay unlinked.
    """
    _deduplicate_pending(conn)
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
