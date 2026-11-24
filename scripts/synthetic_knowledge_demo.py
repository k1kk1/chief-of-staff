"""Fixed synthetic-only digest -> candidate -> validation/persistence experiment."""
from __future__ import annotations
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCENARIO = "違う。架空CLIの設定変更後は再起動の要否を確認する。"


def _synthetic_log(cwd: str) -> bytes:
    """Fixed Claude Code-shaped JSONL; this fixture never reads a real session."""
    record = {
        "type": "user", "sessionId": "synthetic-session", "cwd": cwd,
        "timestamp": "2026-01-01T00:00:00Z", "version": "synthetic-v1",
        "origin": {"kind": "human"}, "message": {"content": SCENARIO},
    }
    return (json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


def persist(candidate_text: str, scope: str, *, _observe=None) -> str:
    """Persist only beneath a temporary directory exclusively created by this call."""
    if (scope != "project" or not isinstance(candidate_text, str) or not candidate_text.strip()
            or len(candidate_text) > 300):
        raise ValueError("invalid candidate")
    from ai_companion.config import parse_config
    from ai_companion.ingest import run_ingest
    from ai_companion.normalize.redact import Redactor
    from ai_companion.store.db import connect
    from ai_companion.store.digests import triage_events
    from ai_companion.store.knowledge import publish_proposal
    from ai_companion.store.migrate import ensure_schema
    with tempfile.TemporaryDirectory(prefix="synthetic-knowledge-") as temp:
        root = Path(temp)
        info = root.lstat()
        if not root.is_dir() or root.is_symlink() or info.st_uid != os.getuid():
            raise RuntimeError("unsafe synthetic destination")
        os.chmod(root, 0o700)
        db_path = root / "synthetic.sqlite3"
        fd = os.open(db_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0), 0o600)
        os.close(fd)
        conn = connect(db_path, create=False)
        try:
            ensure_schema(conn)
            project_dir = root / "project"
            project_dir.mkdir(mode=0o700)
            log_root = root / "logs"
            log_root.mkdir(mode=0o700)
            log_path = log_root / "synthetic-session.jsonl"
            log_path.write_bytes(_synthetic_log(str(project_dir)))
            os.chmod(log_path, 0o600)
            cfg = parse_config({
                "projects": [{"id": "synthetic-project", "paths": [str(project_dir)]}],
                "sources": {"claude_code": {"root": str(log_root), "globs": ["*.jsonl"]}},
                "ingest": {"max_read_bytes": 65536, "max_line_bytes": 32768, "max_body_bytes": 4096},
            })
            conn.execute("INSERT INTO projects(project_id,paths_json,scope,created_at) VALUES(?,?,?,?)",
                         ("synthetic-project", json.dumps([str(project_dir)]), "project", "2026-01-01T00:00:00Z"))
            conn.execute("INSERT INTO sessions(session_id,agent_kind,native_session_id,project_id,cwd,first_seen_at,last_seen_at) VALUES(?,?,?,?,?,?,?)",
                         ("synthetic-session", "claude_code", "synthetic-session", "synthetic-project",
                          str(project_dir), "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z"))
            conn.execute("INSERT INTO log_sources(source_id,agent_kind,path,session_id,availability) VALUES(?,?,?,?, 'active')",
                         ("synthetic-source", "claude_code", str(log_path), "synthetic-session"))
            ingest_report = run_ingest(conn, cfg, Redactor(os.urandom(32)))
            if ingest_report.errors or ingest_report.total("events") < 1:
                raise RuntimeError("synthetic fixture ingest failed")
            triage_report = triage_events(conn, cfg.projects)
            digest = conn.execute("SELECT * FROM digests WHERE session_id='synthetic-session'").fetchone()
            if not digest or triage_report["candidates"] < 1:
                raise RuntimeError("synthetic fixture triage produced no candidate digest")
            job_id = conn.execute("SELECT job_id FROM review_jobs WHERE digest_id=?", (digest["digest_id"],)).fetchone()[0]
            evidence = {"digest_id": digest["digest_id"], "evidence_refs": [digest["digest_id"]]}
            conn.execute("INSERT INTO knowledge_proposals(proposal_id,job_id,type,scope,summary,candidate_text,evidence_json,state,created_at) VALUES(?,?, 'memory',?,'synthetic candidate',?,?, 'draft','2026-01-01T00:00:00Z')",
                         ("synthetic-proposal", job_id, "synthetic-project", candidate_text, json.dumps(evidence)))
            status = publish_proposal(conn, "synthetic-proposal", redactor=Redactor(os.urandom(32)))
            if _observe is not None:
                _observe(db_path, status)
            if status != "approved":
                raise ValueError("candidate failed canonical safety validation")
            conn.commit()
            from ai_companion.distribute import generate
            # Add non-eligible records to prove the existing distribution query filters them.
            conn.execute("INSERT INTO projects(project_id,paths_json,scope,created_at) VALUES('other-project','[]','project','2026-01-01T00:00:00Z')")
            conn.execute("INSERT INTO memory_entries VALUES('other-memory',1,'other-project','other project secret','published','2026-01-01T00:00:00Z')")
            conn.execute("INSERT INTO memory_entries VALUES('expired-memory',1,'synthetic-project','expired synthetic fact','revoked','2026-01-01T00:00:00Z')")
            conn.commit()
            seeded = conn.execute(
                "SELECT count(*) FROM memory_entries WHERE memory_id IN ('other-memory','expired-memory')"
            ).fetchone()[0]
            if seeded != 2:
                raise RuntimeError("synthetic exclusion fixtures were not committed")
            projection = generate(conn, "synthetic-project")
            context = projection["CONTEXT.md"].decode("utf-8")
            if candidate_text not in context or "other project secret" in context or "expired synthetic fact" in context:
                raise RuntimeError("project distribution scope or revocation filter failed")
            reader_program = """
import json, sys
from ai_companion.store.db import connect
from ai_companion.distribute import generate
c = connect(sys.argv[1], query_only=True, create=False)
assert c.execute("SELECT count(*) FROM memory_entries WHERE memory_id IN ('other-memory','expired-memory')").fetchone()[0] == 2
files = generate(c, 'synthetic-project')
rows = c.execute("SELECT m.memory_id, m.statement, p.digest_id, d.safe_digest FROM memory_entries m JOIN provenance p ON p.knowledge_id=m.memory_id AND p.version=m.version JOIN digests d ON d.digest_id=p.digest_id WHERE m.scope='synthetic-project' AND m.status='published'").fetchall()
assert len(rows) == 1 and rows[0]['statement'] in files['CONTEXT.md'].decode()
print('CONTEXT.md')
print(files['CONTEXT.md'].decode(), end='')
print('EVIDENCE')
for row in rows:
    digest = json.loads(row['safe_digest'])
    refs = digest.get('evidence_refs')
    assert isinstance(refs, list) and refs
    print(f"- knowledge: {row['statement']}")
    print(f"  digest: {row['digest_id']}")
    print(f"  evidence_refs: {json.dumps(refs, ensure_ascii=False)}")
c.close()
"""
            reader = subprocess.run(
                [sys.executable, "-c", reader_program, str(db_path)],
                cwd=ROOT, capture_output=True, text=True, timeout=30)
            output = reader.stdout.strip()
            if (reader.returncode or candidate_text not in output or "EVIDENCE" not in output
                    or "evidence_refs:" not in output or "other project secret" in output
                    or "expired synthetic fact" in output):
                raise RuntimeError("separate-process project/evidence read failed")
            return output
        finally:
            if conn.in_transaction:
                conn.rollback()
            conn.close()


def run(generator=None) -> str:
    if generator is None:
        # A deterministic synthetic candidate; no model, network, or external service is used.
        raw = json.dumps({"scope": "project", "candidate": "設定変更後は再起動の要否を確認する"}, ensure_ascii=False)
    else:
        raw = generator(SCENARIO)
    try:
        value = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        raise ValueError("invalid model output") from None
    if not isinstance(value, dict) or set(value) != {"scope", "candidate"}:
        raise ValueError("invalid model output")
    return persist(value["candidate"], value["scope"])


if __name__ == "__main__":
    try:
        print(run())
    except Exception:
        print("FAIL CLOSED: synthetic generation or validation failed", file=sys.stderr)
        raise SystemExit(1)
