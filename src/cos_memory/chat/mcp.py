"""Read-only stdio JSON-RPC MCP adapter for chat memory.

Tree rendering is injected via ``view_provider``/``zoom_provider`` until the
chat tree API is stable; this module owns transport, tools, and scope checks.
"""
from __future__ import annotations

import json
import sqlite3
import sys
from datetime import datetime
from typing import Callable, TextIO

SUPPORTED_PROTOCOL_VERSIONS = ("2025-03-26", "2024-11-05")

TOOLS = [
    {"name": "memory_view", "description": "Show a session memory view", "inputSchema": {"type": "object", "properties": {"log": {"type": "string"}, "budget": {"type": "integer"}}}},
    {"name": "memory_zoom", "description": "Open a session memory node", "inputSchema": {"type": "object", "required": ["log", "id", "n"], "properties": {"log": {"type": "string"}, "id": {"type": "integer"}, "n": {"type": "integer"}, "page": {"type": "integer"}}}},
    {"name": "memory_date", "description": "Get a message date", "inputSchema": {"type": "object", "required": ["log", "id"], "properties": {"log": {"type": "string"}, "id": {"type": "integer"}}}},
    {"name": "memory_logs", "description": "List sessions in scope", "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}, "project": {"type": "string"}, "agent": {"type": "string"}, "since": {"type": "string"}, "limit": {"type": "integer"}}}},
    {"name": "memory_search", "description": "Search message text", "inputSchema": {"type": "object", "required": ["query"], "properties": {"query": {"type": "string"}, "log": {"type": "string"}, "limit": {"type": "integer"}}}},
    {"name": "memory_origin", "description": "Find a knowledge origin", "inputSchema": {"type": "object", "required": ["knowledge_id"], "properties": {"knowledge_id": {"type": "string"}, "version": {"type": "integer"}}}},
]


def _build_view(conn: sqlite3.Connection, log: str, budget: int | None):
    from .view import build_view
    return build_view(conn, log, 65536 if budget is None else budget, saved_nodes_only=True)


def _zoom(conn: sqlite3.Connection, log: str, ident: int, n: int, page: int):
    from .view import _ensure_leaves, ensure_schema
    if isinstance(ident, bool) or ident < 0 or isinstance(n, bool) or n < 1 or n & (n - 1):
        raise ValueError("id must be nonnegative and n a power of two")
    if isinstance(page, bool) or page < 0:
        raise ValueError("page must be nonnegative")
    ensure_schema(conn)
    _ensure_leaves(conn, log)
    total = conn.execute("SELECT COUNT(*) FROM messages WHERE log_id=?", (log,)).fetchone()[0]
    if ident >= total or ident + n > total:
        raise ValueError("node is outside the log")
    if n == 1:
        row = conn.execute("SELECT b.body FROM messages m JOIN message_bodies b USING(body_id) WHERE m.log_id=? AND m.seq=?", (log, ident)).fetchone()
        if row is None: raise ValueError("unknown message")
        body = row[0]
        start = page * 25000
        if start >= len(body) and (body or page): raise ValueError("page is outside the message")
        return {"id": ident, "n": 1, "page": page, "pages": max(1, (len(body) + 24999) // 25000), "text": body[start:start + 25000]}
    half = n // 2
    level = half.bit_length() - 1
    children = []
    for start in (ident, ident + half):
        row = conn.execute("SELECT text FROM chat_nodes WHERE log_id=? AND level=? AND node_index=?", (log, level, start // half)).fetchone()
        children.append({"id": start, "n": half, "text": row[0] if row else "[未要約]"})
    return {"id": ident, "n": n, "children": children}


class MemoryMCP:
    def __init__(self, conn: sqlite3.Connection | None, *, own_log: str, scope: str = "full", project: str | None = None,
                 view_provider: Callable | None = None, zoom_provider: Callable | None = None):
        self.conn, self.own_log, self.scope, self.project = conn, own_log, scope, project
        self.view_provider, self.zoom_provider = view_provider, zoom_provider
        if self.conn is not None:
            self.conn.row_factory = sqlite3.Row

    def _visible(self, log: str) -> bool:
        if self.scope == "empty" or self.conn is None:
            return False
        row = self.conn.execute("SELECT project FROM logs WHERE log_id=?", (log,)).fetchone()
        if not row: return False
        if self.own_log and log == self.own_log: return True
        if self.scope == "full": return True
        return self.project is not None and row["project"] == self.project

    def call(self, name: str, args: dict):
        if name not in {t["name"] for t in TOOLS}: raise ValueError("unknown tool")
        if self.scope == "empty" or self.conn is None:
            if name == "memory_logs":
                return []
            if name == "memory_search":
                return {"error": "範囲外"} if args.get("log") else []
            return {"error": "範囲外"}
        log = args.get("log", self.own_log)
        if name in ("memory_view", "memory_zoom", "memory_date") and not self._visible(log):
            return {"error": "範囲外"}
        if name == "memory_view":
            provider = self.view_provider or _build_view
            try: return provider(self.conn, log, args.get("budget", 65536))
            except ValueError as exc: return {"error": str(exc)}
        if name == "memory_zoom":
            provider = self.zoom_provider or _zoom
            try: value = provider(self.conn, log, args["id"], args["n"], args.get("page", 0))
            except (ValueError, KeyError) as exc: return {"error": str(exc)}
            refs = []
            for row in self.conn.execute("SELECT source_seq,target_log_id,state,ref_type,candidate FROM refs WHERE source_log_id=? AND source_seq=?", (log, args["id"])):
                ref = {"id": row["source_seq"], "target_log_id": row["target_log_id"], "state": row["state"], "ref_type": row["ref_type"]}
                target = ref["target_log_id"]
                if target and not self._visible(target):
                    ref["state"] = "out_of_scope"
                    ref["target_log_id"] = None
                candidate = row["candidate"]
                # Candidates may contain local filesystem paths; only expose opaque IDs.
                if candidate and "/" not in candidate and "\\" not in candidate:
                    ref["candidate"] = candidate
                refs.append(ref)
            value = {"content": value, "refs": refs}
            return value
        if name == "memory_date":
            row = self.conn.execute("SELECT occurred_at FROM messages WHERE log_id=? AND seq=?", (log, args["id"])).fetchone()
            if not row or not row[0]: return {"date": None}
            try: date = datetime.fromisoformat(row[0].replace("Z", "+00:00")).astimezone().isoformat()
            except ValueError: date = row[0]
            return {"date": date}
        if name == "memory_logs":
            from .view import ensure_schema
            ensure_schema(self.conn)
            sql = "SELECT l.log_id,l.agent,l.project,l.title,l.created_at,l.updated_at,l.total, (SELECT n.text FROM chat_nodes n WHERE n.log_id=l.log_id AND n.level=0 ORDER BY n.node_index DESC LIMIT 1) latest FROM logs l WHERE 1=1"
            params = []
            if self.scope != "full": sql += " AND ((? != '' AND l.log_id=?) OR (? IS NOT NULL AND l.project=?))"; params += [self.own_log, self.own_log, self.project, self.project]
            for key, column in (("project", "project"), ("agent", "agent")):
                if args.get(key): sql += f" AND l.{column}=?"; params.append(args[key])
            if args.get("since"): sql += " AND l.updated_at>=?"; params.append(args["since"])
            if args.get("query"): sql += " AND (l.title LIKE ? OR l.log_id LIKE ?)"; params += [f"%{args['query']}%"]*2
            sql += " ORDER BY l.updated_at DESC LIMIT ?"; params.append(min(max(int(args.get("limit", 50)), 1), 200))
            result = []
            for row in self.conn.execute(sql, params):
                item = dict(row)
                origins = self.conn.execute("SELECT source_log_id,source_seq FROM refs WHERE target_log_id=? ORDER BY source_log_id,source_seq", (item["log_id"],)).fetchall()
                item["started_from"] = [{"log": origin[0], "id": origin[1]} for origin in origins if self._visible(origin[0])]
                result.append(item)
            return result
        if name == "memory_search":
            sql = "SELECT m.log_id,m.seq id,m.occurred_at date,substr(b.body,1,300) excerpt FROM messages m JOIN message_bodies b USING(body_id) JOIN logs l USING(log_id) WHERE b.body LIKE ?"
            params = [f"%{args['query']}%"]
            if self.scope != "full": sql += " AND ((? != '' AND m.log_id=?) OR (? IS NOT NULL AND l.project=?))"; params += [self.own_log, self.own_log, self.project, self.project]
            if args.get("log"):
                if not self._visible(args["log"]): return {"error": "範囲外"}
                sql += " AND m.log_id=?"; params.append(args["log"])
            sql += " ORDER BY m.occurred_at DESC LIMIT ?"; params.append(min(max(int(args.get("limit", 20)), 1), 100))
            return [dict(r) for r in self.conn.execute(sql, params)]
        tables = {row[0] for row in self.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        # AIDD-116 owns this table; consume it only when its contract is present.
        if "chat_knowledge_origins" in tables:
            columns = {row[1] for row in self.conn.execute("PRAGMA table_info(chat_knowledge_origins)")}
            required = {"knowledge_id", "version", "log_id", "start_seq", "end_seq"}
            if not required.issubset(columns): return {"error": "出所の形式は未対応"}
            if "chat_origin_history" in tables:
                history_columns = {row[1] for row in self.conn.execute("PRAGMA table_info(chat_origin_history)")}
                history_required = {"knowledge_id", "version", "log_id", "start_seq", "end_seq", "reason", "message_ids_json"}
                if not history_required.issubset(history_columns): return {"error": "出所の形式は未対応"}
                uncertain = self.conn.execute("SELECT log_id FROM chat_origin_history WHERE knowledge_id=? AND (? IS NULL OR version=?)",
                                              (args["knowledge_id"], args.get("version"), args.get("version"))).fetchall()
                if any(not self._visible(row["log_id"]) for row in uncertain): return {"error": "範囲外"}
                if uncertain: return {"error": "出所が不確か"}
            rows = self.conn.execute("SELECT log_id,start_seq,end_seq,version FROM chat_knowledge_origins WHERE knowledge_id=? AND (? IS NULL OR version=?)", (args["knowledge_id"], args.get("version"), args.get("version"))).fetchall()
            if not rows and "knowledge_origins" in tables and self.conn.execute("SELECT 1 FROM knowledge_origins WHERE knowledge_id=? LIMIT 1", (args["knowledge_id"],)).fetchone():
                return {"error": "出所の形式は未対応"}
            result = []
            for row in rows:
                item = dict(row)
                if not self._visible(item["log_id"]): return {"error": "範囲外"}
                result.append(item)
            return result
        # Legacy origins do not identify a session, so their scope cannot be proven.
        return {"error": "出所の形式は未対応"}

    def handle(self, request: dict):
        method, params = request.get("method"), request.get("params") or {}
        # JSON-RPC notifications (including initialized and unknown notifications)
        # never receive a response, even if a malformed peer supplied an id.
        if isinstance(method, str) and method.startswith("notifications/"):
            return None
        if "id" not in request:
            return None
        if method == "initialize":
            requested = params.get("protocolVersion")
            version = requested if requested in SUPPORTED_PROTOCOL_VERSIONS else SUPPORTED_PROTOCOL_VERSIONS[0]
            result = {"protocolVersion": version, "capabilities": {"tools": {}}, "serverInfo": {"name": "cos-memory", "version": "0.1.0"}}
        elif method == "notifications/initialized": return None
        elif method == "tools/list": result = {"tools": TOOLS}
        elif method == "tools/call":
            try: result = {"content": [{"type": "text", "text": json.dumps(self.call(params["name"], params.get("arguments") or {}), ensure_ascii=False)}]}
            except (KeyError, ValueError, sqlite3.Error) as exc: result = {"isError": True, "content": [{"type": "text", "text": str(exc)}]}
        else: result = {"error": {"code": -32601, "message": "Method not found"}}
        return {"jsonrpc": "2.0", "id": request.get("id"), "result": result}


def serve(server: MemoryMCP, stdin: TextIO | None = None, stdout: TextIO | None = None):
    """Serve newline-delimited JSON-RPC (stdio MCP framing)."""
    stdin = sys.stdin if stdin is None else stdin
    stdout = sys.stdout if stdout is None else stdout
    for line in stdin:
        try:
            response = server.handle(json.loads(line))
            if response is not None: stdout.write(json.dumps(response, ensure_ascii=False) + "\n"); stdout.flush()
        except (ValueError, TypeError):
            stdout.write(json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}) + "\n"); stdout.flush()
