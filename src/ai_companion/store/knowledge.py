"""知識候補の検証・版公開と事後ライフサイクル（詳細設計 §10.5）。"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from .db import write_transaction
from ..util import now_iso


class InvalidProposal(ValueError):
    """候補検証に失敗。"""


def _current(conn: sqlite3.Connection, kind: str, target: str):
    table = "memory_entries" if kind == "memory" else "skill_versions"
    col = "memory_id" if kind == "memory" else "skill_id"
    return conn.execute(f"SELECT version FROM {table} WHERE {col}=? AND status='published' ORDER BY version DESC LIMIT 1", (target,)).fetchone()


def publish_proposal(conn: sqlite3.Connection, proposal_id: str, *, actor: str = "auto", at: str | None = None) -> str:
    """検証済み候補を原子的に公開。候補不正は quarantined、protect/scope例外は保留。"""
    at = at or now_iso()
    with write_transaction(conn):
        p = conn.execute("SELECT * FROM knowledge_proposals WHERE proposal_id=?", (proposal_id,)).fetchone()
        if p is None:
            raise KeyError(proposal_id)
        if p["state"] not in ("draft", "pending_approval"):
            return p["state"]
        text, kind, scope = p["candidate_text"], p["type"], p["scope"]
        try:
            if not text or not isinstance(text, str) or len(text) > (300 if kind == "memory" else 8000):
                raise InvalidProposal("candidate length")
            if kind not in ("memory", "skill_new", "skill_patch") or not scope:
                raise InvalidProposal("candidate metadata")
            evidence = json.loads(p["evidence_json"])
            digest = evidence.get("digest_id")
            digest_row = conn.execute("SELECT project_id FROM digests WHERE digest_id=?", (digest,)).fetchone()
            if not digest_row:
                raise InvalidProposal("missing evidence")
            if scope != "global" and scope != digest_row["project_id"]:
                raise InvalidProposal("scope does not match evidence project")
        except (ValueError, TypeError, json.JSONDecodeError, AttributeError, InvalidProposal):
            conn.execute("UPDATE knowledge_proposals SET state='rejected' WHERE proposal_id=?", (proposal_id,))
            return "rejected"
        if kind == "skill_patch":
            row = conn.execute("SELECT protected, scope FROM skills WHERE skill_id=?", (p["target_id"],)).fetchone()
            if row is None:
                conn.execute("UPDATE knowledge_proposals SET state='rejected' WHERE proposal_id=?", (proposal_id,))
                return "rejected"
            if row["protected"] or scope == "global":
                conn.execute("UPDATE knowledge_proposals SET state='pending_approval' WHERE proposal_id=?", (proposal_id,))
                return "pending_approval"
        elif scope == "global":
            conn.execute("UPDATE knowledge_proposals SET state='pending_approval' WHERE proposal_id=?", (proposal_id,))
            return "pending_approval"
        target = p["target_id"] or p["proposal_id"]
        if conn.execute("SELECT 1 FROM knowledge_tombstones WHERE knowledge_id=?", (target,)).fetchone():
            conn.execute("UPDATE knowledge_proposals SET state='rejected' WHERE proposal_id=?", (proposal_id,))
            return "rejected"
        current = _current(conn, "memory" if kind == "memory" else "skill", target) if kind != "skill_new" else None
        version = (int(current["version"]) if current else 0) + 1
        if (current is not None and p["base_version"] is not None and int(p["base_version"]) != int(current["version"])) or (current is None and p["base_version"] not in (None, 0)):
            conn.execute("UPDATE knowledge_proposals SET state='conflict' WHERE proposal_id=?", (proposal_id,))
            return "conflict"
        if kind == "memory":
            if current: conn.execute("UPDATE memory_entries SET status='superseded' WHERE memory_id=? AND status='published'", (target,))
            conn.execute("INSERT INTO memory_entries VALUES (?,?,?,?,?,?)", (target, version, scope, text, "published", at))
        else:
            if kind == "skill_new":
                conn.execute("INSERT INTO skills(skill_id,name,scope) VALUES(?,?,?)", (target, p["summary"], scope))
            if current: conn.execute("UPDATE skill_versions SET status='superseded' WHERE skill_id=? AND status='published'", (target,))
            conn.execute("INSERT INTO skill_versions VALUES (?,?,?,?,?,?)", (target, version, text, hashlib.sha256(text.encode()).hexdigest(), "published", at))
        conn.execute("UPDATE knowledge_proposals SET state='approved' WHERE proposal_id=?", (proposal_id,))
        cur = conn.execute("INSERT INTO approvals(proposal_id,action,knowledge_id,from_version,to_version,actor,note,decided_at) VALUES(?,'approve',?,?,?,?,?,?)", (proposal_id,target, int(current["version"]) if current else None,version,actor,"auto publish",at))
        conn.execute("INSERT OR IGNORE INTO provenance(knowledge_id,version,digest_id,evidence_kind) VALUES(?,?,?,'candidate')", (target,version,digest))
        conn.execute("INSERT OR REPLACE INTO projections(target_id,project_id,agent_kind,knowledge_revision,content_hash,state) VALUES(?,?,?,?,?,'planned')", (scope+"|all",scope,"all",cur.lastrowid,hashlib.sha256(text.encode()).hexdigest()))
        return "approved"


def _operate(conn, knowledge_id, action, *, actor, note, at):
    rows = conn.execute("SELECT version FROM memory_entries WHERE memory_id=? UNION ALL SELECT version FROM skill_versions WHERE skill_id=? ORDER BY version", (knowledge_id, knowledge_id)).fetchall()
    if not rows: raise KeyError(knowledge_id)
    v = int(rows[-1]["version"])
    conn.execute("UPDATE memory_entries SET status='revoked' WHERE memory_id=? AND status='published'", (knowledge_id,))
    conn.execute("UPDATE skill_versions SET status='revoked' WHERE skill_id=? AND status='published'", (knowledge_id,))
    conn.execute("INSERT INTO approvals(action,knowledge_id,from_version,to_version,actor,note,decided_at) VALUES(?,?,?,?,?,?,?)", ("revoke" if action == "delete" else action,knowledge_id,v,None,actor,note,at))
    if action == "delete": conn.execute("INSERT OR IGNORE INTO knowledge_tombstones(knowledge_id,deleted_at,reason) VALUES(?,?,?)", (knowledge_id,at,note))


def revoke(conn, knowledge_id: str, *, actor: str, reason: str, at: str | None = None):
    with write_transaction(conn): _operate(conn, knowledge_id, "revoke", actor=actor, note=reason, at=at or now_iso())


def delete(conn, knowledge_id: str, *, actor: str, reason: str, at: str | None = None):
    with write_transaction(conn): _operate(conn, knowledge_id, "delete", actor=actor, note=reason, at=at or now_iso())


def rollback(conn, knowledge_id: str, version: int, *, actor: str, reason: str, at: str | None = None):
    at = at or now_iso()
    with write_transaction(conn):
        mem = conn.execute("SELECT * FROM memory_entries WHERE memory_id=? AND version=?", (knowledge_id, version)).fetchone()
        skill = conn.execute("SELECT * FROM skill_versions WHERE skill_id=? AND version=?", (knowledge_id, version)).fetchone()
        if mem:
            conn.execute("UPDATE memory_entries SET status='superseded' WHERE memory_id=? AND status='published'", (knowledge_id,))
            conn.execute("INSERT INTO memory_entries VALUES(?,?,?,?,?,?)", (knowledge_id, int(conn.execute("SELECT MAX(version) FROM memory_entries WHERE memory_id=?",(knowledge_id,)).fetchone()[0])+1, mem['scope'], mem['statement'], 'published', at))
        elif skill:
            conn.execute("UPDATE skill_versions SET status='superseded' WHERE skill_id=? AND status='published'", (knowledge_id,))
            v=int(conn.execute("SELECT MAX(version) FROM skill_versions WHERE skill_id=?",(knowledge_id,)).fetchone()[0])+1
            conn.execute("INSERT INTO skill_versions VALUES(?,?,?,?,?,?)", (knowledge_id,v,skill['content'],skill['content_hash'],'published',at))
        else: raise KeyError((knowledge_id,version))
        conn.execute("INSERT INTO approvals(action,knowledge_id,from_version,to_version,actor,note,decided_at) VALUES('rollback',?,?,?,?,?,?)", (knowledge_id,version,v,actor,reason,at))
