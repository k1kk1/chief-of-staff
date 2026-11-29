"""Deterministic, read-only rendering of published knowledge for a project."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3


def generate(
    conn: sqlite3.Connection,
    project_id: str,
    *,
    include_evidence: bool = False,
    max_context_chars: int | None = 16000,
) -> dict[str, bytes]:
    """Return projection files without writing anywhere; only project-scoped knowledge is eligible.

    Global knowledge is deliberately excluded until the global eligibility checker is
    implemented (AIDD-030); this conservative policy prevents cross-project leakage.
    """
    if not project_id or project_id == "global":
        raise ValueError("project_id must identify a project")

    memories = conn.execute(
        """SELECT m.memory_id, m.version, m.statement FROM memory_entries m
           WHERE m.scope=? AND m.status='published'
             AND NOT EXISTS (SELECT 1 FROM knowledge_tombstones t WHERE t.knowledge_id=m.memory_id)
             AND NOT EXISTS (SELECT 1 FROM knowledge_exclusions e WHERE e.knowledge_id=m.memory_id)
           ORDER BY m.memory_id""", (project_id,)
    ).fetchall()
    skills = conn.execute(
        """SELECT s.skill_id, v.version, s.name, v.content FROM skills s
           JOIN skill_versions v ON v.skill_id=s.skill_id AND v.status='published'
           WHERE s.scope=?
             AND NOT EXISTS (SELECT 1 FROM knowledge_tombstones t WHERE t.knowledge_id=s.skill_id)
             AND NOT EXISTS (SELECT 1 FROM knowledge_exclusions e WHERE e.knowledge_id=s.skill_id)
           ORDER BY s.skill_id""", (project_id,)
    ).fetchall()

    skill_directories = [_skill_directory(row["skill_id"]) for row in skills]
    if len(set(skill_directories)) != len(skill_directories):
        raise ValueError("skill directory collision")
    lines = ["# Project context", "", "## Memories"]
    lines.extend(f"- {row['statement']}" for row in memories)
    lines.extend(["", "## Skills"])
    lines.extend(f"- {row['name']} (see `skills/{_skill_directory(row['skill_id'])}/SKILL.md`)" for row in skills)
    context = "\n".join(lines) + "\n"
    if max_context_chars is not None and len(context) > max_context_chars:
        raise ValueError(f"CONTEXT.md exceeds {max_context_chars:,} characters")
    files = {"CONTEXT.md": context.encode("utf-8")}
    evidence = {}
    if include_evidence:
        memory_ids = {row["memory_id"] for row in memories}
        skill_ids = {row["skill_id"] for row in skills}
        if memory_ids & skill_ids:
            raise ValueError("knowledge_id collision across memory and skill")
    for kind, rows in (("memory", memories), ("skill", skills)) if include_evidence else ():
        for row in rows:
            knowledge_id = row["memory_id"] if kind == "memory" else row["skill_id"]
            version = row["version"] if kind == "memory" else row["version"]
            provenance = conn.execute(
                """SELECT p.digest_id,d.project_id,d.safe_digest FROM provenance p
                   JOIN digests d ON d.digest_id=p.digest_id
                   WHERE p.knowledge_id=? AND p.version=? ORDER BY p.digest_id""",
                (knowledge_id, version),
            ).fetchall()
            refs = []
            origin = conn.execute("SELECT origin,author,note FROM knowledge_origins WHERE knowledge_id=? AND version=?", (knowledge_id, version)).fetchone()
            if origin is not None and origin["origin"] == "manual":
                refs.append({"knowledge_version": version, "origin": "manual", "author": origin["author"], "note": origin["note"]})
            for source in provenance:
                if source["project_id"] != project_id:
                    raise ValueError("provenance project mismatch")
                try:
                    safe = json.loads(source["safe_digest"])
                except (TypeError, json.JSONDecodeError) as exc:
                    raise ValueError("invalid safe_digest JSON") from exc
                safe_refs = safe.get("evidence_refs") if isinstance(safe, dict) else None
                if (not isinstance(safe_refs, list) or not safe_refs
                        or any(not isinstance(ref, str) or not ref for ref in safe_refs)):
                    raise ValueError("invalid safe_digest evidence_refs")
                # A digest can reference the same event more than once. Evidence
                # references are set-like in projections, so preserve first-seen order
                # while removing duplicates rather than blocking all distribution.
                safe_refs = list(dict.fromkeys(safe_refs))
                refs.append({"knowledge_version": version, "digest_id": source["digest_id"], "evidence_refs": safe_refs})
            refs.extend(_chat_evidence(conn, knowledge_id, version, project_id))
            if not refs:
                raise ValueError("published knowledge has no verified provenance")
            evidence[knowledge_id] = refs
    if include_evidence:
        files["evidence.json"] = (json.dumps(evidence, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()
    for row in skills:
        directory = _skill_directory(row["skill_id"])
        content = row["content"]
        _validate_skill(content)
        files[f"skills/{directory}/SKILL.md"] = content.encode("utf-8")
    revision = conn.execute("SELECT COALESCE(MAX(approval_id),0) FROM approvals").fetchone()[0]
    manifest = {
        "knowledge_revision": revision,
        "content_hash": hashlib.sha256(b"".join(k.encode() + b"\0" + files[k] for k in sorted(files))).hexdigest(),
        "files": sorted(files),
    }
    files["manifest.json"] = (json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()
    return files


def _chat_evidence(conn: sqlite3.Connection, knowledge_id: str, version: int, project_id: str) -> list[dict]:
    """Render only stable, opaque chat references, never source text or paths."""
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if 'logs' not in tables:
        return []
    source_version = version
    seen = set()
    # Rollback retains an explicit audit edge but does not duplicate chat origins.
    while source_version not in seen:
        seen.add(source_version)
        edge = conn.execute("SELECT from_version FROM approvals WHERE knowledge_id=? AND to_version=? AND action='rollback' ORDER BY approval_id DESC LIMIT 1", (knowledge_id, source_version)).fetchone()
        if edge is None or not isinstance(edge[0], int) or edge[0] >= source_version:
            break
        source_version = edge[0]
    result = []
    if 'chat_knowledge_origins' in tables:
        for row in conn.execute("SELECT o.log_id,o.start_seq,o.end_seq,l.project FROM chat_knowledge_origins o LEFT JOIN logs l ON l.log_id=o.log_id WHERE o.knowledge_id=? AND o.version=? ORDER BY o.log_id,o.start_seq,o.end_seq", (knowledge_id, source_version)):
            if row[3] != project_id:
                raise ValueError("chat provenance project mismatch")
            start, end = row[1], row[2]
            if not isinstance(start, int) or not isinstance(end, int) or start < 0 or end < start:
                raise ValueError("invalid chat interval provenance")
            messages = conn.execute("SELECT seq,source_id,source_uid FROM messages WHERE log_id=? AND seq BETWEEN ? AND ? ORDER BY seq", (row[0], start, end)).fetchall()
            if (len(messages) != end - start + 1 or any(m[0] != start + i or not m[1] or not m[2] for i, m in enumerate(messages))):
                raise ValueError("chat interval provenance messages missing")
            result.append({"knowledge_version": version, "origin": "chat_interval", "log_hash": hashlib.sha256(row[0].encode()).hexdigest(), "start_seq": start, "end_seq": end})
    if 'chat_origin_history' in tables:
        for row in conn.execute("SELECT o.log_id,o.message_ids_json,o.message_ids_hash,l.project,o.reason FROM chat_origin_history o LEFT JOIN logs l ON l.log_id=o.log_id WHERE o.knowledge_id=? AND o.version=? ORDER BY o.log_id,o.message_ids_hash", (knowledge_id, source_version)):
            if row[3] != project_id:
                raise ValueError("chat provenance project mismatch")
            try:
                ids = json.loads(row[1])
            except (TypeError, ValueError) as exc:
                raise ValueError("invalid chat provenance") from exc
            if not isinstance(ids, list) or not ids or hashlib.sha256(row[1].encode()).hexdigest() != row[2]:
                raise ValueError("invalid chat provenance")
            if row[4] == 'candidate':
                if any(not isinstance(x, str) or not x for x in ids) or len(set(ids)) != len(ids):
                    raise ValueError("invalid chat candidate identities")
                _verify_candidate_origin(conn, knowledge_id, source_version, row[0], ids, row[2])
                origin_kind = 'chat_candidate'
            elif row[4] in ('resequence_noncontiguous', 'resequence_target_collision', 'source_content_changed'):
                if any(not isinstance(x, list) or len(x) != 2 or any(not isinstance(v, str) or not v for v in x) for x in ids) or len({tuple(x) for x in ids}) != len(ids):
                    raise ValueError("invalid historic chat identities")
                for source, uid in ids:
                    if not conn.execute("SELECT 1 FROM messages WHERE log_id=? AND source_id=? AND source_uid=?", (row[0], source, uid)).fetchone():
                        raise ValueError("historic chat provenance messages missing")
                origin_kind = 'chat_history'
            else:
                continue
            result.append({"knowledge_version": version, "origin": origin_kind, "log_hash": hashlib.sha256(row[0].encode()).hexdigest(), "message_ids_hash": row[2]})
    return result


def _verify_candidate_origin(conn, knowledge_id, version, log_id, ids, digest):
    # Match exact identities to one source, independently of mutable seq/offsets.
    source_sets = []
    for uid in ids:
        source_sets.append({r[0] for r in conn.execute("SELECT source_id FROM messages WHERE log_id=? AND source_uid=?", (log_id, uid)) if r[0]})
    sources = set.intersection(*source_sets)
    if not sources:
        raise ValueError("chat candidate provenance messages missing")
    jobs = {r[0] for r in conn.execute("SELECT j.log_id FROM chat_learn_jobs j JOIN chat_learn_proposals p ON p.job_id=j.job_id WHERE p.knowledge_id=? AND p.version=? AND p.state='approved'", (knowledge_id, version))}
    matches = 0
    for source in sources:
        generations = {r[0] for r in conn.execute("SELECT generation FROM chat_triage_candidates WHERE log_id=? AND source_id=? AND message_ids_hash=?", (log_id, source, digest))}
        # Chat-only candidates have generation zero by construction.
        # Require the persisted log kind and source registration, not a guess
        # based only on the source ID or on a now-prunable candidate row.
        if conn.execute("SELECT 1 FROM logs l JOIN chat_sources s ON s.log_id=l.log_id WHERE l.log_id=? AND l.agent IN ('pi','hermes') AND s.source_id=?", (log_id, source)).fetchone():
            generations.add(0)
        generations.update(r[0] for r in conn.execute("SELECT DISTINCT e.generation FROM chat_sources c JOIN log_sources s ON s.path=c.source_path JOIN events e ON e.source_id=s.source_id WHERE c.log_id=? AND c.source_id=?", (log_id, source)))
        for generation in generations:
            candidate = 'chat-candidate:' + hashlib.sha256(f'{log_id}|{source}|{generation}|{digest}'.encode()).hexdigest()[:24]
            job = 'candidate-job:' + hashlib.sha256(candidate.encode()).hexdigest()
            matches += job in jobs
    if matches != 1:
        raise ValueError("chat candidate provenance source or generation missing")


def _skill_directory(skill_id: str) -> str:
    # Chat-generated skill IDs contain a colon; encode them without path traversal.
    if isinstance(skill_id, str) and re.fullmatch(r"skill-chat:[0-9a-f]{16}", skill_id):
        return "chat-" + hashlib.sha256(skill_id.encode()).hexdigest()
    _validate_skill_id(skill_id)
    return skill_id


def codex_reference_line() -> str:
    """Return the single AGENTS.md instruction referring to the sibling CONTEXT.md.

    The design specifies a one-line reference, but not a canonical wording; this
    generated instruction is relative so it remains scoped to the project directory.
    """
    return "Read CONTEXT.md for project-specific context."


def _validate_skill_id(skill_id: str) -> None:
    """Restrict IDs to a single portable path component before using them in paths."""
    if not isinstance(skill_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", skill_id):
        raise ValueError("invalid skill_id path component")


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


_validate_skill = validate_skill
