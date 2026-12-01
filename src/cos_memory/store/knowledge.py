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


def _quarantine_proposal(conn: sqlite3.Connection, proposal_id: str, reason: str, at: str) -> None:
    conn.execute("INSERT OR IGNORE INTO knowledge_quarantine(proposal_id, reason, quarantined_at) VALUES(?,?,?)",
                 (proposal_id, reason, at))


def _current(conn: sqlite3.Connection, kind: str, target: str):
    table = "memory_entries" if kind == "memory" else "skill_versions"
    col = "memory_id" if kind == "memory" else "skill_id"
    return conn.execute(f"SELECT version FROM {table} WHERE {col}=? AND status='published' ORDER BY version DESC LIMIT 1", (target,)).fetchone()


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
    audit = conn.execute("INSERT INTO approvals(proposal_id,action,knowledge_id,from_version,to_version,actor,note,decided_at) VALUES(?,'approve',?,?,?,?,?,?)",
                         (proposal_id, target, int(current["version"]) if current else None, version, actor,
                          "auto publish", at))
    if digest_id is not None:
        conn.execute("INSERT OR IGNORE INTO provenance(knowledge_id,version,digest_id,evidence_kind) VALUES(?,?,?,'candidate')",
                     (target, version, digest_id))
    conn.execute("INSERT OR REPLACE INTO knowledge_origins(knowledge_id,version,origin,author,note,created_at,provider,model,effort) VALUES(?,?,'auto',?,NULL,?,?,?,?)",
                 (target, version, actor, at, provider, model, effort))
    revision = conn.execute("SELECT COALESCE(MAX(approval_id),0) FROM approvals").fetchone()[0]
    conn.execute("INSERT OR REPLACE INTO projections(target_id,project_id,agent_kind,knowledge_revision,content_hash,state) VALUES(?,?,?,?,?,'planned')",
                 (scope + "|all", scope, "all", revision, hashlib.sha256(text.encode()).hexdigest()))
    return version


def publish_proposal(conn: sqlite3.Connection, proposal_id: str, *, redactor, shared_eligibility=None, actor: str = "auto", at: str | None = None,
                     provider: str | None = None, model: str | None = None, effort: str | None = None) -> str:
    """候補を再秘匿化し、根拠・scope・保護・版を確認して原子的に公開する。"""
    at = at or now_iso()
    with (nullcontext(conn) if conn.in_transaction else write_transaction(conn)):
        p = conn.execute("SELECT * FROM knowledge_proposals WHERE proposal_id=?", (proposal_id,)).fetchone()
        if p is None:
            raise KeyError(proposal_id)
        if conn.execute("SELECT 1 FROM knowledge_quarantine WHERE proposal_id=?", (proposal_id,)).fetchone():
            return "quarantined"
        if p["state"] not in ("draft", "pending_approval"):
            return p["state"]
        text, kind, scope = p["candidate_text"], p["type"], p["scope"]
        try:
            if not text or not isinstance(text, str) or len(text) > (300 if kind == "memory" else 8000):
                raise InvalidProposal("candidate length")
            safe_text, hits = redactor.redact_text(text)
            if hits or safe_text != text:
                conn.execute("UPDATE knowledge_proposals SET candidate_text=?,state='rejected' WHERE proposal_id=?", (safe_text, proposal_id))
                return "rejected"
            if kind not in ("memory", "skill_new", "skill_patch") or not scope:
                raise InvalidProposal("candidate metadata")
            evidence = json.loads(p["evidence_json"])
            digest = evidence.get("digest_id")
            refs = evidence.get("evidence_refs")
            if not isinstance(digest, str) or refs != [digest]:
                raise InvalidProposal("evidence refs must name only the input digest")
            digest_row = conn.execute("SELECT project_id FROM digests WHERE digest_id=?", (digest,)).fetchone()
            if not digest_row:
                raise InvalidProposal("missing evidence")
            if not digest_row["project_id"] or scope not in (digest_row["project_id"], "global"):
                raise InvalidProposal("scope does not match evidence project")
        except (ValueError, TypeError, json.JSONDecodeError, AttributeError, InvalidProposal):
            conn.execute("UPDATE knowledge_proposals SET state='rejected' WHERE proposal_id=?", (proposal_id,))
            return "rejected"
        # Protected skills are not auto-updated even when a global checker passes.
        if kind == "skill_patch":
            row = conn.execute("SELECT protected, scope FROM skills WHERE skill_id=?", (p["target_id"],)).fetchone()
            if row is None:
                conn.execute("UPDATE knowledge_proposals SET state='rejected' WHERE proposal_id=?", (proposal_id,))
                return "rejected"
            if row["scope"] != scope:
                conn.execute("UPDATE knowledge_proposals SET state='rejected' WHERE proposal_id=?", (proposal_id,))
                return "rejected"
            if row["protected"]:
                _quarantine_proposal(conn, proposal_id, "protected_skill_patch", at)
                return "quarantined"
        # Missing, uncertain, or failing checks are quarantined, never routed to
        # human pre-approval.
        if scope == "global":
            try:
                eligible = shared_eligibility is not None and shared_eligibility(
                    text=text, evidence=evidence, project_id=digest_row["project_id"]
                ) is True
            except Exception:
                eligible = False
            if not eligible:
                _quarantine_proposal(conn, proposal_id, "global_eligibility_unverified", at)
                return "quarantined"
        target = p["target_id"] or p["proposal_id"]
        if conn.execute("SELECT 1 FROM knowledge_tombstones WHERE knowledge_id=?", (target,)).fetchone() or conn.execute("SELECT 1 FROM knowledge_exclusions WHERE knowledge_id=?", (target,)).fetchone():
            conn.execute("UPDATE knowledge_proposals SET state='rejected' WHERE proposal_id=?", (proposal_id,))
            return "rejected"
        current = _current(conn, "memory" if kind == "memory" else "skill", target) if kind != "skill_new" else None
        version = (int(current["version"]) if current else 0) + 1
        if (current is not None and p["base_version"] is not None and int(p["base_version"]) != int(current["version"])) or (current is None and p["base_version"] not in (None, 0)):
            conn.execute("UPDATE knowledge_proposals SET state='conflict' WHERE proposal_id=?", (proposal_id,))
            return "conflict"
        _publish_version(conn, kind=kind, target=target, scope=scope, text=text, summary=p["summary"],
                         current=current, actor=actor, at=at, provider=provider, model=model,
                         effort=effort, proposal_id=proposal_id, digest_id=digest)
        return "approved"


