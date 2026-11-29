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


class MemoryMCP:
    def __init__(self, conn: sqlite3.Connection, *, own_log: str, scope: str = "full", project: str | None = None,
                 view_provider: Callable | None = None, zoom_provider: Callable | None = None):
        self.conn, self.own_log, self.scope, self.project = conn, own_log, scope, project
        self.view_provider, self.zoom_provider = view_provider, zoom_provider
        self.conn.row_factory = sqlite3.Row

    def _visible(self, log: str) -> bool:
        row = self.conn.execute("SELECT project FROM logs WHERE log_id=?", (log,)).fetchone()
        if not row: return False
        if log == self.own_log: return True
        if self.scope == "full": return True
        return self.project is not None and row["project"] == self.project

    def call(self, name: str, args: dict):
        if name not in {t["name"] for t in TOOLS}: raise ValueError("unknown tool")
        log = args.get("log", self.own_log)
        if name in ("memory_view", "memory_zoom", "memory_date") and not self._visible(log):
            return {"error": "範囲外"}
        if name == "memory_view":
            if not self.view_provider: return {"error": "view adapter unavailable"}
            return self.view_provider(self.conn, log, args.get("budget"))
        if name == "memory_zoom":
            if not self.zoom_provider: return {"error": "zoom adapter unavailable"}
            value = self.zoom_provider(self.conn, log, args["id"], args["n"], args.get("page", 0))
            refs = [dict(r) for r in self.conn.execute("SELECT * FROM refs WHERE source_log_id=? AND source_seq=?", (log, args["id"]))]
            for ref in refs:
                target = ref.get("target_log_id")
                if target and not self._visible(target):
                    ref["state"] = "out_of_scope"
                    ref["target_log_id"] = None
            value = {"content": value, "refs": refs}
            return value
        if name == "memory_date":
            row = self.conn.execute("SELECT occurred_at FROM messages WHERE log_id=? AND seq=?", (log, args["id"])).fetchone()
            return {"date": row[0] if row else None}
        if name == "memory_logs":
            sql = "SELECT l.*, (SELECT b.body FROM messages m JOIN message_bodies b USING(body_id) WHERE m.log_id=l.log_id ORDER BY m.seq DESC LIMIT 1) latest FROM logs l WHERE 1=1"
            params = []
            if self.scope != "full": sql += " AND (l.log_id=? OR (? IS NOT NULL AND l.project=?))"; params += [self.own_log, self.project, self.project]
            for key, column in (("project", "project"), ("agent", "agent")):
                if args.get(key): sql += f" AND l.{column}=?"; params.append(args[key])
            if args.get("since"): sql += " AND l.updated_at>=?"; params.append(args["since"])
            if args.get("query"): sql += " AND (l.title LIKE ? OR l.log_id LIKE ?)"; params += [f"%{args['query']}%"]*2
            sql += " ORDER BY l.updated_at DESC LIMIT ?"; params.append(min(max(int(args.get("limit", 50)), 1), 200))
            return [dict(r) for r in self.conn.execute(sql, params)]
        if name == "memory_search":
            sql = "SELECT m.log_id,m.seq id,m.occurred_at date,substr(b.body,1,300) excerpt FROM messages m JOIN message_bodies b USING(body_id) JOIN logs l USING(log_id) WHERE b.body LIKE ?"
            params = [f"%{args['query']}%"]
            if self.scope != "full": sql += " AND (m.log_id=? OR (? IS NOT NULL AND l.project=?))"; params += [self.own_log, self.project, self.project]
            if args.get("log"):
                if not self._visible(args["log"]): return {"error": "範囲外"}
                sql += " AND m.log_id=?"; params.append(args["log"])
            sql += " ORDER BY m.occurred_at DESC LIMIT ?"; params.append(min(max(int(args.get("limit", 20)), 1), 100))
            return [dict(r) for r in self.conn.execute(sql, params)]
        columns = {row[1] for row in self.conn.execute("PRAGMA table_info(knowledge_origins)")}
        # Legacy origins do not identify a session, so their scope cannot be proven.
        position_column = "id" if "id" in columns else "i" if "i" in columns else None
        if "log_id" not in columns or position_column is None or "version" not in columns:
            return {"error": "出所の形式は未対応"}
        rows = self.conn.execute(f"SELECT log_id,{position_column} AS id,version FROM knowledge_origins WHERE knowledge_id=? AND (? IS NULL OR version=?)", (args["knowledge_id"], args.get("version"), args.get("version"))).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            if not self._visible(item["log_id"]):
                return {"error": "範囲外"}
            result.append(item)
        return result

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


def serve(server: MemoryMCP, stdin: TextIO = sys.stdin, stdout: TextIO = sys.stdout):
    """Serve newline-delimited JSON-RPC (stdio MCP framing)."""
    for line in stdin:
        try:
            response = server.handle(json.loads(line))
            if response is not None: stdout.write(json.dumps(response, ensure_ascii=False) + "\n"); stdout.flush()
        except (ValueError, TypeError):
            stdout.write(json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}) + "\n"); stdout.flush()
