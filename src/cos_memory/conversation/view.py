"""Saved, compact conversation views (CT-DD-04)."""
from .schema import CONV_ID
from .tree import byte_len, PENDING_LABEL


def due(total, level, idx):
    k = idx >> 1
    last = (k + 1) * (2 ** (level + 1)) - 1
    return (total - last) / (2 ** level)


def validate_entries(entries, total):
    pos = 0
    for level, idx in entries:
        size = 2 ** level
        start = idx * size
        if start != pos or start % size or size < 1:
            return False
        pos += size
    return pos == total


def _expand_concat_entries(conn, entries, conv_id=CONV_ID):
    expanded = []
    for level, idx in entries:
        row = conn.execute('SELECT kind FROM ct_nodes WHERE conv_id=? AND level=? AND idx=?',(conv_id,level,idx)).fetchone()
        if level and row is not None and row['kind'] == 'concat':
            expanded.extend(_expand_concat_entries(conn, [(level-1, idx*2), (level-1, idx*2+1)], conv_id))
        else:
            expanded.append((level, idx))
    return expanded


def _render(conn, start, level, idx, conv_id=CONV_ID):
    size = 2 ** level
    row = conn.execute('SELECT line FROM ct_nodes WHERE conv_id=? AND level=? AND idx=?',(conv_id,level,idx)).fetchone()
    line = row['line'] if row else PENDING_LABEL
    project = conn.execute('SELECT state FROM ct_projects WHERE conv_id=? AND level=? AND idx=? ORDER BY rule_version DESC LIMIT 1',(conv_id,level,idx)).fetchone()
    label = ' 未判定' if project is None or project['state']=='unknown' else ''
    return f'{start}:{size}{label} {line}', row is None


def refresh_view(conn, limit_bytes=128000, target_bytes=64000, conv_id=CONV_ID):
    total=conn.execute('SELECT COUNT(*) FROM ct_items WHERE conv_id=?',(conv_id,)).fetchone()[0]
    saved=latest_view(conn, conv_id)
    if saved is None:
        entries=[(0,i) for i in range(total)]
    else:
        entries=list(saved['entries'])
        old_total=conn.execute('SELECT total FROM ct_views WHERE conv_id=? ORDER BY view_id DESC LIMIT 1',(conv_id,)).fetchone()[0]
        refreshed=[]
        for level,idx in entries:
            start=idx*(2**level)
            if start >= old_total:
                continue
            # Keep old compacted nodes; expand prior pending ranges so newly built descendants surface.
            exists=conn.execute('SELECT 1 FROM ct_nodes WHERE conv_id=? AND level=? AND idx=?',(conv_id,level,idx)).fetchone()
            if level and exists:
                refreshed.append((level,idx))
            elif level:
                refreshed.extend((0,n) for n in range(start,min(start+2**level,old_total)))
            else:
                refreshed.append((level,idx))
        refreshed.extend((0,i) for i in range(old_total,total))
        entries=refreshed
    # Size and shrink the rendered, concat-transparent sequence rather than
    # compacting first and expanding afterward (which can exceed the limit).
    entries = _expand_concat_entries(conn, entries, conv_id)
    warning=False
    def size_now(): return byte_len('\n'.join(_render(conn,idx*(2**lv),lv,idx,conv_id)[0] for lv,idx in entries))
    while size_now()>limit_bytes:
        candidates=[]
        for i in range(len(entries)-1):
            l,a=entries[i]; r,b=entries[i+1]
            if l==r and a%2==0 and b==a+1:
                parent=conn.execute('SELECT kind FROM ct_nodes WHERE conv_id=? AND level=? AND idx=?',(conv_id,l+1,a//2)).fetchone()
                if parent is not None and parent['kind'] != 'concat':
                    candidates.append((due(total,l,a), (a+1)*(2**(l+1))-1, i, l, a//2))
        if not candidates: warning=True; break
        _,_,i,l,p=min(candidates,key=lambda x:(-x[0],x[1]))
        entries[i:i+2]=[(l+1,p)]
        if size_now()<=target_bytes: break
    if not validate_entries(entries,total): raise ValueError('view coverage invalid')
    rendered=[]; pending=[]
    for lv,idx in entries:
        text,pend=_render(conn,idx*(2**lv),lv,idx,conv_id); rendered.append(text); pending.append(int(pend))
    body='\n'.join(rendered)
    conn.execute('SAVEPOINT ct_view_save')
    try:
        cur=conn.execute('INSERT INTO ct_views(conv_id,total,size,body,created_at) VALUES(?,?,?,?,CURRENT_TIMESTAMP)',(conv_id,total,byte_len(body),body))
        vid=cur.lastrowid
        conn.executemany('INSERT INTO ct_view_entries(view_id,ord,level,idx,pending) VALUES(?,?,?,?,?)',[(vid,n,l,i,pending[n]) for n,(l,i) in enumerate(entries)])
        conn.execute('RELEASE SAVEPOINT ct_view_save')
    except BaseException:
        conn.execute('ROLLBACK TO SAVEPOINT ct_view_save')
        conn.execute('RELEASE SAVEPOINT ct_view_save')
        raise
    return entries,warning


def latest_view(conn, conv_id=CONV_ID):
    row=conn.execute('SELECT * FROM ct_views WHERE conv_id=? ORDER BY view_id DESC LIMIT 1',(conv_id,)).fetchone()
    if row is None: return None
    return {'body':row['body'],'entries':[(x['level'],x['idx']) for x in conn.execute('SELECT level,idx FROM ct_view_entries WHERE view_id=? ORDER BY ord',(row['view_id'],))]}
