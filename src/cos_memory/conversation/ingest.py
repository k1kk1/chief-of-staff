"""ct ingest：Hermes の DB を読み取り専用で開き 発言を message_uid ごとに1件へ 末尾へ連番で追記する（CT-DD-02・CT-DD-03）。

モデルは呼ばない。本文は保存せず 1行・位置・content_hash だけを持つ。tool の本文は取り込まない。
呼び出し側が WriterLock を取り 書き込みの接続を渡す。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from ..config import Config
from ..normalize.redact import Redactor
from ..store.db import write_transaction
from ..util import now_iso
from . import hdb, tree
from .schema import CONV_ID, validate_conv_id

LINE_SUMMARY_CHARS = 200     # 委任・返却の1行に入れる 1行目の要点の長さ


@dataclass
class Candidate:
    session_id: str
    uid: str
    part: str
    role: str
    occurred_at: str
    sort_key: tuple
    text: str             # 秘匿化後の本文（保存しない）
    overflow: bool
    line: str | None = None      # 委任・返却の1行（本文は text）
    task_id: str | None = None


@dataclass
class CtIngestReport:
    mode: str = "incremental"
    messages: int = 0
    new: int = 0
    duplicates: int = 0
    delegate: int = 0
    returns: int = 0
    late: int = 0
    compaction_rows: int = 0
    variants_ignored: int = 0
    empty: int = 0
    tree: tree.TreeStats = field(default_factory=tree.TreeStats)
    total: int = 0

    def fields(self) -> dict:
        return {
            "mode": self.mode, "messages": self.messages, "new": self.new, "duplicates": self.duplicates,
            "delegate": self.delegate, "return": self.returns, "late": self.late,
            "compaction_rows": self.compaction_rows, "variants_ignored": self.variants_ignored, "empty": self.empty,
            "verbatim": self.tree.verbatim, "pending": self.tree.pending, "concat": self.tree.concat,
            "omitted": self.tree.omitted, "total": self.total,
        }


def _candidates(msg: hdb.Message, redactor: Redactor, report: CtIngestReport) -> list[Candidate]:
    report.compaction_rows += sum(1 for r in msg.rows if hdb.is_compaction(r))
    row, ignored = hdb.adopt(msg.rows)
    if row is None:
        return []
    report.variants_ignored += ignored
    occurred = hdb.iso_from_timestamp(row["timestamp"])
    out: list[Candidate] = []
    content = row["content"] or ""
    if content.strip():
        text, overflow = hdb.redact_body(redactor, content)
        out.append(Candidate(msg.session_id, msg.uid, "body", row["role"], occurred, (occurred, msg.session_id, row["id"], 0),
                             text, overflow))
    else:
        report.empty += 1       # 採った版の本文が空なら発言の項目は作らない（後の版で置き換えない）
    if row["role"] == "assistant":
        for n, command in hdb.terminal_commands(row["tool_calls"]):
            found = hdb.classify_command(command)
            if found is None:
                continue
            role, name = found
            text, overflow = hdb.redact_body(redactor, command)
            task_id = None if overflow else hdb.task_id_of(text)
            first = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
            line = tree.normalize_line(" ".join(filter(None, (name, f"task={task_id}" if task_id else "", first[:LINE_SUMMARY_CHARS]))))
            out.append(Candidate(msg.session_id, msg.uid, f"call:{n}", role, occurred, (occurred, msg.session_id, row["id"], 1 + n),
                                 text, overflow, line=line, task_id=task_id))
    return out


def run_ct_ingest(conn, cfg: Config, redactor: Redactor, *, full: bool = False, conv_id: str | None = None) -> CtIngestReport:
    """hermes_db を取り込む。Orcaタイトルの自動割当はClaude registry入力だけで行う。"""
    target_conv_id = conv_id if conv_id is not None else CONV_ID
    conv = cfg.conversation
    if not conv.hermes_db or not Path(conv.hermes_db).is_file():
        report = CtIngestReport(mode="full" if full else "incremental")
        _ingest_claude_jsonls(conn, cfg, redactor, _dedupe_claude_conversation_paths(_claude_conversation_paths(cfg), conv_id), full, report)
        return report
    key = hdb.source_key(conv.hermes_db)
    limit = conv.line_max_bytes
    report = CtIngestReport(mode="full" if full else "incremental")
    src = hdb.open_readonly(conv.hermes_db)
    try:
        with write_transaction(conn):
            now = now_iso()
            conn.execute("INSERT OR IGNORE INTO ct_conversations (conv_id,created_at) VALUES (?,?)", (target_conv_id, now))
            conn.execute("INSERT OR IGNORE INTO ct_sources (source_key,kind,created_at) VALUES (?,'hermes',?)", (key, now))
            conn.execute("INSERT OR IGNORE INTO ct_source_metadata(source_key,adapter_kind) VALUES (?,'hermes')", (key,))
            wm = conn.execute("SELECT last_rowid,fingerprint FROM ct_watermarks WHERE source_key=?", (key,)).fetchone()
            max_id, fingerprint = hdb.table_state(src)
            replaced = wm is None or wm["fingerprint"] != fingerprint or max_id < wm["last_rowid"]
            since = 0 if (full or replaced) else wm["last_rowid"]
            if since == 0 and wm is not None and not full:
                report.mode = "reread"      # DB が置き換わったとみなして読み直す
            cands: list[Candidate] = []
            messages = hdb.read_messages(src, conv.hermes_sources, since)
            report.messages = len(messages)
            for msg in messages:
                cands += _candidates(msg, redactor, report)
            fresh = []
            for c in cands:
                if conn.execute("SELECT 1 FROM ct_items WHERE source_key=? AND session_id=? AND message_uid=? AND part=?",
                                (key, c.session_id, c.uid, c.part)).fetchone():
                    report.duplicates += 1
                else:
                    fresh.append(c)
            fresh.sort(key=lambda c: c.sort_key)
            top = conn.execute("SELECT MAX(seq) AS s, MAX(occurred_at) AS t FROM ct_items WHERE conv_id=?", (target_conv_id,)).fetchone()
            seq = 0 if top["s"] is None else top["s"] + 1
            newest = top["t"]
            for c in fresh:
                _store(conn, cfg, key, seq, c, late=newest is not None and c.occurred_at < newest, limit=limit, now=now,
                       stats=report.tree, conv_id=target_conv_id)
                report.late += newest is not None and c.occurred_at < newest
                report.delegate += c.role == "delegate"
                report.returns += c.role == "return"
                seq += 1
            report.new = len(fresh)
            report.total = seq
            conn.execute("INSERT INTO ct_watermarks (source_key,last_rowid,fingerprint,updated_at) VALUES (?,?,?,?) "
                         "ON CONFLICT(source_key) DO UPDATE SET last_rowid=excluded.last_rowid, "
                         "fingerprint=excluded.fingerprint, updated_at=excluded.updated_at", (key, max_id, fingerprint, now))
    finally:
        src.close()
    _ingest_claude_jsonls(conn, cfg, redactor, _dedupe_claude_conversation_paths(_claude_conversation_paths(cfg), conv_id), full, report)
    return report


def _claude_paths(cfg: Config) -> list[str]:
    from .claude_sessions import certified_files
    from ..config import resolve_paths
    paths = [cfg.conversation.claude_jsonl] if cfg.conversation.claude_jsonl else []
    paths.extend(certified_files(resolve_paths().home))
    return list(dict.fromkeys(paths))


def _claude_conversation_paths(cfg: Config) -> list[tuple[str, str]]:
    from .claude_sessions import certified_conversations
    from ..config import resolve_paths
    paths = [(cfg.conversation.claude_jsonl, CONV_ID)] if cfg.conversation.claude_jsonl else []
    paths.extend(certified_conversations(resolve_paths().home))
    return list(dict.fromkeys(paths))


def _dedupe_claude_conversation_paths(paths: list[tuple[str, str]], explicit_conv_id: str | None = None) -> list[tuple[str, str]]:
    """Collapse real paths; explicit CLI target wins, else one identified title wins."""
    grouped: dict[str, tuple[str, set[str]]] = {}
    for path, cid in paths:
        real = str(Path(path).expanduser().resolve(strict=False))
        if real not in grouped:
            grouped[real] = (path, set())
        grouped[real][1].add(cid)
    result = []
    for real, (path, ids) in grouped.items():
        if explicit_conv_id is not None:
            selected = explicit_conv_id
        else:
            identified = ids - {CONV_ID}
            selected = next(iter(identified)) if len(identified) == 1 else CONV_ID
        result.append((path, selected))
    return result

def _ingest_claude_jsonls(conn, cfg, redactor: Redactor, paths: list[tuple[str, str]], full: bool, report: CtIngestReport) -> None:
    from . import claude_jsonl
    if not paths:
        return
    now = now_iso()
    fresh: list[tuple[str, str, Candidate]] = []
    watermarks = []
    with write_transaction(conn):
        for path, source_conv_id in paths:
            conn.execute("INSERT OR IGNORE INTO ct_conversations (conv_id,created_at) VALUES (?,?)", (source_conv_id, now))
            key = "claude-jsonl:" + hdb.source_key(path).removeprefix("hdb:")
            conn.execute("INSERT OR IGNORE INTO ct_sources (source_key,kind,created_at) VALUES (?,'hermes',?)", (key, now))
            conn.execute("INSERT OR IGNORE INTO ct_source_metadata(source_key,adapter_kind) VALUES (?,'claude_jsonl')", (key,))
            meta = conn.execute("SELECT fingerprint,byte_offset FROM ct_source_metadata WHERE source_key=?", (key,)).fetchone()
            rows, new_offset, fingerprint = claude_jsonl.read(path, meta["byte_offset"], meta["fingerprint"], full=full)
            watermarks.append((fingerprint, new_offset, key))
            report.messages += len(rows)
            for session, uid, role, occurred, raw, position in rows:
                text, overflow = hdb.redact_body(redactor, raw)
                if not text.strip():
                    report.empty += 1
                    continue
                if conn.execute("SELECT 1 FROM ct_items WHERE source_key=? AND session_id=? AND message_uid=? AND part='body'", (key, session, uid)).fetchone():
                    report.duplicates += 1
                    continue
                fresh.append((key, source_conv_id, Candidate(session, uid, "body", role, occurred, (occurred, session, position), text, overflow)))
        fresh.sort(key=lambda item: (*item[2].sort_key, item[0]))
        sequences = {}
        for key, source_conv_id, c in fresh:
            if source_conv_id not in sequences:
                top = conn.execute("SELECT MAX(seq) AS s,MAX(occurred_at) AS t FROM ct_items WHERE conv_id=?", (source_conv_id,)).fetchone()
                sequences[source_conv_id] = [0 if top["s"] is None else top["s"] + 1, top["t"]]
            seq, newest = sequences[source_conv_id]
            late = newest is not None and c.occurred_at < newest
            _store(conn, cfg, key, seq, c, late=late, limit=cfg.conversation.line_max_bytes, now=now, stats=report.tree, conv_id=source_conv_id)
            sequences[source_conv_id][0] += 1
            report.late += late
            seq += 1
        report.new += len(fresh)
        report.total = sum(v[0] for v in sequences.values()) if sequences else 0
        for fingerprint, offset, key in watermarks:
            conn.execute("UPDATE ct_source_metadata SET fingerprint=?,byte_offset=? WHERE source_key=?", (fingerprint, offset, key))


def ingest_pi_jsonl(conn, cfg: Config, redactor: Redactor, path: str | Path, *, conv_id: str = CONV_ID, full: bool = False, leaf_id: str | None = None) -> CtIngestReport:
    """Incrementally ingest one explicitly selected Pi session file; never discovers sessions."""
    from . import pi_jsonl

    target_conv_id = validate_conv_id(conv_id)
    source_path = Path(path).expanduser()
    if not source_path.is_file():
        raise FileNotFoundError(source_path)
    key = "pi-jsonl:" + hdb.source_key(source_path).removeprefix("hdb:")
    report = CtIngestReport(mode="full" if full else "incremental")
    now = now_iso()
    with write_transaction(conn):
        conn.execute("INSERT OR IGNORE INTO ct_conversations (conv_id,created_at) VALUES (?,?)", (target_conv_id, now))
        # schema 9's ct_sources.kind is constrained to 'hermes'; Claude JSONL uses
        # this same legacy source category. Distinguish Pi by its stable source key.
        conn.execute("INSERT OR IGNORE INTO ct_sources (source_key,kind,created_at) VALUES (?,'hermes',?)", (key, now))
        watermark = conn.execute("SELECT last_rowid,fingerprint FROM ct_watermarks WHERE source_key=?", (key,)).fetchone()
        offset = 0 if full or watermark is None else int(watermark["last_rowid"])
        rows, new_offset, fingerprint = pi_jsonl.read(str(source_path), offset,
            None if watermark is None else watermark["fingerprint"], full=full, leaf_id=leaf_id)
        report.messages = len(rows)
        fresh = []
        for session, uid, role, occurred, raw, position in rows:
            text, overflow = hdb.redact_body(redactor, raw)
            if not text.strip():
                report.empty += 1
                continue
            if conn.execute("SELECT 1 FROM ct_items WHERE source_key=? AND session_id=? AND message_uid=? AND part='body'", (key, session, uid)).fetchone():
                report.duplicates += 1
                continue
            fresh.append(Candidate(session, uid, "body", role, occurred, (occurred, session, position), text, overflow))
        fresh.sort(key=lambda c: c.sort_key)
        top = conn.execute("SELECT MAX(seq) AS s,MAX(occurred_at) AS t FROM ct_items WHERE conv_id=?", (target_conv_id,)).fetchone()
        seq = 0 if top["s"] is None else top["s"] + 1
        newest = top["t"]
        for candidate in fresh:
            late = newest is not None and candidate.occurred_at < newest
            _store(conn, cfg, key, seq, candidate, late=late, limit=cfg.conversation.line_max_bytes,
                   now=now, stats=report.tree, conv_id=target_conv_id)
            report.late += late
            seq += 1
        report.new = len(fresh)
        report.total = seq
        conn.execute("INSERT INTO ct_watermarks (source_key,last_rowid,fingerprint,updated_at) VALUES (?,?,?,?) "
                     "ON CONFLICT(source_key) DO UPDATE SET last_rowid=excluded.last_rowid, fingerprint=excluded.fingerprint, updated_at=excluded.updated_at",
                     (key, new_offset, fingerprint, now))
    return report


def register_pi_session(conn, path: str | Path, conv_id: str, leaf_id: str | None = None) -> None:
    """Validate and persist one explicit Pi session-to-conversation registration."""
    from . import pi_jsonl
    import json

    source = Path(path).expanduser().resolve(strict=True)
    if not source.is_file():
        raise FileNotFoundError(source)
    target = validate_conv_id(conv_id)
    rows, _, fingerprint = pi_jsonl.read(str(source), 0, None, full=True, leaf_id=leaf_id, strict_header=True)
    # Header identity is included in each emitted row; empty sessions need direct header validation.
    data = source.read_bytes().splitlines()
    header = json.loads(data[0])
    session_id = header["id"]
    selected_leaf = pi_jsonl._previous_state(fingerprint)[2]
    if rows and any(row[0] != session_id for row in rows):
        raise ValueError("inconsistent Pi session IDs")
    if leaf_id is not None and selected_leaf != leaf_id:
        raise ValueError("selected Pi leaf is not a current leaf")
    key = "pi-jsonl:" + hdb.source_key(source).removeprefix("hdb:")
    existing = conn.execute("SELECT conv_id,session_id,leaf_id FROM ct_pi_registry WHERE path=?", (str(source),)).fetchone()
    if existing:
        if (existing["conv_id"], existing["session_id"], existing["leaf_id"]) != (target, session_id, selected_leaf):
            raise ValueError("Pi path is already registered with a different conversation or leaf")
        return
    conn.execute("INSERT INTO ct_pi_registry(path,conv_id,session_id,leaf_id,source_key,created_at) VALUES (?,?,?,?,?,?)",
                 (str(source), target, session_id, selected_leaf, key, now_iso()))


def sync_registered_pi(conn, cfg: Config, redactor: Redactor) -> None:
    import json
    from . import pi_jsonl
    registrations = conn.execute("SELECT path,conv_id,session_id,leaf_id FROM ct_pi_registry ORDER BY path").fetchall()
    for item in registrations:
        path = Path(item["path"])
        current_leaf = pi_jsonl.registered_branch_leaf(str(path), item["leaf_id"])
        if current_leaf is None:
            raise ValueError(f"registered Pi session identity or leaf changed: {path}")
        rows, _, fingerprint = pi_jsonl.read(str(path), 0, None, full=True, leaf_id=current_leaf, strict_header=True)
        header = json.loads(path.read_bytes().splitlines()[0])
        # Identity/branch changes invalidate the registration; appends may extend its leaf.
        if header.get("id") != item["session_id"] or any(row[0] != item["session_id"] for row in rows):
            raise ValueError(f"registered Pi session identity changed: {path}")
        ingest_pi_jsonl(conn, cfg, redactor, path, conv_id=item["conv_id"], leaf_id=current_leaf)


def _store(conn, cfg: Config, key: str, seq: int, c: Candidate, *, late: bool, limit: int, now: str, stats: tree.TreeStats, conv_id: str = CONV_ID) -> None:
    conn.execute(
        "INSERT INTO ct_items (conv_id,seq,source_key,session_id,message_uid,part,role,occurred_at,appended_at,content_hash,byte_len,late) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (conv_id, seq, key, c.session_id, c.uid, c.part, c.role, c.occurred_at, now, hdb.sha256_text(c.text),
         tree.byte_len(c.text), int(late)))
    if c.task_id:
        conn.execute("INSERT INTO ct_refs (conv_id,seq,ordinal,ref_type,ref_id) VALUES (?,?,0,'task',?)", (conv_id, seq, c.task_id))
    state, members = tree.leaf_projects(c.text, cfg.projects, bool(c.task_id), c.overflow)
    tree.record_projects(conn, 0, seq, state, members, conv_id)
    if c.overflow:
        kind, line, reason = "omitted", tree.OVERFLOW_LINE, "redaction_overflow"
    else:
        line = tree.normalize_line(c.line if c.line is not None else c.text)
        if c.line is not None:
            line = tree.truncate_bytes(line, limit)
        kind, reason = ("verbatim" if tree.byte_len(line) <= limit else "summary"), None
    tree.add_leaf(conn, seq, kind=kind, line=line, reason=reason, limit=limit, now=now, stats=stats, conv_id=conv_id)
