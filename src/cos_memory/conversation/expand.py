"""ct expand：枝 → 葉 → 元の発言の順に読み進める（CT-DD-05）。読み取りだけ 本文は秘匿化を通して表示する。"""

from __future__ import annotations

from ..config import Config, ConfigError
from ..normalize.redact import Redactor
from . import hdb
from .schema import CONV_ID
from .tree import PENDING_LABEL

NO_SOURCE = "元の発言なし"
CHANGED = "元の発言が変わった"


def validate(item_id: int, size: int, total: int) -> None:
    """size は 1 以上の 2 の冪・id は 0 以上で size の倍数・id+size ≤ 件数（満たさなければ ConfigError＝終了コード 2）。"""
    if size < 1 or size & (size - 1):
        raise ConfigError(f"--size は 1 以上の 2 の冪でなければならない: {size}")
    if item_id < 0 or item_id % size:
        raise ConfigError(f"--id は 0 以上で --size（{size}）の倍数でなければならない: {item_id}")
    if item_id + size > total:
        raise ConfigError(f"範囲が会話の件数（{total}）を超えている: id={item_id} size={size}")


def _node_line(conn, level: int, idx: int, conv_id=CONV_ID) -> str:
    row = conn.execute("SELECT line FROM ct_nodes WHERE conv_id=? AND level=? AND idx=?", (conv_id, level, idx)).fetchone()
    return PENDING_LABEL if row is None else row["line"]


def _show_child(conn, item_id: int, size: int, indent: str, out, conv_id=CONV_ID) -> None:
    level = size.bit_length() - 1
    idx = item_id // size
    row = conn.execute("SELECT kind FROM ct_nodes WHERE conv_id=? AND level=? AND idx=?", (conv_id, level, idx)).fetchone()
    if size > 1 and row is not None and row['kind'] == 'concat':
        half = size // 2
        _show_child(conn, item_id, half, indent, out, conv_id)
        _show_child(conn, item_id + half, half, indent, out, conv_id)
        return
    out(f"{indent}{item_id}:{size} {_node_line(conn, level, idx, conv_id)}")


def original(cfg: Config, redactor: Redactor, item) -> tuple[str | None, str]:
    """元の発言を入力 DB から引く。戻り値は (本文 状態)。状態は ok・changed・gone。固定した content_hash に一致する版を選ぶ。"""
    path = cfg.conversation.hermes_db
    if item["source_key"].startswith("claude-jsonl:"):
        claude_path = cfg.conversation.claude_jsonl
        if not claude_path or "claude-jsonl:" + hdb.source_key(claude_path).removeprefix("hdb:") != item["source_key"]:
            return None, "gone"
        from . import claude_jsonl
        try:
            rows, _, _ = claude_jsonl.read(claude_path, 0, None, full=True)
        except OSError:
            return None, "gone"
        matches = [r for r in rows if r[0] == item["session_id"] and r[1] == item["message_uid"]]
        if not matches:
            return None, "gone"
        text, overflow = hdb.redact_body(redactor, matches[0][4])
        return (text, "ok") if hdb.sha256_text(text) == item["content_hash"] else (text, "changed")
    if not path or hdb.source_key(path) != item["source_key"]:
        return None, "gone"
    try:
        src = hdb.open_readonly(path)
    except hdb.SourceUnavailable:
        return None, "gone"
    try:
        rows = [r for r in hdb.read_versions(src, item["session_id"], item["message_uid"]) if not hdb.is_compaction(r)]
    except hdb.SourceFormatError:
        return None, "gone"
    finally:
        src.close()
    if not rows:
        return None, "gone"
    part = item["part"]
    texts: list[tuple[str, bool]] = []
    for r in rows:
        if part == "body":
            raw = r["content"] or ""
        else:
            n = int(part.split(":", 1)[1])
            raw = dict(hdb.terminal_commands(r["tool_calls"])).get(n)
            if raw is None:
                continue
        texts.append(hdb.redact_body(redactor, raw))
    if not texts:
        return None, "gone"
    for text, _ in texts:
        if hdb.sha256_text(text) == item["content_hash"]:
            return text, "ok"
    return texts[0][0], "changed"      # 一致する版が無いときだけ 最初の版を印つきで出す


def run_expand(conn, cfg: Config, redactor: Redactor, item_id: int, size: int, out=print, project: str | None = None, conv_id=CONV_ID) -> None:
    total = conn.execute("SELECT COUNT(*) FROM ct_items WHERE conv_id=?", (conv_id,)).fetchone()[0]
    validate(item_id, size, total)
    level = size.bit_length() - 1
    idx = item_id // size
    row = conn.execute("SELECT rule_version,state FROM ct_projects WHERE conv_id=? AND level=? AND idx=? ORDER BY rule_version DESC LIMIT 1", (conv_id, level, idx)).fetchone()
    state = row['state'] if row else 'unknown'
    members = {r[0] for r in conn.execute("SELECT project_id FROM ct_project_members WHERE conv_id=? AND level=? AND idx=? AND rule_version=?", (conv_id, level, idx, row['rule_version'] if row else ''))}
    node = conn.execute("SELECT kind FROM ct_nodes WHERE conv_id=? AND level=? AND idx=?", (conv_id, level, idx)).fetchone()
    if size > 1:
        if node is not None and node['kind'] == 'concat':
            half = size // 2
            run_expand(conn, cfg, redactor, item_id, half, out, project, conv_id)
            run_expand(conn, cfg, redactor, item_id + half, half, out, project, conv_id)
            return
        if project and state == 'none': return
        if project and state == 'set' and project not in members: return
        if project and (state == 'unknown' or (state == 'set' and len(members)>1)):
            half=size//2
            run_expand(conn,cfg,redactor,item_id,half,out,project,conv_id)
            run_expand(conn,cfg,redactor,item_id+half,half,out,project,conv_id)
            return
        out(f"{item_id}:{size} {_node_line(conn, level, idx, conv_id)}")
        half = size // 2
        for child_id in (item_id, item_id + half):
            _show_child(conn, child_id, half, "  ", out, conv_id)
        return
    if project and (state == 'none' or (state == 'set' and project not in members)):
        return
    item = conn.execute("SELECT * FROM ct_items WHERE conv_id=? AND seq=?", (conv_id, item_id)).fetchone()
    out(f"{item_id}:1 {_node_line(conn, 0, item_id, conv_id)}")
    out(f"時刻: {item['occurred_at']} 種別: {item['role']}" + (" 遅着" if item["late"] else ""))
    for ref in conn.execute("SELECT * FROM ct_refs WHERE conv_id=? AND seq=? ORDER BY ordinal", (conv_id, item_id)):
        extra = f" v{ref['version']}" if ref["version"] else ""
        out(f"参照: {ref['ref_type']} {ref['ref_id']}{extra}")
    text, state = original(cfg, redactor, item)
    if state == "gone":
        out(f"元の発言: {NO_SOURCE}")
        return
    out("元の発言:" if state == "ok" else f"元の発言（{CHANGED}）:")
    out(text)
