"""Explicit cross-session references; only an exact supplied log ID is linked."""
from __future__ import annotations


def attach(conn, source_log: str, source_seq: int, *, target_log: str | None, ref_type: str, candidate: str | None = None):
    state='linked' if target_log else 'unlinked'
    conn.execute('INSERT OR REPLACE INTO refs(source_log_id,source_seq,target_log_id,state,ref_type,candidate) VALUES (?,?,?,?,?,?)',
                 (source_log,source_seq,target_log,state,ref_type,candidate))


def from_leaf(conn, log_id: str, seq: int):
    """References emitted by a delegate/return leaf."""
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


def to_worker(conn, log_id: str):
    """Reverse lookup from a worker log to its originating delegate leaf."""
    return [dict(r) for r in conn.execute('SELECT * FROM refs WHERE target_log_id=? ORDER BY source_log_id,source_seq',(log_id,))]