def _plan_projection(conn, knowledge_id: str, knowledge_version: int, content: str = "") -> None:
    row = conn.execute("SELECT scope FROM memory_entries WHERE memory_id=? UNION SELECT scope FROM skills WHERE skill_id=? LIMIT 1", (knowledge_id, knowledge_id)).fetchone()
    if row is None:
        return
    scope = row["scope"]
    revision = conn.execute("SELECT COALESCE(MAX(approval_id),0) FROM approvals").fetchone()[0]
    conn.execute("INSERT OR REPLACE INTO projections(target_id,project_id,agent_kind,knowledge_revision,content_hash,state,applied_at) VALUES(?,?,?,?,?,'planned',NULL)", (scope+"|all",scope,"all",revision,hashlib.sha256(content.encode()).hexdigest()))


def _operate(conn, knowledge_id, action, *, actor, note, at):
    rows = conn.execute("SELECT version FROM memory_entries WHERE memory_id=? UNION ALL SELECT version FROM skill_versions WHERE skill_id=? ORDER BY version", (knowledge_id, knowledge_id)).fetchall()
    if not rows: raise KeyError(knowledge_id)
    v = int(rows[-1]["version"])
    conn.execute("UPDATE memory_entries SET status='revoked' WHERE memory_id=? AND status='published'", (knowledge_id,))
    conn.execute("UPDATE skill_versions SET status='revoked' WHERE skill_id=? AND status='published'", (knowledge_id,))
    conn.execute("INSERT INTO approvals(action,knowledge_id,from_version,to_version,actor,note,decided_at) VALUES(?,?,?,?,?,?,?)", ("revoke" if action == "delete" else action,knowledge_id,v,None,actor,note,at))
    _plan_projection(conn, knowledge_id, v)
    if action == "delete": conn.execute("INSERT OR IGNORE INTO knowledge_tombstones(knowledge_id,deleted_at,reason) VALUES(?,?,?)", (knowledge_id,at,note))


def revoke(conn, knowledge_id: str, *, actor: str, reason: str, at: str | None = None):
    with write_transaction(conn): _operate(conn, knowledge_id, "revoke", actor=actor, note=reason, at=at or now_iso())


def delete(conn, knowledge_id: str, *, actor: str, reason: str, at: str | None = None):
    with write_transaction(conn): _operate(conn, knowledge_id, "delete", actor=actor, note=reason, at=at or now_iso())


