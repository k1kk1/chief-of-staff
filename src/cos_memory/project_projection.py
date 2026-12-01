"""Write project knowledge projections into an explicit, managed directory."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import tempfile
from pathlib import Path

from .store.knowledge import validate_skill as _validate_skill

_COMPONENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")


def _validate_skill_id(skill_id: str) -> None:
    if not isinstance(skill_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", skill_id):
        raise ValueError("invalid skill_id path component")


def _skill_directory(skill_id: str) -> str:
    if isinstance(skill_id, str) and re.fullmatch(r"skill-chat:[0-9a-f]{16}", skill_id):
        return "chat-" + hashlib.sha256(skill_id.encode()).hexdigest()
    _validate_skill_id(skill_id)
    return skill_id


def _verify_candidate_origin(conn, knowledge_id, version, log_id, ids, digest):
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
        if conn.execute("SELECT 1 FROM logs l JOIN chat_sources s ON s.log_id=l.log_id WHERE l.log_id=? AND l.agent IN ('pi','hermes') AND s.source_id=?", (log_id, source)).fetchone():
            generations.add(0)
        generations.update(r[0] for r in conn.execute("SELECT DISTINCT e.generation FROM chat_sources c JOIN log_sources s ON s.path=c.source_path JOIN events e ON e.source_id=s.source_id WHERE c.log_id=? AND c.source_id=?", (log_id, source)))
        for generation in generations:
            candidate = "chat-candidate:" + hashlib.sha256(f"{log_id}|{source}|{generation}|{digest}".encode()).hexdigest()[:24]
            job = "candidate-job:" + hashlib.sha256(candidate.encode()).hexdigest()
            matches += job in jobs
    if matches != 1:
        raise ValueError("chat candidate provenance source or generation missing")


def _chat_evidence(conn: sqlite3.Connection, knowledge_id: str, version: int, project_id: str) -> list[dict]:
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "logs" not in tables:
        return []
    result = []
    if "chat_knowledge_origins" in tables:
        for row in conn.execute(
            "SELECT o.log_id,o.start_seq,o.end_seq,l.project FROM chat_knowledge_origins o "
            "LEFT JOIN logs l ON l.log_id=o.log_id WHERE o.knowledge_id=? AND o.version=? ORDER BY o.log_id,o.start_seq,o.end_seq",
            (knowledge_id, version),
        ):
            if row[3] != project_id:
                raise ValueError("chat provenance project mismatch")
            start, end = row[1], row[2]
            if not isinstance(start, int) or not isinstance(end, int) or start < 0 or end < start:
                raise ValueError("invalid chat interval provenance")
            messages = conn.execute(
                "SELECT seq,source_id,source_uid FROM messages WHERE log_id=? AND seq BETWEEN ? AND ? ORDER BY seq",
                (row[0], start, end),
            ).fetchall()
            if len(messages) != end - start + 1 or any(m[0] != start + i or not m[1] or not m[2] for i, m in enumerate(messages)):
                raise ValueError("chat interval provenance messages missing")
            result.append({"knowledge_version": version, "origin": "chat_interval",
                           "log_hash": hashlib.sha256(row[0].encode()).hexdigest(), "start_seq": start, "end_seq": end})
    if "chat_origin_history" in tables:
        for row in conn.execute(
            "SELECT o.log_id,o.message_ids_json,o.message_ids_hash,l.project,o.reason FROM chat_origin_history o "
            "LEFT JOIN logs l ON l.log_id=o.log_id WHERE o.knowledge_id=? AND o.version=? ORDER BY o.log_id,o.message_ids_hash",
            (knowledge_id, version),
        ):
            if row[3] != project_id:
                raise ValueError("chat provenance project mismatch")
            try:
                ids = json.loads(row[1])
            except (TypeError, ValueError) as exc:
                raise ValueError("invalid chat provenance") from exc
            if not isinstance(ids, list) or not ids or hashlib.sha256(row[1].encode()).hexdigest() != row[2]:
                raise ValueError("invalid chat provenance")
            if row[4] == "candidate":
                if any(not isinstance(x, str) or not x for x in ids) or len(set(ids)) != len(ids):
                    raise ValueError("invalid chat candidate identities")
                _verify_candidate_origin(conn, knowledge_id, version, row[0], ids, row[2])
                origin_kind = "chat_candidate"
            elif row[4] in ("resequence_noncontiguous", "resequence_target_collision", "source_content_changed"):
                if any(not isinstance(x, list) or len(x) != 2 or any(not isinstance(v, str) or not v for v in x) for x in ids) or len({tuple(x) for x in ids}) != len(ids):
                    raise ValueError("invalid historic chat identities")
                for source, uid in ids:
                    if not conn.execute("SELECT 1 FROM messages WHERE log_id=? AND source_id=? AND source_uid=?", (row[0], source, uid)).fetchone():
                        raise ValueError("historic chat provenance messages missing")
                origin_kind = "chat_history"
            else:
                continue
            result.append({"knowledge_version": version, "origin": origin_kind,
                           "log_hash": hashlib.sha256(row[0].encode()).hexdigest(), "message_ids_hash": row[2]})
    return result


def generate(
    conn: sqlite3.Connection,
    project_id: str,
    *,
    include_evidence: bool = False,
    max_context_chars: int | None = 16000,
) -> dict[str, bytes]:
    """Return projection files without writing anywhere; only project-scoped knowledge is eligible."""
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
            version = row["version"]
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


def _reject_path_symlink_components(path: Path) -> None:
    absolute = Path(os.path.abspath(path))
    current = Path(absolute.anchor)
    for part in absolute.parts[1:]:
        current /= part
        if current.is_symlink():
            raise ValueError("management_root path contains a symlink component")


def _reject_symlinks(directory: Path) -> None:
    for entry in directory.iterdir():
        if entry.is_symlink():
            raise ValueError("symlinks are not allowed in releases")
        if entry.is_dir():
            _reject_symlinks(entry)


def publish(conn: sqlite3.Connection, project_id: str, management_root: str | Path) -> Path:
    """Build a versioned projection and atomically switch <project>/current to it."""
    if not isinstance(project_id, str) or not _COMPONENT.fullmatch(project_id) or project_id in {".", "..", "global"}:
        raise ValueError("invalid project_id")
    root = Path(management_root)
    _reject_path_symlink_components(root)
    if not root.is_dir():
        raise ValueError("management_root must be an existing non-symlink directory")
    base = root / project_id
    if base.is_symlink():
        raise ValueError("project directory must not be a symlink")
    if not base.exists():
        base.mkdir(mode=0o700)
    releases = base / "releases"
    if releases.is_symlink():
        raise ValueError("releases must not be a symlink")
    if not releases.exists():
        releases.mkdir(mode=0o700)
    if not releases.is_dir():
        raise ValueError("releases must be a directory")
    _reject_symlinks(releases)

    files = generate(conn, project_id, include_evidence=True)
    manifest = json.loads(files["manifest.json"])
    revision = manifest["knowledge_revision"]
    version = f"r{revision}-{manifest['content_hash'][:16]}"
    target = releases / version
    current = base / "current"
    if current.exists() and not current.is_symlink():
        raise FileExistsError("current is an unmanaged path")
    if current.is_symlink():
        old = os.readlink(current)
        if Path(old).is_absolute() or len(Path(old).parts) != 2 or Path(old).parts[0] != "releases" or ".." in Path(old).parts:
            raise ValueError("current symlink is outside managed releases")
        current_target = base / old
        if current_target.is_symlink() or not current_target.is_dir():
            raise ValueError("current symlink target is invalid")
        if old == f"releases/{version}":
            return current
    if target.exists() or target.is_symlink():
        raise FileExistsError("projection release already exists")

    stage = Path(tempfile.mkdtemp(prefix=".stage-", dir=releases))
    installed = False
    try:
        for relative, data in files.items():
            parts = Path(relative).parts
            if not parts or any(part in {".", ".."} for part in parts):
                raise ValueError("invalid generated path")
            destination = stage.joinpath(*parts)
            destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with destination.open("xb") as stream:
                stream.write(data)
        target.mkdir(mode=0o700)
        installed = True
        try:
            for child in stage.iterdir():
                os.rename(child, target / child.name)
        finally:
            if stage.exists():
                shutil.rmtree(stage)
        temporary_link = base / f".current-{os.getpid()}-{next(tempfile._get_candidate_names())}"
        os.symlink(f"releases/{version}", temporary_link)
        try:
            os.replace(temporary_link, current)
        except BaseException:
            temporary_link.unlink(missing_ok=True)
            raise
    except BaseException:
        if stage.exists():
            shutil.rmtree(stage)
        if installed and target.exists() and (not current.is_symlink() or os.readlink(current) != f"releases/{version}"):
            shutil.rmtree(target)
        raise
    return current
