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

    def test_v2_absorb_without_legacy_digests_preserves_chat_knowledge(self):
        self.init({"mine": ["/work/mine"]})
        import sqlite3
        from cos_memory.config import load_config
        from cos_memory.project_merge import absorb_moved

        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.execute("CREATE TABLE sessions (session_id TEXT PRIMARY KEY, project_id TEXT)")
        conn.execute("INSERT INTO sessions VALUES ('s1', 'old-project')")
        conn.execute("CREATE TABLE chat_knowledge_origins (knowledge_id TEXT, project_id TEXT, ref TEXT)")
        conn.execute("INSERT INTO chat_knowledge_origins VALUES ('k1', 'old-project', 'synthetic-ref')")
        self.assertEqual(absorb_moved(conn, load_config(self.home / "config.toml"),
                                      {"s1": "old-project"}, {"s1": "mine"}), 1)
        self.assertEqual(conn.execute("SELECT project_id FROM chat_knowledge_origins").fetchone()[0], "old-project")
        conn.close()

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

    def test_partial_merge_moves_only_related_knowledge(self):
        self.init({"mine": ["/work/mine"]})
        self.stage_codex("codex_basic.jsonl", replace={helpers.PROJECT_A: OTHER})
        self.stage_claude("claude_basic.jsonl", cwd=OTHER, replace={helpers.PROJECT_A: OTHER})
        project_access.set_access(self.home / "config.toml", "full")
        with mock.patch("cos_memory.config.subprocess.run", return_value=NO_GIT):
            self.ok("discover")
        rows = {r["session_id"]: r["project_id"] for r in self.q("SELECT session_id, project_id FROM sessions")}
        self.assertEqual(len(rows), 2)
        old = next(iter(rows.values()))
        self.assertEqual(set(rows.values()), {old})
        s1, s2 = sorted(rows)
        conn = self.db()
        self.addCleanup(conn.close)
        for did, sid in (("d1", s1), ("d2", s2)):
            conn.execute("INSERT INTO digests VALUES (?,?,?,'e1','e2',1.0,'[]','{}','p','t')", (did, sid, old))
        conn.execute("INSERT INTO review_jobs(job_id,idempotency_key,digest_id,tier,priority,state,created_at,updated_at)"
                     " VALUES (1,'k1','d1','review',0,'completed','t','t'),(2,'k2','d2','review',0,'completed','t','t')")
        for pid, did in (("p1", "d1"), ("p2", "d2")):
            conn.execute("INSERT INTO knowledge_proposals VALUES (?,?,'memory',NULL,NULL,?,'s','文',?,'[]','pending_approval','t')",
                         (pid, int(did[1]), old, json.dumps({"digest_id": did, "evidence_refs": [did]})))
        for mid, did in (("m1", "d1"), ("m2", "d2"), ("m3", None)):
            conn.execute("INSERT INTO memory_entries VALUES (?,1,?,'文','published','t')", (mid, old))
            if did:
                conn.execute("INSERT INTO provenance VALUES (?,1,?,'candidate')", (mid, did))
        conn.execute("UPDATE sessions SET project_id = 'mine' WHERE session_id = ?", (s1,))
        from cos_memory import project_merge
        from cos_memory.config import load_config
        project_merge.absorb_moved(conn, load_config(self.home / "config.toml"), {s1: old}, {s1: "mine"})
        conn.commit()
        scopes = lambda sql: dict(self.q(sql))
        self.assertEqual(scopes("SELECT memory_id, scope FROM memory_entries"), {"m1": "mine", "m2": old, "m3": old})
        self.assertEqual(scopes("SELECT proposal_id, scope FROM knowledge_proposals"), {"p1": "mine", "p2": old})
        self.assertEqual(scopes("SELECT digest_id, project_id FROM digests"), {"d1": "mine", "d2": old})
        # 移した proposal は digest の project と一致するので scope 不一致で rejected にならない
        from cos_memory.normalize.redact import Redactor
        from cos_memory.store import knowledge
        self.assertEqual(knowledge.publish_proposal(conn, "p1", redactor=Redactor(b"test-key")), "approved")
        self.assertEqual(self.scalar("SELECT scope FROM memory_entries WHERE memory_id='p1'"), "mine")

    def test_partial_merge_keeps_global_skill_patch_scope_and_evidence_aligned(self):
        self.init({"mine": ["/work/mine"]})
        self.stage_codex("codex_basic.jsonl", replace={helpers.PROJECT_A: OTHER})
        self.stage_claude("claude_basic.jsonl", cwd=OTHER, replace={helpers.PROJECT_A: OTHER})
        project_access.set_access(self.home / "config.toml", "full")
        with mock.patch("cos_memory.config.subprocess.run", return_value=NO_GIT):
            self.ok("discover")
        rows = {r["session_id"]: r["project_id"] for r in self.q("SELECT session_id, project_id FROM sessions")}
        s1, s2 = sorted(rows)
        old = rows[s1]
        conn = self.db()
        self.addCleanup(conn.close)
        for did, sid in (("d1", s1), ("d2", s2)):
            conn.execute("INSERT INTO digests VALUES (?,?,?,'e1','e2',1.0,'[]','{}','p','t')", (did, sid, old))
        conn.execute("INSERT INTO skills(skill_id,name,scope) VALUES ('shared-skill','Shared','global')")
        conn.execute("INSERT INTO skill_versions VALUES ('shared-skill',1,'old','hash','published','t')")
        conn.execute("INSERT INTO knowledge_proposals VALUES ('patch',1,'skill_patch','shared-skill',1,?,'Shared','updated',?,'[]','draft','t')",
                     (old, json.dumps({"digest_id": "d1", "evidence_refs": ["d1"]})))
        conn.execute("UPDATE sessions SET project_id = 'mine' WHERE session_id = ?", (s1,))
        from cos_memory import project_merge
        from cos_memory.config import load_config
        project_merge.absorb_moved(conn, load_config(self.home / "config.toml"), {s1: old}, {s1: "mine"})
        conn.commit()
        self.assertEqual(self.scalar("SELECT project_id FROM digests WHERE digest_id='d1'"), "mine")
        self.assertEqual(self.scalar("SELECT project_id FROM digests WHERE digest_id='d2'"), old)
        self.assertEqual(self.scalar("SELECT scope FROM skills WHERE skill_id='shared-skill'"), "global")
        self.assertEqual(self.scalar("SELECT scope FROM knowledge_proposals WHERE proposal_id='patch'"), "global")
        from cos_memory.normalize.redact import Redactor
        from cos_memory.store.knowledge import publish_proposal
        eligibility_calls = []
        def eligible(**kwargs):
            eligibility_calls.append(kwargs)
            return True
        self.assertEqual(publish_proposal(conn, "patch", redactor=Redactor(b"test-key"),
                                          shared_eligibility=eligible), "approved")
        self.assertEqual(eligibility_calls[0]["project_id"], "mine")
        self.assertEqual(self.scalar("SELECT scope FROM skills WHERE skill_id='shared-skill'"), "global")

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
