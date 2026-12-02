"""Tests for Antigravity transcript.jsonl discovery, ingest, redaction, and fail-closed project isolation."""
from __future__ import annotations

import json
import sqlite3
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import helpers
import cos_memory.chat.ingest as chat_ingest
from cos_memory.chat.ingest import discover_sources, get_body, ingest_file, sync
from cos_memory.chat.mcp import MemoryMCP
from cos_memory.config import load_config
from cos_memory.normalize.redact import Redactor


def _write_summary_db(db_path: Path, rows: list[tuple[str, list[str]]]) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS conversation_summaries ("
            "conversation_id TEXT PRIMARY KEY, "
            "workspace_uris TEXT NOT NULL)"
        )
        for cid, uris in rows:
            conn.execute(
                "INSERT OR REPLACE INTO conversation_summaries(conversation_id, workspace_uris) VALUES (?, ?)",
                (cid, json.dumps(uris)),
            )
        conn.commit()
    finally:
        conn.close()


class AntigravityIngestUnitTests(helpers.MemoryCase):
    def setUp(self) -> None:
        super().setUp()
        self.ag_base = self.user_home / ".gemini" / "antigravity-cli"
        self.ag_brain = self.ag_base / "brain"
        self.redactor = Redactor(b"k" * 32)

    def _stage_transcript(self, conv_id: str, lines: list[dict | str]) -> Path:
        path = self.ag_brain / conv_id / ".system_generated" / "logs" / "transcript.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        encoded = [
            item if isinstance(item, str) else json.dumps(item, ensure_ascii=False)
            for item in lines
        ]
        path.write_text("\n".join(encoded) + "\n", encoding="utf-8")
        return path

    def test_normal_ingest_filtering_tool_pairing_delegate_and_idempotency(self) -> None:
        proj_dir = self.root / "work-a"
        proj_dir.mkdir()
        proj_a = SimpleNamespace(id="proj-a", paths=(str(proj_dir),))
        conv_id = "11111111-1111-1111-1111-111111111111"
        _write_summary_db(self.ag_base / "conversation_summaries.db", [(conv_id, [proj_dir.as_uri()])])

        lines: list[dict | str] = [
            "{not valid json",
            "12345",
            {"type": "SYSTEM_MESSAGE", "step_index": 0, "status": "DONE", "content": "system prompt", "created_at": "2026-12-01T00:00:00Z"},
            {"type": "USER_INPUT", "step_index": 1, "status": "DONE", "content": "Inspect repo", "created_at": "2026-12-01T00:00:01Z"},
            {
                "type": "PLANNER_RESPONSE",
                "step_index": 2,
                "status": "DONE",
                "content": "Checking files now.",
                "tool_calls": [
                    {"name": "read_file", "args": {"Path": "/tmp/a.txt"}},
                    {"name": "run_command", "args": {"CommandLine": "false"}},
                ],
                "created_at": "2026-12-01T00:00:02Z",
            },
            {"type": "GENERIC", "step_index": 3, "status": "DONE", "content": "file body", "created_at": "2026-12-01T00:00:03Z"},
            {"type": "GENERIC", "step_index": 4, "status": "ERROR", "content": "partial err", "error": "exit status 1", "created_at": "2026-12-01T00:00:04Z"},
            {"type": "GENERIC", "step_index": 5, "status": "DONE", "content": "orphan generic should be dropped", "created_at": "2026-12-01T00:00:05Z"},
            {
                "type": "PLANNER_RESPONSE",
                "step_index": 6,
                "status": "DONE",
                "content": None,
                "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": "bg-cmd"}},
                    {"name": "read_file", "args": {"Path": "/tmp/b.txt"}},
                ],
                "created_at": "2026-12-01T00:00:06Z",
            },
            {"type": "GENERIC", "step_index": 7, "status": "RUNNING", "content": "still running", "created_at": "2026-12-01T00:00:07Z"},
            {"type": "GENERIC", "step_index": 8, "status": "DONE", "content": "b.txt content", "created_at": "2026-12-01T00:00:08Z"},
            {
                "type": "PLANNER_RESPONSE",
                "step_index": 9,
                "status": "DONE",
                "content": "Delegating work.",
                "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": "orca orchestration worker-start --workspace current --spec test"}},
                    {"name": "update_steps", "args": {"steps": []}},
                ],
                "created_at": "2026-12-01T00:00:09Z",
            },
            {"type": "GENERIC", "step_index": 10, "status": "DONE", "content": "worker started", "created_at": "2026-12-01T00:00:10Z"},
            {"type": "GENERIC", "step_index": 11, "status": "DONE", "content": "steps updated", "created_at": "2026-12-01T00:00:11Z"},
            {"type": "PLANNER_RESPONSE", "step_index": 12, "status": "RUNNING", "content": "incomplete draft", "created_at": "2026-12-01T00:00:12Z"},
            {"type": "CHECKPOINT", "step_index": 13, "status": "DONE", "content": "checkpoint", "created_at": "2026-12-01T00:00:13Z"},
            {"type": "PLANNER_RESPONSE", "status": "DONE", "content": "Final answer", "created_at": "2026-12-01T00:00:14Z"},
        ]
        path = self._stage_transcript(conv_id, lines)

        conn = self.db()
        first = ingest_file(conn, "antigravity", path, self.redactor, projects=(proj_a,))
        log_id = f"session:antigravity:{conv_id}"
        self.assertEqual(first["log_id"], log_id)
        self.assertEqual(first["added"], 7)
        self.assertEqual(first["total"], 7)

        log_row = conn.execute("SELECT agent, project, title, cwd FROM logs WHERE log_id=?", (log_id,)).fetchone()
        self.assertEqual(tuple(log_row), ("antigravity", "proj-a", conv_id, str(proj_dir)))

        msgs = conn.execute(
            "SELECT seq, kind, source_uid FROM messages WHERE log_id=? ORDER BY seq",
            (log_id,),
        ).fetchall()
        self.assertEqual(
            [(r["seq"], r["kind"], r["source_uid"]) for r in msgs],
            [
                (0, "user", "step:1"),
                (1, "talk", "step:2"),
                (2, "tool", "tool:step:2:tc:0,step:2:tc:1"),
                (3, "tool", "tool:step:6:tc:0,step:6:tc:1"),
                (4, "delegate", "step:9"),
                (5, "tool", "tool:step:9:tc:1"),
                (6, "talk", "line:17"),
            ],
        )

        # Tool aggregation preserves error info and isolates delegate GENERIC from next call.
        tool0 = json.loads(get_body(conn, log_id, 2))
        self.assertEqual([c["name"] for c in tool0["calls"]], ["read_file", "run_command"])
        self.assertEqual(tool0["calls"][0]["result"], "file body")
        self.assertIn("partial err", tool0["calls"][1]["result"])
        self.assertIn("exit status 1", tool0["calls"][1]["result"])

        tool_after_running = json.loads(get_body(conn, log_id, 3))
        self.assertEqual(tool_after_running["calls"][0]["result"], "b.txt content")
        self.assertEqual(tool_after_running["calls"][1]["result"], "")

        tool_after_delegate = json.loads(get_body(conn, log_id, 5))
        self.assertEqual(len(tool_after_delegate["calls"]), 1)
        self.assertEqual(tool_after_delegate["calls"][0]["name"], "update_steps")
        self.assertEqual(tool_after_delegate["calls"][0]["result"], "steps updated")

        delegate_body = get_body(conn, log_id, 4)
        self.assertIn("Delegating work.", delegate_body)
        self.assertIn("orca orchestration worker-start", delegate_body)

        offsets = conn.execute("SELECT COUNT(*) FROM chat_message_offsets WHERE log_id=?", (log_id,)).fetchone()[0]
        self.assertEqual(offsets, 7)

        # Idempotent second run keeps identical count and order.
        second = ingest_file(conn, "antigravity", path, self.redactor, projects=(proj_a,))
        self.assertEqual(second["added"], 0)
        self.assertEqual(second["total"], 7)
        msgs_after = conn.execute(
            "SELECT seq, kind, source_uid FROM messages WHERE log_id=? ORDER BY seq",
            (log_id,),
        ).fetchall()
        self.assertEqual([tuple(r) for r in msgs_after], [tuple(r) for r in msgs])

    def test_redaction_strips_secrets_before_storage(self) -> None:
        proj_dir = self.root / "proj-sec"
        proj_dir.mkdir()
        proj = SimpleNamespace(id="proj-sec", paths=(str(proj_dir),))
        conv_id = "22222222-2222-2222-2222-222222222222"
        _write_summary_db(self.ag_base / "conversation_summaries.db", [(conv_id, [proj_dir.as_uri()])])
        secret_u = "synthetic_user_secret_value_1"
        secret_t = "synthetic_tool_secret_value_2"
        path = self._stage_transcript(
            conv_id,
            [
                {"type": "USER_INPUT", "step_index": 0, "status": "DONE", "content": f"api_key={secret_u}", "created_at": "2026-12-01T00:00:00Z"},
                {"type": "PLANNER_RESPONSE", "step_index": 1, "status": "DONE", "content": f"token={secret_t}", "tool_calls": [{"name": "read_file", "args": {"Path": "/x"}}], "created_at": "2026-12-01T00:00:01Z"},
                {"type": "GENERIC", "step_index": 2, "status": "DONE", "content": f"Authorization: Bearer {secret_t}", "created_at": "2026-12-01T00:00:02Z"},
            ],
        )
        conn = self.db()
        ingest_file(conn, "antigravity", path, self.redactor, projects=(proj,))
        bodies = [r[0] for r in conn.execute("SELECT body FROM message_bodies").fetchall()]
        nodes = [r[0] for r in conn.execute("SELECT text FROM chat_nodes").fetchall()]
        joined = "\n".join(bodies + nodes)
        self.assertNotIn(secret_u, joined)
        self.assertNotIn(secret_t, joined)
        self.assertIn("[REDACTED:", joined)

    def test_workspace_uri_resolution_fail_closed_and_registered_isolation(self) -> None:
        proj_a_dir = self.root / "proj a"
        proj_b_dir = self.root / "proj-b"
        unreg_dir = self.root / "unregistered"
        for d in (proj_a_dir, proj_b_dir, unreg_dir):
            d.mkdir()
        projects = (
            SimpleNamespace(id="proj-a", paths=(str(proj_a_dir),)),
            SimpleNamespace(id="proj-b", paths=(str(proj_b_dir),)),
        )

        # 1. Single project with percent-encoded URI + deleted worktree resolves uniquely to proj-a.
        cid_single = "33333333-3333-3333-3333-333333333333"
        # 2. Multi-project span must fail-closed (cwd=None, project=None).
        cid_multi = "44444444-4444-4444-4444-444444444444"
        # 3. Missing row in summary DB -> cwd=None, project=None.
        cid_missing_row = "55555555-5555-5555-5555-555555555555"
        # 4. Unregistered workspace -> project=None in registered mode.
        cid_unreg = "66666666-6666-6666-6666-666666666666"

        _write_summary_db(
            self.ag_base / "conversation_summaries.db",
            [
                (cid_single, [(self.root / "deleted-worktree").as_uri(), proj_a_dir.as_uri()]),
                (cid_multi, [proj_a_dir.as_uri(), proj_b_dir.as_uri()]),
                (cid_unreg, [unreg_dir.as_uri()]),
            ],
        )
        p_single = self._stage_transcript(cid_single, [{"type": "USER_INPUT", "step_index": 0, "status": "DONE", "content": "alpha unique body", "created_at": "2026-12-01T00:00:00Z"}])
        p_multi = self._stage_transcript(cid_multi, [{"type": "USER_INPUT", "step_index": 0, "status": "DONE", "content": "cross project secret", "created_at": "2026-12-01T00:00:00Z"}])
        p_missing_row = self._stage_transcript(cid_missing_row, [{"type": "USER_INPUT", "step_index": 0, "status": "DONE", "content": "missing summary row", "created_at": "2026-12-01T00:00:00Z"}])
        p_unreg = self._stage_transcript(cid_unreg, [{"type": "USER_INPUT", "step_index": 0, "status": "DONE", "content": "unregistered body", "created_at": "2026-12-01T00:00:00Z"}])

        conn = self.db()
        sync(
            conn,
            [("antigravity", p_single), ("antigravity", p_multi), ("antigravity", p_missing_row), ("antigravity", p_unreg)],
            self.redactor,
            projects=projects,
            time_budget_seconds=None,
        )

        # 5. Missing summary DB altogether -> cwd=None, project=None.
        other_brain = self.root / "no-db" / "brain"
        cid_no_db = "77777777-7777-7777-7777-777777777777"
        p_no_db = other_brain / cid_no_db / ".system_generated" / "logs" / "transcript.jsonl"
        p_no_db.parent.mkdir(parents=True)
        p_no_db.write_text(json.dumps({"type": "USER_INPUT", "step_index": 0, "status": "DONE", "content": "no summary db body"}) + "\n", encoding="utf-8")
        ingest_file(conn, "antigravity", p_no_db, self.redactor, projects=projects)

        # 6. Corrupt summary DB -> safe fallback cwd=None, project=None without raising.
        corrupt_base = self.root / "corrupt-ag"
        corrupt_db = corrupt_base / "conversation_summaries.db"
        corrupt_db.parent.mkdir(parents=True)
        corrupt_db.write_bytes(b"not a sqlite database")
        cid_corrupt = "99999999-9999-9999-9999-999999999999"
        p_corrupt = corrupt_base / "brain" / cid_corrupt / ".system_generated" / "logs" / "transcript.jsonl"
        p_corrupt.parent.mkdir(parents=True)
        p_corrupt.write_text(json.dumps({"type": "USER_INPUT", "step_index": 0, "status": "DONE", "content": "corrupt db body"}) + "\n", encoding="utf-8")
        ingest_file(conn, "antigravity", p_corrupt, self.redactor, projects=projects)

        rows = {
            r["log_id"]: (r["project"], r["cwd"])
            for r in conn.execute("SELECT log_id, project, cwd FROM logs").fetchall()
        }
        self.assertEqual(rows[f"session:antigravity:{cid_single}"], ("proj-a", str(proj_a_dir)))
        self.assertEqual(rows[f"session:antigravity:{cid_multi}"], (None, None))
        self.assertEqual(rows[f"session:antigravity:{cid_missing_row}"], (None, None))
        self.assertEqual(rows[f"session:antigravity:{cid_unreg}"], (None, str(unreg_dir)))
        self.assertEqual(rows[f"session:antigravity:{cid_no_db}"], (None, None))
        self.assertEqual(rows[f"session:antigravity:{cid_corrupt}"], (None, None))

        # Project-scoped (registered mode) MCP sees only proj-a's own session, never multi/missing/unreg.
        mcp_a = MemoryMCP(conn, own_log=f"session:antigravity:{cid_single}", scope="project", project="proj-a")
        visible_logs = {item["log_id"] for item in mcp_a.call("memory_logs", {})}
        self.assertEqual(visible_logs, {f"session:antigravity:{cid_single}"})
        self.assertEqual(mcp_a.call("memory_search", {"query": "cross project secret"}), [])
        self.assertEqual(mcp_a.call("memory_search", {"query": "no summary db body"}), [])
        self.assertEqual(mcp_a.call("memory_view", {"log": f"session:antigravity:{cid_multi}"}), {"error": "範囲外"})

        mcp_b = MemoryMCP(conn, own_log="session:pi:other", scope="project", project="proj-b")
        self.assertEqual(mcp_b.call("memory_logs", {}), [])

        # Full scope can still inspect unassigned logs.
        mcp_full = MemoryMCP(conn, own_log="session:pi:other", scope="full", project=None)
        self.assertEqual(len(mcp_full.call("memory_logs", {})), 6)

    def test_oversized_tool_result_with_error_stays_within_4kb_and_keeps_error(self) -> None:
        conv_id = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        path = self._stage_transcript(
            conv_id,
            [
                {
                    "type": "PLANNER_RESPONSE",
                    "step_index": 0,
                    "status": "DONE",
                    "content": None,
                    "tool_calls": [{"name": "run_command", "args": {"CommandLine": "big"}}],
                    "created_at": "2026-12-01T00:00:00Z",
                },
                {
                    "type": "GENERIC",
                    "step_index": 1,
                    "status": "ERROR",
                    "content": "あ" * 2000,
                    "error": "command failed",
                    "created_at": "2026-12-01T00:00:01Z",
                },
            ],
        )
        conn = self.db()
        res = ingest_file(conn, "antigravity", path, self.redactor)
        body = json.loads(get_body(conn, res["log_id"], 0))
        result_text = body["calls"][0]["result"]
        self.assertLessEqual(len(result_text.encode("utf-8")), 4096)
        self.assertIn("[error] command failed", result_text)

    def test_cli_sync_default_enabled_and_disabled_via_memory_toml(self) -> None:
        proj_dir = self.root / "cli-proj"
        proj_dir.mkdir()
        conv_id = "88888888-8888-8888-8888-888888888888"
        _write_summary_db(self.ag_base / "conversation_summaries.db", [(conv_id, [proj_dir.as_uri()])])
        self._stage_transcript(
            conv_id,
            [{"type": "USER_INPUT", "step_index": 0, "status": "DONE", "content": "hello from cli", "created_at": "2026-12-01T00:00:00Z"}],
        )

        # Write memory.toml WITHOUT [sources.antigravity]: must be enabled by default.
        self.write_config(projects={"cli-proj": [str(proj_dir)]})
        cfg = load_config(self.home / "memory.toml")
        discovered = discover_sources(self.user_home, cfg)
        self.assertIn(("antigravity", (self.ag_brain / conv_id / ".system_generated" / "logs" / "transcript.jsonl")), discovered)

        # Disable [sources.antigravity] explicitly -> not discovered and not synced.
        self.write_config(
            projects={"cli-proj": [str(proj_dir)]},
            extra="[sources.antigravity]\nenabled = false\n",
        )
        out_disabled = self.ok("chat", "sync")
        self.assertEqual(out_disabled.strip(), "chat sync:")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM logs"), 0)

        # Re-enable by removing override -> discovered and synced into proj-a.
        self.write_config(projects={"cli-proj": [str(proj_dir)]})
        out_enabled = self.ok("chat", "sync")
        self.assertIn(f"session:antigravity:{conv_id}+1", out_enabled)
        self.assertEqual(self.scalar("SELECT project FROM logs WHERE log_id=?", f"session:antigravity:{conv_id}"), "cli-proj")
        # Second sync is idempotent and aggregated as unchanged.
        out_again = self.ok("chat", "sync")
        self.assertIn("unchanged=1", out_again)
        self.assertNotIn("None+0", out_again)
        self.assertNotIn("pending=None", out_again)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM messages WHERE log_id=?", f"session:antigravity:{conv_id}"), 1)

    def test_fast_skip_invalidates_when_summary_db_gains_workspace_uris(self) -> None:
        proj_dir = self.root / "proj-ag"
        proj_dir.mkdir()
        proj_a = SimpleNamespace(id="proj-a", paths=(str(proj_dir),))
        conv_id = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
        path = self._stage_transcript(
            conv_id,
            [{"type": "USER_INPUT", "step_index": 0, "status": "DONE", "content": "antigravity body", "created_at": "2026-12-01T00:00:00Z"}],
        )
        conn = self.db()
        base_ns = time.time_ns()
        log_id = f"session:antigravity:{conv_id}"

        with mock.patch("cos_memory.chat.ingest.time.time_ns", return_value=base_ns):
            first = ingest_file(conn, "antigravity", path, self.redactor, projects=(proj_a,))
        self.assertEqual((first["added"], first["pending"]), (1, 0))
        self.assertEqual(tuple(conn.execute("SELECT project, cwd FROM logs WHERE log_id=?", (log_id,)).fetchone()), (None, None))

        # Unchanged without summary DB fast-skips _rows.
        with mock.patch("cos_memory.chat.ingest.time.time_ns", return_value=base_ns + 100), \
                mock.patch.object(chat_ingest, "_rows", side_effect=AssertionError("_rows should be skipped")):
            skipped = ingest_file(conn, "antigravity", path, self.redactor, projects=(proj_a,))
        self.assertTrue(skipped["unchanged"])
        self.assertEqual((skipped["added"], skipped["total"], skipped["pending"]), (0, 1, 0))

        # Creating conversation_summaries.db with workspace_uris must invalidate fast-skip without touching transcript.jsonl.
        summary_db = self.ag_base / "conversation_summaries.db"
        _write_summary_db(summary_db, [(conv_id, [proj_dir.as_uri()])])
        with mock.patch("cos_memory.chat.ingest.time.time_ns", return_value=base_ns + 200):
            updated = ingest_file(conn, "antigravity", path, self.redactor, projects=(proj_a,))
        self.assertEqual((updated["added"], updated["pending"]), (0, 0))
        self.assertEqual(tuple(conn.execute("SELECT project, cwd FROM logs WHERE log_id=?", (log_id,)).fetchone()), ("proj-a", str(proj_dir)))

        # Adding an unrelated conversation to summary DB keeps fast-skip intact for this transcript.
        aged_ns = base_ns + chat_ingest.RACY_WINDOW_NS + 5_000_000_000
        with mock.patch("cos_memory.chat.ingest.time.time_ns", return_value=aged_ns):
            ingest_file(conn, "antigravity", path, self.redactor, projects=(proj_a,))
        _write_summary_db(summary_db, [(conv_id, [proj_dir.as_uri()]), ("cccccccc-cccc-cccc-cccc-cccccccccccc", [str(self.root / "other")])])
        with mock.patch("cos_memory.chat.ingest.time.time_ns", return_value=aged_ns + 100), \
                mock.patch.object(chat_ingest, "_rows", side_effect=AssertionError("unrelated summary row should still fast-skip")):
            still_skipped = ingest_file(conn, "antigravity", path, self.redactor, projects=(proj_a,))
        self.assertTrue(still_skipped["unchanged"])
        self.assertEqual(still_skipped["total"], 1)


if __name__ == "__main__":
    unittest.main()
