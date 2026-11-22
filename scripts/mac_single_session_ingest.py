"""限定入力を新規隔離DBへ取り込む実験経路。OS隔離・通信遮断は強制しない。"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace

from ai_companion.ingest import ingest_source
from ai_companion.normalize.redact import Redactor
from ai_companion.store.db import connect
from ai_companion.store.migrate import ensure_schema
from ai_companion.util import now_iso

MAX_INPUT_BYTES = 64 *  1024 * 1024
MAX_LINE_BYTES = 4 * 1024 * 1024


def _validate_single_session(data: bytes) -> str:
    ids: list[str] = []
    refs: list[str] = []
    try:
        for raw in data.splitlines():
            if not raw.strip():
                continue
            if len(raw) > MAX_LINE_BYTES:
                raise ValueError("input line exceeds the size limit")
            item = json.loads(raw)
            if not isinstance(item, dict):
                continue
            payload = item.get("payload")
            if isinstance(payload, dict):
                refs.extend(v for k in ("session_id", "thread_id")
                            if isinstance((v := payload.get(k)), str) and v)
            if item.get("type") == "session_meta":
                sid = payload.get("id") if isinstance(payload, dict) else None
                if not isinstance(sid, str) or not sid.strip():
                    raise ValueError("session metadata is missing an ID")
                ids.append(sid)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("input is not valid JSONL") from exc
    if len(ids) != 1 or any(ref != ids[0] for ref in refs):
        raise ValueError("input must contain exactly one consistent session")
    return ids[0]


def _snapshot(source: Path) -> bytes:
    path = source.resolve(strict=True)
    if not path.is_file():
        raise ValueError("input must be one regular file")
    fd = os.open(path, os.O_RDONLY)
    try:
        before = os.fstat(fd)
        if before.st_size <= 0 or before.st_size > MAX_INPUT_BYTES:
            raise ValueError("input size is outside permitted bounds")
        chunks = []
        remaining = MAX_INPUT_BYTES + 1
        while remaining:
            part = os.read(fd, min(1024 * 1024, remaining))
            if not part:
                break
            chunks.append(part)
            remaining -= len(part)
        snapshot = b"".join(chunks)
        after = os.fstat(fd)
        current = path.stat()
        signature = lambda s: (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
        if signature(before) != signature(after) or signature(after) != signature(current):
            raise ValueError("input changed while snapshotting; retry with a quiescent file")
        if len(snapshot) != before.st_size or len(snapshot) > MAX_INPUT_BYTES:
            raise ValueError("input size changed while snapshotting")
        return snapshot
    finally:
        os.close(fd)


def ingest_one(source: Path, database: Path):
    """Snapshot exactly source, validate its session, and ingest only snapshot bytes."""
    data = _snapshot(Path(source))
    native_id = _validate_single_session(data)
    destination = Path(database).absolute()
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
    os.close(fd)
    conn = None
    try:
        conn = connect(destination, create=False)
        ensure_schema(conn)
        now = now_iso()
        sid = "isolated-session"
        source_id = "src:" + hashlib.sha256(data).hexdigest()[:16]
        cfg = SimpleNamespace(ingest=SimpleNamespace(max_read_bytes=MAX_INPUT_BYTES,
            max_line_bytes=MAX_LINE_BYTES, max_body_bytes=4096))
        with tempfile.TemporaryDirectory(prefix="mac-single-session-snapshot-") as tmp:
            snapshot = Path(tmp) / "selected.jsonl"
            with snapshot.open("xb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            conn.execute("INSERT INTO projects VALUES ('isolated-project', '[]', 'project', ?)", (now,))
            conn.execute("INSERT INTO sessions(session_id,agent_kind,native_session_id,project_id,status,first_seen_at,last_seen_at) VALUES(?,?,?,?,?,?,?)",
                         (sid, "codex", native_id, "isolated-project", "ended", now, now))
            conn.execute("INSERT INTO log_sources(source_id,agent_kind,path,session_id,availability) VALUES(?,?,?,?, 'active')",
                         (source_id, "codex", str(snapshot), sid))
            src = conn.execute("SELECT * FROM log_sources WHERE source_id=?", (source_id,)).fetchone()
            report = ingest_source(conn, cfg, Redactor(b"isolated-ingest-key"), src)
            if report.status != "ok":
                raise ValueError("ingest did not complete successfully")
            # Remove temporary path from persistent metadata; no source path or content is printed.
            conn.execute("UPDATE log_sources SET path='[private snapshot removed]' WHERE source_id=?", (source_id,))
            return report
    except BaseException:
        # Never unlink paths here: another process may have replaced the DB or sidecars.
        # Leave any partial output for explicit owner inspection/removal.
        if conn is not None:
            conn.close()
            conn = None
        raise
    finally:
        if conn is not None:
            conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="明示する単一 Codex JSONL ファイル")
    parser.add_argument("database", type=Path, help="新規専用 DB の出力先")
    args = parser.parse_args()
    try:
        report = ingest_one(args.source, args.database)
        print(f"status={report.status} events={report.events} quarantined={report.quarantined}")
        return 0
    except Exception as exc:
        print(f"FAIL CLOSED: {type(exc).__name__}; input not accepted; use a quiescent single-session JSONL and a new isolated DB path", file=__import__('sys').stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
