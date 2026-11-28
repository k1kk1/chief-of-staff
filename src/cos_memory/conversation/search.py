"""語抽出と会話木・公開知識の決定的な検索。"""
import re
import unicodedata

_TOKEN = re.compile(r"[a-zA-Z0-9]+|[\u3040-\u30ff\u3400-\u9fff]{2,}")
ROUTE_RULE_VERSION = "v1"
VERIFY_CUES = ("今も", "まだ有効", "最新か", "古くなって", "今でも正しい")
KNOWLEDGE_CUES = ("手順", "やり方", "方法", "ルール", "規約", "コマンド", "設定", "どう書く", "どうやる")
PAST_CUES = ("さっき", "前に", "昨日", "先日", "以前", "何を頼", "依頼", "判断", "返却", "どうなった", "いつ")


def terms(text):
    return list(dict.fromkeys(_TOKEN.findall(unicodedata.normalize("NFKC", text).lower())))


def route(query):
    q = unicodedata.normalize("NFKC", query).lower()
    for cue in VERIFY_CUES:
        if cue in q:
            return "verify", cue
    past = next((c for c in PAST_CUES if c in q), None)
    if not past:
        cue = next((c for c in KNOWLEDGE_CUES if c in q), None)
        if cue:
            return "knowledge", cue
    return "tree", past


def search_tree(conn, query, project=None, limit=10, conv_id="main"):
    words = terms(query)
    if not words:
        return []
    found = []
    visited = set()

    def visit(level, idx):
        key = (level, idx)
        if key in visited:
            return
        visited.add(key)
        row = conn.execute(
            "SELECT kind,line FROM ct_nodes WHERE conv_id=? AND level=? AND idx=?", (conv_id, *key)
        ).fetchone()
        if row is None:
            return
        if row['kind'] == 'concat':
            if level:
                visit(level - 1, idx * 2)
                visit(level - 1, idx * 2 + 1)
            return
        if project is not None:
            state = conn.execute(
                "SELECT rule_version,state FROM ct_projects WHERE conv_id=? AND level=? AND idx=? ORDER BY rule_version DESC LIMIT 1",
                (conv_id, *key),
            ).fetchone()
            if state and state['state'] == 'none':
                return
            if state and state['state'] == 'set':
                members = {r[0] for r in conn.execute(
                    "SELECT project_id FROM ct_project_members WHERE conv_id=? AND level=? AND idx=? AND rule_version=?",
                    (conv_id, *key, state['rule_version']),
                )}
                if project not in members:
                    return
                if members != {project} and level > 0:
                    # A mixed summary cannot be filtered by its words. Descend,
                    # preserving each matching branch's own project decision.
                    visit(level - 1, idx * 2)
                    visit(level - 1, idx * 2 + 1)
                    return
        line = row['line']
        score = sum(word in line.lower() for word in words)
        if score:
            found.append((score, level, idx, line))

    rows = conn.execute("SELECT level,idx FROM ct_nodes WHERE conv_id=? ORDER BY level DESC,idx", (conv_id,)).fetchall()
    # Walk from coarsest nodes; visits handle mixed parents recursively and
    # the visited set avoids emitting a child twice if it is independently listed.
    for row in rows:
        visit(row['level'], row['idx'])
    found.sort(key=lambda x: (-x[0], -x[1], x[2]))
    return found[:limit]


def search_knowledge(conn, query, project=None, limit=10):
    words = terms(query)
    if not words:
        return []
    rows = conn.execute("""SELECT 'memory' kind,m.memory_id id,m.version,m.scope,m.statement text,COALESCE(o.origin,'auto') origin
      FROM memory_entries m LEFT JOIN knowledge_origins o ON o.knowledge_id=m.memory_id AND o.version=m.version WHERE m.status='published'
      UNION ALL SELECT 'skill',s.skill_id,v.version,s.scope,s.name || ' ' || v.content,COALESCE(o.origin,'auto')
      FROM skill_versions v JOIN skills s ON s.skill_id=v.skill_id LEFT JOIN knowledge_origins o ON o.knowledge_id=v.skill_id AND o.version=v.version WHERE v.status='published'""").fetchall()
    out=[]
    for r in rows:
        if project is not None and r['scope'] != project: continue
        matched=[w for w in words if w in r['text'].lower()]
        if matched: out.append((len(matched),r,matched))
    out.sort(key=lambda x:(-x[0],x[1]['scope'],x[1]['id']))
    return out[:limit]
