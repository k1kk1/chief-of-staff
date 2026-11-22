"""実験専用・本番使用不可。リポジトリ同梱の codex_basic.jsonl だけを新規 DB に取り込む。OS sandbox ではない。"""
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


_FIXTURE = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "codex_basic.jsonl"
_FIXTURE_SHA256 = "85444374e8979b481d64c060478297a97c8c280d0ab0c86b0a4d844f5e30beb9"


def _single_session_id(data: bytes) -> str:
    """Fixture bytes に session_meta が1件だけあり、IDが一意であることを検証する。"""
    ids = []
    references = []
    try:
        for raw in data.splitlines():
            if not raw.strip():
                continue
            record = json.loads(raw)
            if isinstance(record, dict):
                payload = record.get("payload")
                if isinstance(payload, dict):
                    references.extend(value for key in ("session_id", "thread_id")
                                      if isinstance((value := payload.get(key)), str) and value)
                if record.get("type") == "session_meta":
                    candidate = payload.get("id") if isinstance(payload, dict) else None
                    if not isinstance(candidate, str) or not candidate.strip():
                        raise ValueError("session_meta ID is missing")
                    ids.append(candidate)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("invalid synthetic fixture JSONL") from exc
    if len(ids) != 1:
        raise ValueError("fixture must contain exactly one session_meta with an ID")
    if any(reference != ids[0] for reference in references):
        raise ValueError("fixture contains a different session ID")
    return ids[0]


def ingest_one(source: Path, database: Path):
    source = source.resolve(strict=True)
    if not source.is_file() or source != _FIXTURE:
        raise ValueError("experimental entry accepts only the bundled synthetic codex_basic.jsonl fixture")
    fixture_bytes = source.read_bytes()
    if hashlib.sha256(fixture_bytes).hexdigest() != _FIXTURE_SHA256:
        raise ValueError("bundled fixture content differs from the approved synthetic fixture")
    session_native_id = _single_session_id(fixture_bytes)
    database.parent.mkdir(parents=True, exist_ok=True)
    # O_EXCL makes the no-overwrite rule atomic; connect(create=False) must never create a raced-in path.
    fd = os.open(database, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
    os.close(fd)
    try:
        conn = connect(database, create=False)
    except BaseException:
        database.unlink(missing_ok=True)
        raise
    try:
        ensure_schema(conn)
        sid = "trial-session"
        source_id = "src:" + hashlib.sha256(str(source).encode()).hexdigest()[:16]
        now = now_iso()
        conn.execute("INSERT INTO projects VALUES ('trial-project', '[]', 'project', ?)", (now,))
        conn.execute("INSERT INTO sessions(session_id,agent_kind,native_session_id,project_id,status,first_seen_at,last_seen_at) VALUES(?,?,?,?,?,?,?)",
                     (sid, "codex", session_native_id, "trial-project", "ended", now, now))
        cfg = SimpleNamespace(ingest=SimpleNamespace(max_read_bytes=64 * 1024 * 1024, max_line_bytes=4 * 1024 * 1024, max_body_bytes=4096))
        # Feed exactly the bytes whose hash/IDs were checked: ingest_source opens its path, so use a private snapshot.
        with tempfile.TemporaryDirectory(prefix="mac-single-session-trial-") as snapshot_dir:
            snapshot = Path(snapshot_dir) / "approved.jsonl"
            with snapshot.open("xb") as output:
                output.write(fixture_bytes)
            conn.execute("INSERT INTO log_sources(source_id,agent_kind,path,session_id,availability) VALUES(?,?,?,?, 'active')",
                         (source_id, "codex", str(snapshot), sid))
            row = conn.execute("SELECT * FROM log_sources WHERE source_id=?", (source_id,)).fetchone()
            report = ingest_source(conn, cfg, Redactor(b"synthetic-trial-key"), row)
            conn.execute("UPDATE log_sources SET path=? WHERE source_id=?", (str(source), source_id))
            return report
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="実験専用: リポジトリ同梱の合成 codex_basic.jsonl のみ。本番使用不可")
    parser.add_argument("database", type=Path, help="存在しない出力 DB")
    args = parser.parse_args()
    report = ingest_one(args.source, args.database)
    print(f"status={report.status} events={report.events} quarantined={report.quarantined}")
    return 0 if report.status == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
