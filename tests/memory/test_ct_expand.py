"""ct expand：枝 → 葉 → 元の発言（AIDD-063 受け入れ条件2）。`--project` は対象外。"""

from __future__ import annotations

import unittest
from pathlib import Path

from test_ct_ingest import CtCase, add_msg, terminal


class Expand(CtCase):
    def setUp(self) -> None:
        super().setUp()
        add_msg(self.h, "u1", "user", "最初の依頼です", ts=1)
        add_msg(self.h, "a1", "assistant", "了解しました", ts=2)
        add_msg(self.h, "u2", "user", "長い" * 200, ts=3)                           # 要約が要る葉（未生成）
        add_msg(self.h, "u3", "user", "四つ目", ts=4)
        self.ready_ct()
        self.ok("ct", "ingest")

    def test_leaf_shows_line_and_original(self):                                   # 受け入れ条件2
        out = self.ok("ct", "expand", "--id", "0", "--size", "1")
        self.assertIn("0:1 最初の依頼です", out)
        self.assertIn("種別: user", out)
        self.assertIn("元の発言:\n最初の依頼です", out)

    def test_original_gone_when_db_missing_or_row_deleted(self):
        self.h.execute("DELETE FROM messages WHERE message_uid='u1'")
        self.assertIn("元の発言: 元の発言なし", self.ok("ct", "expand", "--id", "0", "--size", "1"))
        self.h.close()
        self.hdb.unlink()
        out = self.ok("ct", "expand", "--id", "1", "--size", "1")
        self.assertIn("1:1 了解しました", out)                                       # 葉の1行は残る
        self.assertIn("元の発言なし", out)

    def test_changed_original_is_marked_and_matching_version_is_preferred(self):
        self.h.execute("UPDATE messages SET content='書き換わった' WHERE message_uid='u1'")
        out = self.ok("ct", "expand", "--id", "0", "--size", "1")
        self.assertIn("元の発言が変わった", out)
        self.assertIn("書き換わった", out)
        add_msg(self.h, "u1", "user", "最初の依頼です", ts=1)                        # 固定した版が別の行に残っていれば それを使う
        out = self.ok("ct", "expand", "--id", "0", "--size", "1")
        self.assertNotIn("元の発言が変わった", out)
        self.assertIn("元の発言:\n最初の依頼です", out)

    def test_branch_shows_children_and_pending(self):
        out = self.ok("ct", "expand", "--id", "0", "--size", "2")
        self.assertNotIn("0:2 最初の依頼です 了解しました", out)  # concat は段として表示しない
        self.assertIn("0:1 最初の依頼です", out)
        self.assertIn("1:1 了解しました", out)
        out = self.ok("ct", "expand", "--id", "2", "--size", "2")                  # 親は未生成（子の葉も未生成）
        self.assertIn("2:2 未要約", out)
        self.assertIn("  2:1 未要約", out)
        self.assertIn("  3:1 四つ目", out)
        out = self.ok("ct", "expand", "--id", "2", "--size", "1")                  # 未生成の葉は未要約と元の発言
        self.assertIn("2:1 未要約", out)
        self.assertIn("元の発言:\n" + "長い" * 200, out)

    def test_concat_chain_expands_to_multiple_children_and_preserves_size(self):
        # Use four short leaves so both level-1 nodes and their level-2 parent are concat.
        add_msg(self.h, "u4", "user", "五つ目", ts=5)
        add_msg(self.h, "u5", "user", "六つ目", ts=6)
        add_msg(self.h, "u6", "user", "七つ目", ts=7)
        add_msg(self.h, "u7", "user", "八つ目", ts=8)
        self.ok("ct", "ingest")
        conn = self.db()
        for seq, state, projects in ((4, "set", ("proj-a",)), (5, "set", ("proj-b",)),
                                     (6, "unknown", ()), (7, "none", ())):
            conn.execute("INSERT INTO ct_projects VALUES('main',0,?,'zz-v2',?)", (seq, state))
            for project_id in projects:
                conn.execute("INSERT INTO ct_project_members VALUES('main',0,?,'zz-v2',?)", (seq, project_id))
        conn.commit()
        out = self.ok("ct", "expand", "--project", "proj-a", "--id", "4", "--size", "4")
        self.assertNotIn("4:4", out)
        self.assertNotIn("4:2", out)
        self.assertIn("4:1 五つ目", out)
        self.assertIn("6:1 七つ目", out)  # unknown project は残す
        self.assertNotIn("5:1", out)     # 別 project
        self.assertNotIn("7:1", out)     # none

    def _seed_nested_concat_children(self, root_kind=None):
        conn = self.db()
        for seq in range(4, 8):
            conn.execute("INSERT INTO ct_items VALUES('main',?,?,?,?,?,?,?,?,?,?,0)",
                         (seq, 's', 'x', str(seq), 'body', 'user', 't', 't', 'h', 1))
            conn.execute("INSERT INTO ct_nodes(conv_id,level,idx,kind,line,line_bytes,created_at) VALUES('main',0,?,'verbatim',?,1,'now')",
                         (seq, f'L{seq}'))
        for idx in range(1, 4):
            conn.execute("INSERT INTO ct_nodes(conv_id,level,idx,kind,line,line_bytes,created_at) VALUES('main',1,?,'concat',?,5,'now')",
                         (idx, f'c{idx}'))
        for idx in range(2):
            conn.execute("INSERT INTO ct_nodes(conv_id,level,idx,kind,line,line_bytes,created_at) VALUES('main',2,?,'concat',?,5,'now')",
                         (idx, f'C{idx}'))
        if root_kind:
            conn.execute("INSERT INTO ct_nodes(conv_id,level,idx,kind,line,line_bytes,created_at) VALUES('main',3,0,?,?,6,'now')",
                         (root_kind, '要約' if root_kind == 'summary' else '未要約'))
        conn.commit()

    def test_unbuilt_parent_recursively_opens_concat_children_without_originals(self):
        self._seed_nested_concat_children()
        out = self.ok("ct", "expand", "--id", "0", "--size", "8")
        self.assertIn("0:8 未要約", out)
        self.assertNotIn(":4 c", out)
        self.assertNotIn(":2 c", out)
        for seq in range(8):
            text = "最初の依頼です" if seq == 0 else "了解しました" if seq == 1 else "未要約" if seq == 2 else "四つ目" if seq == 3 else f"L{seq}"
            self.assertIn(f"{seq}:1 {text}", out)
        self.assertNotIn("元の発言:", out)

    def test_summary_parent_recursively_opens_multilevel_concat_children(self):
        self._seed_nested_concat_children("summary")
        out = self.ok("ct", "expand", "--id", "0", "--size", "8")
        self.assertIn("0:8 要約", out)
        self.assertNotIn(":4 C", out)
        self.assertNotIn(":2 c", out)
        self.assertEqual(sum(f"{seq}:1 " in out for seq in range(8)), 8)
        self.assertNotIn("元の発言:", out)

    def test_project_filter_uses_latest_rule_and_recurses_mixed_branches(self):
        conn = self.db()
        # Four leaves: leaf 0 matches, leaf 1 is nonmatching, leaf 2 unknown, leaf 3 none.
        for seq, state, members in ((0, "set", ("proj-a",)), (1, "set", ("proj-b",)),
                                    (2, "unknown", ()), (3, "none", ())):
            conn.execute("INSERT INTO ct_projects VALUES('main',0,?,'zz-v2',?)", (seq, state))
            for project_id in members:
                conn.execute("INSERT INTO ct_project_members VALUES('main',0,?,'zz-v2',?)", (seq, project_id))
        # A newer rule version is authoritative; old matching membership must not leak through.
        conn.execute("INSERT INTO ct_projects VALUES('main',0,0,'zz-v3','none')")
        conn.commit()
        out = self.ok("ct", "expand", "--project", "proj-a", "--id", "0", "--size", "4")
        self.assertNotIn("0:1", out)
        self.assertNotIn("3:1", out)
        self.assertIn("2:1", out)  # unknown is retained

    def test_invalid_arguments_exit_2(self):
        for argv in (("--id", "0", "--size", "3"), ("--id", "0", "--size", "0"), ("--id", "1", "--size", "2"),
                     ("--id", "-1", "--size", "1"), ("--id", "4", "--size", "1"), ("--id", "0", "--size", "8"),
                     ("--id", "x", "--size", "1")):
            with self.subTest(argv=argv):
                self.assertEqual(self.cli("ct", "expand", *argv)[0], 2)

    def test_expand_does_not_change_either_database(self):
        before = (self.hdb.read_bytes(), self.db().execute("SELECT COUNT(*) FROM ct_items").fetchone()[0],
                  self.scalar("SELECT COUNT(*) FROM ct_nodes"))
        for size, i in ((1, 0), (2, 0), (1, 2)):
            self.ok("ct", "expand", "--id", str(i), "--size", str(size))
        self.assertEqual(before, (self.hdb.read_bytes(), self.scalar("SELECT COUNT(*) FROM ct_items"), self.scalar("SELECT COUNT(*) FROM ct_nodes")))

    def test_delegate_leaf_shows_task_ref_and_command(self):
        add_msg(self.h, "a2", "assistant", "", ts=5, tool_calls=[terminal("python3 -m cos_orchestrator.pi_delegate --goal 作る --task-id T-9")])
        self.ok("ct", "ingest")
        out = self.ok("ct", "expand", "--id", "4", "--size", "1")
        self.assertIn("種別: delegate", out)
        self.assertIn("参照: task T-9", out)
        self.assertIn("python3 -m cos_orchestrator.pi_delegate --goal 作る --task-id T-9", out)


if __name__ == "__main__":
    unittest.main()
