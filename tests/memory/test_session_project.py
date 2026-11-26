"""test_session_project（DD-05）：最初に解決できた cwd で sessions.project_id・cwd が確定し以後変わらない。

解決前の cwd のレコードも取り込まれ safe_payload.cwd が残る /p と /p-x は一致しない
projects を直して再評価すると unresolved_project が resolved_at つきで解消する。
"""

import unittest

import helpers
from helpers import PROJECT_A, PROJECT_B, synth

HOME = "/home/user"


class FirstResolvedCwdTest(helpers.CompanionCase):
    def setUp(self):
        super().setUp()
        self.init({"proj-a": [PROJECT_A], "proj-b": [PROJECT_B]})
        self.path = self.stage_claude("claude_cwd_change.jsonl", cwd=HOME)

    def cwds(self):
        return [p["cwd"] for p in self.payloads("user_message")]

    def test_project_is_decided_by_the_first_cwd_that_resolves(self):
        self.ok("discover")
        session = self.q("SELECT * FROM sessions")[0]
        self.assertEqual(session["project_id"], "proj-a")      # ホーム → project A → project B の最初に解決した A
        self.assertEqual(session["cwd"], PROJECT_A)            # project の確定に使った cwd

    def test_events_before_the_first_resolved_cwd_are_ingested_with_their_cwd(self):
        self.ok("run")
        self.assertEqual(self.cwds(), [HOME, PROJECT_A, PROJECT_B])      # ホームのレコードも取り込まれる
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM events WHERE session_id = (SELECT session_id FROM sessions)"),
                         self.scalar("SELECT COUNT(*) FROM events"))

    def test_the_project_never_changes_afterwards(self):
        self.ok("run")
        more = synth.ClaudeLog("cwdchange-more", cwd=PROJECT_B, session=synth.fake_uuid("claude:cwdchange"))
        more.human("まだ project B にいます")
        with open(self.path, "ab") as fh:
            fh.write(more.bytes())
        for _ in range(2):
            self.ok("run")
        session = self.q("SELECT * FROM sessions")[0]
        self.assertEqual((session["project_id"], session["cwd"]), ("proj-a", PROJECT_A))
        self.assertEqual(self.cwds()[-1], PROJECT_B)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM sessions"), 1)

    def test_changing_the_config_does_not_move_an_existing_session(self):
        self.ok("run")
        self.write_config({"proj-a": [PROJECT_A], "proj-b": [PROJECT_B], "proj-home": [HOME]})   # ホームも許可
        self.ok("run")
        session = self.q("SELECT * FROM sessions")[0]
        self.assertEqual((session["project_id"], session["cwd"]), ("proj-a", PROJECT_A))

    def test_with_only_project_b_the_first_resolvable_cwd_is_b(self):
        self.write_config({"proj-b": [PROJECT_B]})
        self.ok("discover")
        session = self.q("SELECT * FROM sessions")[0]
        self.assertEqual((session["project_id"], session["cwd"]), ("proj-b", PROJECT_B))

    def test_a_home_directory_start_is_the_first_cwd_when_the_home_is_allowed(self):
        self.write_config({"proj-home": [HOME]})
        self.ok("discover")
        session = self.q("SELECT * FROM sessions")[0]
        self.assertEqual((session["project_id"], session["cwd"]), ("proj-home", HOME))

    def test_session_cwd_equals_the_cwd_stored_in_the_first_matching_event(self):
        self.ok("run")
        session_cwd = self.q("SELECT cwd FROM sessions")[0][0]
        first_match = next(c for c in self.cwds() if c.startswith(PROJECT_A))
        self.assertEqual(session_cwd, first_match)


class SiblingDirectoryTest(helpers.CompanionCase):
    def test_p_and_p_x_do_not_match(self):
        self.init({"p": ["/p"]})
        self.stage_claude("claude_basic.jsonl", replace={PROJECT_A: "/p-x"})
        self.ok("run")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM sessions"), 0)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM events"), 0)
        self.assertEqual(self.q("SELECT reason FROM quarantine")[0][0], "unresolved_project")

    def test_subdirectories_of_p_match_and_trailing_slash_in_the_log_is_normalized(self):
        self.init({"p": ["/p/"]})
        self.stage_claude("claude_basic.jsonl", replace={PROJECT_A: "/p/sub/"})
        self.ok("run")
        self.assertEqual(self.q("SELECT project_id, cwd FROM sessions")[0][:], ("p", "/p/sub"))

    def test_nearest_project_wins_for_nested_paths(self):
        self.init({"outer": ["/work"], "inner": ["/work/inner"]})
        self.stage_claude("claude_basic.jsonl", replace={PROJECT_A: "/work/inner/deep"})
        self.ok("discover")
        self.assertEqual(self.q("SELECT project_id FROM sessions")[0][0], "inner")


class ReevaluationAfterFixingProjectsTest(helpers.CompanionCase):
    def test_unresolved_project_is_resolved_with_resolved_at_after_fixing_projects(self):
        self.init({"other": ["/somewhere/else"]})
        path = self.stage_claude("claude_cwd_change.jsonl", cwd=HOME)
        self.ok("run")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM sessions"), 0)
        q = self.q("SELECT * FROM quarantine")[0]
        self.assertEqual((q["reason"], q["resolved_at"]), ("unresolved_project", None))
        self.assertIn("隔離中のソース（unresolved_project）: 1", self.ok("status"))

        self.write_config({"other": ["/somewhere/else"], "fixed": [PROJECT_B]})                 # projects を直す
        self.ok("run")
        q = self.q("SELECT * FROM quarantine")[0]
        self.assertIsNotNone(q["resolved_at"])                                                    # resolved_at つきで解消
        session = self.q("SELECT * FROM sessions")[0]
        self.assertEqual((session["project_id"], session["cwd"]), ("fixed", PROJECT_B))          # 最初に解決できた cwd
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM events WHERE kind = 'user_message'"), 3)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM quarantine"), 1)                       # 行は残り 未解消に戻らない
        self.assertIn("隔離中のソース（unresolved_project）: 0", self.ok("status"))
        self.assertIn("隔離（未解消）: 0", self.ok("status"))
        self.assertGreater(path.stat().st_size, 0)

    def test_replay_also_resolves_an_unresolved_source(self):
        self.init({"other": ["/somewhere/else"]})
        self.stage_claude("claude_cwd_change.jsonl", cwd=HOME)
        self.ok("run")
        source_id = self.q("SELECT source_id FROM log_sources")[0][0]
        self.write_config({"fixed": [PROJECT_A]})
        out = self.ok("replay", "--source", source_id)
        self.assertIn("sources_resolved=1", out)
        self.assertEqual(self.q("SELECT availability FROM log_sources")[0][0], "active")
        self.assertIsNotNone(self.q("SELECT resolved_at FROM quarantine")[0][0])
        self.ok("ingest")
        self.assertGreater(self.scalar("SELECT COUNT(*) FROM events"), 0)


if __name__ == "__main__":
    unittest.main()
