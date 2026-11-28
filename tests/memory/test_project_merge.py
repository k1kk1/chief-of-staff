"""フルアクセスで分かれた project を 後から登録した project へまとめ直す。"""
import json
import unittest
from unittest import mock

import helpers
from cos_memory import project_access
from helpers import synth

OTHER = "/home/user/other"
NO_GIT = mock.Mock(returncode=1, stdout="")


class MergeAfterRegisterTest(helpers.CompanionCase):
    def seed_knowledge(self, project_id, session_id):
        conn = self.db()
        self.addCleanup(conn.close)
        conn.execute("INSERT INTO digests VALUES ('d1',?,?,'e1','e2',1.0,'[]','{}','p','t')", (session_id, project_id))
        conn.execute("INSERT INTO memory_entries VALUES ('m1',1,?,'文','published','t')", (project_id,))
        conn.execute("INSERT INTO projections VALUES (?,?,'all',0,'h','installed',NULL)", (project_id + "|all", project_id))
        conn.commit()

    def test_register_moves_sessions_digests_and_knowledge(self):
        self.init()
        self.stage_codex("codex_basic.jsonl", replace={helpers.PROJECT_A: OTHER})
        cfg = self.home / "config.toml"
        project_access.set_access(cfg, "full")
        with mock.patch("cos_memory.config.subprocess.run", return_value=NO_GIT):
            self.ok("discover")
            old = self.q("SELECT project_id, session_id FROM sessions")[0]
            self.seed_knowledge(old["project_id"], old["session_id"])
            before = self.scalar("SELECT COUNT(*) FROM events")
            project_access.add(cfg, "mine", [OTHER])
            out = self.ok("discover")
        self.assertIn("merged=1", out)
        self.assertEqual(self.q("SELECT project_id FROM sessions")[0][0], "mine")
        self.assertEqual(self.scalar("SELECT project_id FROM digests"), "mine")
        self.assertEqual(self.scalar("SELECT scope FROM memory_entries"), "mine")
        self.assertEqual(self.q("SELECT project_id, state FROM projections")[0]["state"], "planned")
        self.assertEqual(self.q("SELECT project_id FROM projections")[0][0], "mine")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM projects WHERE project_id=?", old["project_id"]), 1)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM events"), before)

    def test_knowledge_stays_when_old_project_keeps_other_sessions(self):
        self.init()
        self.stage_codex("codex_basic.jsonl", replace={helpers.PROJECT_A: OTHER + "/sub"}, session="s1")
        self.stage_claude("claude_basic.jsonl", cwd=OTHER, replace={helpers.PROJECT_A: OTHER})
        cfg = self.home / "config.toml"
        project_access.set_access(cfg, "full")
        with mock.patch("cos_memory.config.subprocess.run", return_value=NO_GIT):
            self.ok("discover")
            rows = self.q("SELECT project_id, session_id, cwd FROM sessions")
            self.assertEqual(len({r["project_id"] for r in rows}), 2)
            sub = next(r for r in rows if r["cwd"].endswith("/sub"))
            self.seed_knowledge(sub["project_id"], sub["session_id"])
            project_access.add(cfg, "mine", [OTHER + "/sub"])
            self.ok("discover")
        self.assertEqual(self.scalar("SELECT scope FROM memory_entries"), "mine")

    def test_log_project_merges_explicitly(self):
        self.init({"mine": ["/work/mine"]})
        log = synth.ClaudeLog("nocwd")
        log.human("cwd なし")
        for row in log.rows:
            row.pop("cwd")
        self.stage_claude(log.bytes())
        project_access.set_access(self.home / "config.toml", "full")
        self.ok("discover")
        old = self.q("SELECT project_id, session_id FROM sessions")[0]
        self.seed_knowledge(old["project_id"], old["session_id"])
        code, out, _ = self.cli("project", "merge", "mine", "mine")
        self.assertNotEqual(code, 0)
        self.assertNotEqual(self.cli("project", "merge", old["project_id"], "nope")[0], 0)
        self.assertEqual(self.q("SELECT project_id FROM sessions")[0][0], old["project_id"])
        out = self.ok("project", "merge", old["project_id"], "mine")
        self.assertIn("sessions=1", out)
        self.assertEqual(self.q("SELECT project_id FROM sessions")[0][0], "mine")
        self.assertEqual(self.scalar("SELECT scope FROM memory_entries"), "mine")
        self.ok("discover")
        self.assertEqual(self.q("SELECT project_id FROM sessions")[0][0], "mine")


if __name__ == "__main__":
    unittest.main()
