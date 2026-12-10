"""Explicit cross-session references; uncertain associations remain unlinked."""
from __future__ import annotations


def attach(conn, source_log: str, source_seq: int, *, target_log: str | None, ref_type: str,
           candidate: str | None = None, origin: str | None = None):
    state = "linked" if target_log else "unlinked"
    if target_log is None:
        rows = conn.execute(
            "SELECT rowid FROM refs WHERE source_log_id=? AND source_seq=? AND target_log_id IS NULL "
            "AND state='unlinked' AND ref_type=? AND candidate IS ? ORDER BY rowid",
            (source_log, source_seq, ref_type, candidate),
        ).fetchall()
        if candidate is not None and ref_type == "return":
            key = (source_log, source_seq, ref_type, candidate)
            evidence = conn.execute(
                "SELECT origin FROM chat_ref_evidence WHERE source_log_id=? AND source_seq=? AND ref_type=? AND candidate=?",
                key,
            ).fetchone()
            kind = origin if origin in ("target", "sender") else "unknown"
            if rows and (evidence is None or evidence[0] == "unknown" or kind == "unknown"):
                kind = "unknown"
            elif evidence and evidence[0] == "target":
                kind = "target"
            conn.execute("INSERT OR REPLACE INTO chat_ref_evidence VALUES (?,?,?,?,?)", (*key, kind))
        if rows:
            conn.executemany("DELETE FROM refs WHERE rowid=?", rows[1:])
            return
    conn.execute(
        "INSERT OR REPLACE INTO refs(source_log_id,source_seq,target_log_id,state,ref_type,candidate) VALUES (?,?,?,?,?,?)",
        (source_log, source_seq, target_log, state, ref_type, candidate),
    )


def from_leaf(conn, log_id: str, seq: int):
    return [dict(r) for r in conn.execute("SELECT * FROM refs WHERE source_log_id=? AND source_seq=? ORDER BY ref_type", (log_id, seq))]


def _deduplicate_pending(conn):
    conn.execute("""DELETE FROM refs WHERE rowid IN (
        SELECT rowid FROM refs WHERE target_log_id IS NULL AND state='unlinked'
        AND rowid NOT IN (SELECT MIN(rowid) FROM refs
            WHERE target_log_id IS NULL AND state='unlinked'
            GROUP BY source_log_id,source_seq,ref_type,candidate))""")


def resolve_candidates(conn):
    """Deduplicate pending refs and resolve only unambiguous identities."""
    _deduplicate_pending(conn)
    pending = conn.execute(
        "SELECT rowid,source_log_id,source_seq,ref_type,candidate FROM refs "
        "WHERE state='unlinked' AND target_log_id IS NULL AND candidate IS NOT NULL ORDER BY rowid"
    ).fetchall()
    for rowid, source_log, source_seq, ref_type, candidate in pending:
        evidence = conn.execute(
            "SELECT origin FROM chat_ref_evidence WHERE source_log_id=? AND source_seq=? AND ref_type=? AND candidate=?",
            (source_log, source_seq, ref_type, candidate),
        ).fetchone() if ref_type == "return" else None
        if evidence and evidence[0] == "target":
            target = candidate if conn.execute("SELECT 1 FROM logs WHERE log_id=?", (candidate,)).fetchone() else None
        elif ref_type == "return":
            if not evidence or evidence[0] != "sender":
                continue
            parts = candidate.split(":", 2)
            if len(parts) == 3 and parts[0] == "session":
                prefix = f"session:{parts[1]}:"
                sender = parts[2]
            elif ":" not in candidate:
                prefix = None
                sender = candidate
            else:
                continue
            matches = [
                row[0] for row in conn.execute("SELECT log_id FROM logs")
                if row[0].rsplit(":", 1)[-1] == sender and (prefix is None or row[0].startswith(prefix))
            ]
            target = matches[0] if len(matches) == 1 else None
        else:
            target = candidate if conn.execute("SELECT 1 FROM logs WHERE log_id=?", (candidate,)).fetchone() else None
        if target is not None:
            exists = conn.execute(
                "SELECT 1 FROM refs WHERE source_log_id=? AND source_seq=? AND target_log_id=? AND ref_type=?",
                (source_log, source_seq, target, ref_type),
            ).fetchone()
            if exists:
                conn.execute("DELETE FROM refs WHERE rowid=?", (rowid,))
            else:
                conn.execute("UPDATE refs SET target_log_id=?,state='linked' WHERE rowid=?", (target, rowid))
            if evidence:
                conn.execute(
                    "DELETE FROM chat_ref_evidence WHERE source_log_id=? AND source_seq=? AND ref_type=? AND candidate=?",
                    (source_log, source_seq, ref_type, candidate),
                )


def to_worker(conn, log_id: str):
    return [dict(r) for r in conn.execute("SELECT * FROM refs WHERE target_log_id=? ORDER BY source_log_id,source_seq", (log_id,))]
