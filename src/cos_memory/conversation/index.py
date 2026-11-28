"""Compact derived index for the conversation tree."""
import os, tempfile
from pathlib import Path
from .schema import CONV_ID
from .tree import byte_len


def render_index(conn, max_bytes=4096, recent=8, conv_id=CONV_ID):
    total=conn.execute('SELECT COUNT(*) FROM ct_items WHERE conv_id=?',(conv_id,)).fetchone()[0]
    view=conn.execute('SELECT view_id,size FROM ct_views WHERE conv_id=? ORDER BY view_id DESC LIMIT 1',(conv_id,)).fetchone()
    pending=conn.execute('SELECT COUNT(*) FROM ct_work WHERE conv_id=?',(conv_id,)).fetchone()[0]
    head=f'# Conversation tree\n\n- 会話: {conv_id}\n- 件数: {total}\n- 最新 view: {view["view_id"] if view else "なし"} ({view["size"] if view else 0} bytes)\n- 未要約: {pending}\n\n'
    if byte_len(head+'## 直近の発言\\n') > max_bytes: raise ValueError('index fixed header exceeds max_bytes')
    usage='## 使い方\nct view\nct expand --id <id> --size <n>\nct search <query>\nct ask <query>\nct origin <id>\n\n'
    while True:
        rows=conn.execute('SELECT i.seq,i.occurred_at,i.role,n.line FROM ct_items i LEFT JOIN ct_nodes n ON n.conv_id=i.conv_id AND n.level=0 AND n.idx=i.seq WHERE i.conv_id=? ORDER BY i.seq DESC LIMIT ?',(conv_id,recent)).fetchall()
        tail='## 直近の発言\n'+'\n'.join(f'{r["seq"]}:1 {r["occurred_at"]} {r["role"]} {r["line"] or "未要約"}' for r in reversed(rows))
        text=head+usage+tail
        if byte_len(text)<=max_bytes: return text
        if recent==0: raise ValueError('index fixed header and usage exceed max_bytes')
        recent-=1


def write_index(path, text):
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix='.index-',dir=path.parent)
    try:
        os.fchmod(fd,0o600)
        with os.fdopen(fd,'w',encoding='utf-8') as f: f.write(text); f.flush(); os.fsync(f.fileno())
        os.replace(tmp,path); os.chmod(path,0o600)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)
