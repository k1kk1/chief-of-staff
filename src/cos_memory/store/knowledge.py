"""知識候補の検証・版公開と事後ライフサイクル（詳細設計 §10.5）。"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import nullcontext
from .db import write_transaction
from ..util import now_iso


class InvalidProposal(ValueError):
    """候補検証に失敗。"""


def _publish_version(conn, *, kind: str, target: str, scope: str, text: str, summary: str,
                     current, actor: str, at: str, provider: str | None, model: str | None,
                     effort: str | None, proposal_id: str | None = None, digest_id: str | None = None):
    version = int(current["version"] if current else 0) + 1
    if kind == "memory":
        if current:
            conn.execute("UPDATE memory_entries SET status='superseded' WHERE memory_id=? AND status='published'", (target,))
        conn.execute("INSERT INTO memory_entries VALUES (?,?,?,?,?,?)", (target, version, scope, text, "published", at))
    else:
        if kind == "skill_new":
            conn.execute("INSERT INTO skills(skill_id,name,scope) VALUES(?,?,?)", (target, summary, scope))
        if current:
            conn.execute("UPDATE skill_versions SET status='superseded' WHERE skill_id=? AND status='published'", (target,))
        conn.execute("INSERT INTO skill_versions VALUES (?,?,?,?,?,?)",
                     (target, version, text, hashlib.sha256(text.encode()).hexdigest(), "published", at))
    if proposal_id is not None:
        conn.execute("UPDATE knowledge_proposals SET state='approved' WHERE proposal_id=?", (proposal_id,))
    conn.execute("INSERT INTO approvals(proposal_id,action,knowledge_id,from_version,to_version,actor,note,decided_at) VALUES(?,'approve',?,?,?,?,?,?)",
                 (proposal_id, target, int(current["version"]) if current else None, version, actor,
                  "auto publish", at))
    if digest_id is not None:
        conn.execute("INSERT OR IGNORE INTO provenance(knowledge_id,version,digest_id,evidence_kind) VALUES(?,?,?,'candidate')",
                     (target, version, digest_id))
    conn.execute("INSERT OR REPLACE INTO knowledge_origins(knowledge_id,version,origin,author,note,created_at,provider,model,effort) VALUES(?,?,'auto',?,NULL,?,?,?,?)",
                 (target, version, actor, at, provider, model, effort))
    return version


def revoke(conn, knowledge_id: str, *, actor: str, reason: str, at: str | None = None):
    """公開中の記憶・skill を取り消す。"""
    at = at or now_iso()
    with (nullcontext(conn) if conn.in_transaction else write_transaction(conn)):
        rows = conn.execute("SELECT version FROM memory_entries WHERE memory_id=? UNION ALL SELECT version FROM skill_versions WHERE skill_id=? ORDER BY version", (knowledge_id, knowledge_id)).fetchall()
        if not rows:
            raise KeyError(knowledge_id)
        v = int(rows[-1]["version"])
        conn.execute("UPDATE memory_entries SET status='revoked' WHERE memory_id=? AND status='published'", (knowledge_id,))
        conn.execute("UPDATE skill_versions SET status='revoked' WHERE skill_id=? AND status='published'", (knowledge_id,))
        conn.execute("INSERT INTO approvals(action,knowledge_id,from_version,to_version,actor,note,decided_at) VALUES('revoke',?,?,NULL,?,?,?)", (knowledge_id, v, actor, reason, at))



MANUAL_MAX_CHARS = 300


def add_manual(conn, project_id: str, text: str, *, redactor, author: str, note: str | None = None, at: str | None = None,
               provider: str | None = None, model: str | None = None, effort: str | None = None) -> tuple[str, int]:
    """手動の知識を提案・job なしで公開する。戻り値は (knowledge_id, version)。拒否は ValueError。"""
    at = at or now_iso()
    text = " ".join(str(text or "").split())
    if not text:
        raise ValueError("文が空")
    if len(text) > MANUAL_MAX_CHARS:
        raise ValueError(f"文は{MANUAL_MAX_CHARS}文字まで（{len(text)}文字）")
    safe, hits = redactor.redact_text(text)
    if hits or safe != text:
        raise ValueError("秘匿化の対象を含む文は登録できない")
    note_safe = " ".join(str(note).split()) if note else ""
    note_safe = redactor.redact_text(note_safe)[0] if note_safe else None
    if not project_id or project_id == "global":
        raise ValueError("project を指定する")
    kid = "manual:" + hashlib.sha256(f"{project_id}|{text}".encode()).hexdigest()[:16]
    with (nullcontext(conn) if conn.in_transaction else write_transaction(conn)):
        if conn.execute("SELECT 1 FROM knowledge_tombstones WHERE knowledge_id=?", (kid,)).fetchone() or conn.execute("SELECT 1 FROM knowledge_exclusions WHERE knowledge_id=?", (kid,)).fetchone():
            raise ValueError("この文は削除または除外済みのため再登録できない")
        if conn.execute("SELECT 1 FROM memory_entries WHERE memory_id=? AND status='published'", (kid,)).fetchone():
            raise ValueError(f"同じ文が公開中: {kid}")
        last = conn.execute("SELECT MAX(version) FROM memory_entries WHERE memory_id=?", (kid,)).fetchone()[0]
        version = int(last or 0) + 1
        conn.execute("INSERT INTO memory_entries VALUES (?,?,?,?,?,?)", (kid, version, project_id, text, "published", at))
        conn.execute("INSERT INTO approvals(proposal_id,action,knowledge_id,from_version,to_version,actor,note,decided_at) VALUES(NULL,'approve',?,?,?,?,?,?)",
                     (kid, int(last) if last else None, version, author, note_safe, at))
        conn.execute("INSERT INTO knowledge_origins(knowledge_id,version,origin,author,note,created_at,provider,model,effort) VALUES(?,?,'manual',?,?,?,?,?,?)", (kid, version, author, note_safe, at, provider, model, effort))
    return kid, version


def validate_skill(content: str) -> None:
    """Validate the portable SKILL.md subset before it can be published or projected."""
    if not isinstance(content, str) or not content.strip() or len(content) > 8000:
        raise ValueError("invalid SKILL.md length")
    if not content.startswith("---\n") or "\n---\n" not in content[4:]:
        raise ValueError("SKILL.md must have frontmatter")
    frontmatter = content[4:content.index("\n---\n", 4)]
    fields = {}
    for line in frontmatter.splitlines():
        key, separator, value = line.partition(":")
        if not separator or key not in {"name", "description"} or key in fields:
            raise ValueError("invalid SKILL.md frontmatter")
        fields[key] = value.strip()
    if not fields.get("name") or not fields.get("description"):
        raise ValueError("SKILL.md requires name and description")
    body = content[content.index("\n---\n", 4) + 5:]
    if not body.strip():
        raise ValueError("SKILL.md body is required")


def publish_chat_candidate(conn: sqlite3.Connection, *, proposal, project_id: str, log_id: str,
                           start_seq: int, end_seq: int, redactor, provider=None, model=None,
                           effort=None, expected_base_version: int | None = None,
                           at: str | None = None, candidate_id: str | None = None,
                           message_ids: tuple[str, ...] | list[str] | None = None) -> tuple[str, str | None, int | None]:
    """Publish any validated chat proposal inside the caller's transaction, without a digest FK."""
    if not conn.in_transaction:
        raise RuntimeError("chat candidate publication requires the enclosing learn transaction")
    from ..chat.segment import record_origin
    at = at or now_iso()
    kind, text, scope = proposal.type, proposal.candidate_text, proposal.scope
    if scope != project_id:
        return "quarantined", None, None
    max_chars = 300 if kind == "memory" else 8000
    if kind not in ("memory", "skill_new", "skill_patch") or not isinstance(text, str) or not text or len(text) > max_chars:
        return "rejected", None, None
    safe_text, hits = redactor.redact_text(text)
    if hits or safe_text != text:
        return "rejected", None, None
    if kind == "memory":
        try:
            kid, version = add_manual(conn, project_id, text, redactor=redactor, author="auto",
                                       note=proposal.summary, at=at, provider=provider, model=model, effort=effort)
        except ValueError:
            # Repeated exact candidate is idempotent and does not create a second knowledge item.
            row = conn.execute("SELECT memory_id,version FROM memory_entries WHERE scope=? AND statement=? AND status='published' ORDER BY version DESC LIMIT 1",
                               (project_id, text)).fetchone()
            if row:
                return "duplicate", row[0], int(row[1])
            raise
        conn.execute("UPDATE knowledge_origins SET origin='auto' WHERE knowledge_id=? AND version=?", (kid, version))
    else:
        try:
            validate_skill(text)
        except ValueError:
            return "rejected", None, None
        if kind == "skill_new":
            row = conn.execute("""SELECT s.skill_id,v.version FROM skills s JOIN skill_versions v USING(skill_id)
                WHERE s.scope=? AND v.status='published' AND v.content_hash=? LIMIT 1""",
                               (project_id, hashlib.sha256(text.encode()).hexdigest())).fetchone()
            if row:
                return "duplicate", row[0], int(row[1])
            identity = candidate_id if candidate_id is not None else f"{log_id}|{start_seq}|{end_seq}"
            kid = "skill-chat:" + hashlib.sha256(f"{identity}|{text}".encode()).hexdigest()[:16]
            if conn.execute("SELECT 1 FROM knowledge_tombstones WHERE knowledge_id=? UNION SELECT 1 FROM knowledge_exclusions WHERE knowledge_id=?", (kid,kid)).fetchone():
                raise InvalidProposal("skill is deleted or excluded")
            current = None
        else:
            kid = proposal.target_id
            row = conn.execute("SELECT scope,protected FROM skills WHERE skill_id=?", (kid,)).fetchone()
            if row is None or row["scope"] != project_id:
                return "rejected", None, None
            if row["protected"]:
                return "quarantined", None, None
            if conn.execute("SELECT 1 FROM knowledge_tombstones WHERE knowledge_id=? UNION SELECT 1 FROM knowledge_exclusions WHERE knowledge_id=?", (kid,kid)).fetchone():
                return "rejected", None, None
            current = conn.execute("SELECT version,content FROM skill_versions WHERE skill_id=? AND status='published' ORDER BY version DESC LIMIT 1", (kid,)).fetchone()
            if current is None:
                return "rejected", None, None
            if expected_base_version is not None and int(current["version"]) != expected_base_version:
                return "conflict", None, None
            if current["content"] == text:
                return "duplicate", kid, int(current["version"])
        version = _publish_version(conn, kind=kind, target=kid, scope=project_id, text=text,
                                   summary=proposal.summary, current=current, actor="auto", at=at,
                                   provider=provider, model=model, effort=effort)
    if candidate_id is None:
        record_origin(conn, kid, version, log_id, start_seq, end_seq)
    else:
        # Candidate sources can be non-contiguous; preserve exact identities, never
        # manufacture a covering interval in the legacy origin table.
        encoded = json.dumps(list(message_ids or ()), ensure_ascii=False, separators=(",", ":"))
        digest = hashlib.sha256(encoded.encode()).hexdigest()
        conn.execute("""INSERT OR IGNORE INTO chat_origin_history
            (knowledge_id,version,log_id,start_seq,end_seq,reason,message_ids_json,message_ids_hash,recorded_at)
            VALUES (?,?,?,?,?,'candidate',?,?,?)""",
            (kid, version, log_id, start_seq, end_seq, encoded, digest, at))
    return "approved", kid, version