def exclude(conn, knowledge_id: str, *, actor: str, reason: str, at: str | None = None):
    """Retain knowledge and history while permanently excluding it from future use/publication."""
    at = at or now_iso()
    with (nullcontext(conn) if conn.in_transaction else write_transaction(conn)):
        if conn.execute("SELECT 1 FROM knowledge_exclusions WHERE knowledge_id=?", (knowledge_id,)).fetchone():
            return
        rows = conn.execute("SELECT version FROM memory_entries WHERE memory_id=? UNION ALL SELECT version FROM skill_versions WHERE skill_id=? ORDER BY version", (knowledge_id, knowledge_id)).fetchall()
        if not rows:
            raise KeyError(knowledge_id)
        version = int(rows[-1]["version"])
        conn.execute("UPDATE memory_entries SET status='revoked' WHERE memory_id=? AND status='published'", (knowledge_id,))
        conn.execute("UPDATE skill_versions SET status='revoked' WHERE skill_id=? AND status='published'", (knowledge_id,))
        conn.execute("INSERT INTO knowledge_exclusions VALUES(?,?,?,?)", (knowledge_id, actor, reason, at))
        audit = conn.execute("INSERT INTO approvals(action,knowledge_id,from_version,to_version,actor,note,decided_at) VALUES('reject',?,?,NULL,?,?,?)", (knowledge_id, version, actor, reason, at))
        _plan_projection(conn, knowledge_id, audit.lastrowid)


def rollback(conn, knowledge_id: str, version: int, *, actor: str, reason: str, at: str | None = None):
    at = at or now_iso()
    with write_transaction(conn):
        if conn.execute("SELECT 1 FROM knowledge_exclusions WHERE knowledge_id=?", (knowledge_id,)).fetchone() or conn.execute("SELECT 1 FROM knowledge_tombstones WHERE knowledge_id=?", (knowledge_id,)).fetchone():
            raise ValueError(f"knowledge is excluded from republishing: {knowledge_id}")
        mem = conn.execute("SELECT * FROM memory_entries WHERE memory_id=? AND version=?", (knowledge_id, version)).fetchone()
        skill = conn.execute("SELECT * FROM skill_versions WHERE skill_id=? AND version=?", (knowledge_id, version)).fetchone()
        if mem:
            conn.execute("UPDATE memory_entries SET status='superseded' WHERE memory_id=? AND status='published'", (knowledge_id,))
            v = int(conn.execute("SELECT MAX(version) FROM memory_entries WHERE memory_id=?", (knowledge_id,)).fetchone()[0]) + 1
            conn.execute("INSERT INTO memory_entries VALUES(?,?,?,?,?,?)", (knowledge_id, v, mem['scope'], mem['statement'], 'published', at))
        elif skill:
            conn.execute("UPDATE skill_versions SET status='superseded' WHERE skill_id=? AND status='published'", (knowledge_id,))
            v=int(conn.execute("SELECT MAX(version) FROM skill_versions WHERE skill_id=?",(knowledge_id,)).fetchone()[0])+1
            conn.execute("INSERT INTO skill_versions VALUES(?,?,?,?,?,?)", (knowledge_id,v,skill['content'],skill['content_hash'],'published',at))
        else: raise KeyError((knowledge_id,version))
        conn.execute("INSERT INTO approvals(action,knowledge_id,from_version,to_version,actor,note,decided_at) VALUES('rollback',?,?,?,?,?,?)", (knowledge_id,version,v,actor,reason,at))
        src_origin = conn.execute("SELECT origin,author,note,provider,model,effort FROM knowledge_origins WHERE knowledge_id=? AND version=?", (knowledge_id,version)).fetchone()
        conn.execute("INSERT OR REPLACE INTO knowledge_origins(knowledge_id,version,origin,author,note,created_at,provider,model,effort) VALUES(?,?,?,?,?,?,?,?,?)",
                     (knowledge_id, v, src_origin["origin"] if src_origin else "auto", src_origin["author"] if src_origin else actor, src_origin["note"] if src_origin else None, at,
                      src_origin["provider"] if src_origin else None, src_origin["model"] if src_origin else None, src_origin["effort"] if src_origin else None))
        source_rows = conn.execute("SELECT digest_id,evidence_kind FROM provenance WHERE knowledge_id=? AND version=?", (knowledge_id,version)).fetchall()
        for source in source_rows:
            conn.execute("INSERT OR IGNORE INTO provenance(knowledge_id,version,digest_id,evidence_kind) VALUES(?,?,?,?)", (knowledge_id,v,source["digest_id"],"rollback:"+source["evidence_kind"]))
        restored = mem["statement"] if mem else skill["content"]
        _plan_projection(conn, knowledge_id, v, restored)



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
        revision = conn.execute("SELECT COALESCE(MAX(approval_id),0) FROM approvals").fetchone()[0]
        conn.execute("INSERT OR REPLACE INTO projections(target_id,project_id,agent_kind,knowledge_revision,content_hash,state) VALUES(?,?,?,?,?,'planned')",
                     (project_id + "|all", project_id, "all", revision, hashlib.sha256(text.encode()).hexdigest()))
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
