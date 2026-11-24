"""Fixed synthetic-only digest -> candidate -> validation/persistence experiment."""
from __future__ import annotations
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCENARIO = "架空のCLIツールで設定ファイルを変更した後、再起動が必要と判明した。"


def persist(candidate_text: str, scope: str, *, _observe=None) -> None:
    """Persist only beneath a temporary directory exclusively created by this call."""
    if (scope != "project" or not isinstance(candidate_text, str) or not candidate_text.strip()
            or len(candidate_text) > 300):
        raise ValueError("invalid candidate")
    from ai_companion.store.db import connect
    from ai_companion.store.migrate import ensure_schema
    from ai_companion.normalize.redact import Redactor
    from ai_companion.store.knowledge import publish_proposal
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
            conn.execute("INSERT INTO projects(project_id,paths_json,scope,created_at) VALUES('synthetic-project','[]','project','2026-01-01T00:00:00Z')")
            conn.execute("INSERT INTO sessions(session_id,agent_kind,native_session_id,project_id,first_seen_at,last_seen_at) VALUES('synthetic-session','claude_code','synthetic-session','synthetic-project','2026-01-01T00:00:00Z','2026-01-01T00:00:00Z')")
            conn.execute("INSERT INTO digests VALUES(?,?,?,?,?,?,?,?,?,?)",
                         ("synthetic-digest", "synthetic-session", "synthetic-project", "e1", "e1", 1.0,
                          "[]", json.dumps({"text": SCENARIO}), "synthetic-v1", "2026-01-01T00:00:00Z"))
            conn.execute("INSERT INTO review_jobs(idempotency_key,digest_id,tier,priority,state,created_at,updated_at) VALUES(?,?, 'judge',1,'queued',?,?)",
                         ("synthetic-job", "synthetic-digest", "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z"))
            job_id = conn.execute("SELECT job_id FROM review_jobs WHERE idempotency_key='synthetic-job'").fetchone()[0]
            conn.execute("INSERT INTO knowledge_proposals(proposal_id,job_id,type,scope,summary,candidate_text,evidence_json,state,created_at) VALUES(?,?, 'memory',?,'synthetic candidate',?,?, 'draft','2026-01-01T00:00:00Z')",
                         ("synthetic-proposal", job_id, "synthetic-project", candidate_text,
                          json.dumps({"digest_id":"synthetic-digest","evidence_refs":["synthetic-digest"]})))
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
            projection = generate(conn, "synthetic-project")
            context = projection["CONTEXT.md"].decode("utf-8")
            if candidate_text not in context or "other project secret" in context or "expired synthetic fact" in context:
                raise RuntimeError("project distribution scope or revocation filter failed")
            reader = subprocess.run(
                [sys.executable, "-c", "from pathlib import Path; import sys; from ai_companion.store.db import connect; from ai_companion.distribute import generate; c=connect(sys.argv[1], query_only=True, create=False); print(generate(c, 'synthetic-project')['CONTEXT.md'].decode()); c.close()", str(db_path)],
                cwd=ROOT, capture_output=True, text=True, timeout=30)
            if reader.returncode or candidate_text not in reader.stdout or "other project secret" in reader.stdout or "expired synthetic fact" in reader.stdout:
                raise RuntimeError("separate-process project read failed")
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
    persist(value["candidate"], value["scope"])
    return "synthetic candidate persisted; model output was not fixed"


if __name__ == "__main__":
    try:
        print(run())
    except Exception:
        print("FAIL CLOSED: synthetic generation or validation failed", file=sys.stderr)
        raise SystemExit(1)
