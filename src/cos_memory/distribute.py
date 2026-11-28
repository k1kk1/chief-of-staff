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

    lines = ["# Project context", "", "## Memories"]
    lines.extend(f"- {row['statement']}" for row in memories)
    lines.extend(["", "## Skills"])
    lines.extend(f"- {row['name']} (see `skills/{row['skill_id']}/SKILL.md`)" for row in skills)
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
                evidence[knowledge_id] = [{"knowledge_version": version, "origin": "manual", "author": origin["author"], "note": origin["note"]}]
                continue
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
            if not refs:
                raise ValueError("published knowledge has no verified provenance")
            evidence[knowledge_id] = refs
    if include_evidence:
        files["evidence.json"] = (json.dumps(evidence, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()
    for row in skills:
        skill_id = row["skill_id"]
        _validate_skill_id(skill_id)
        content = row["content"]
        _validate_skill(content)
        files[f"skills/{skill_id}/SKILL.md"] = content.encode("utf-8")
    revision = conn.execute("SELECT COALESCE(MAX(approval_id),0) FROM approvals").fetchone()[0]
    manifest = {
        "knowledge_revision": revision,
        "content_hash": hashlib.sha256(b"".join(k.encode() + b"\0" + files[k] for k in sorted(files))).hexdigest(),
        "files": sorted(files),
    }
    files["manifest.json"] = (json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()
    return files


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
