import sqlite3
import unittest

from cos_memory.cli import build_parser
from cos_memory.conversation import tree
from cos_memory.conversation.claude_sessions import conversation_id
from cos_memory.conversation.index import render_index
from cos_memory.conversation.schema import create_tables
from cos_memory.conversation.search import search_tree
from cos_memory.conversation.view import refresh_view, latest_view


class ConversationPartitionTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        create_tables(self.db)
        for cid in ("main", "cos-orchestrator:global", "cos-orchestrator:project:alpha"):
            self.db.execute("INSERT INTO ct_conversations VALUES (?, 'now')", (cid,))

    def tearDown(self):
        self.db.close()

    def add_leaf(self, cid, seq, text):
        self.db.execute("INSERT INTO ct_items (conv_id,seq,source_key,session_id,message_uid,part,role,occurred_at,appended_at,content_hash,byte_len) VALUES (?,?,?,?,'u','body','user','t','t','h',1)",
                        (cid, seq, "source:" + cid, "session:" + cid))
        tree.add_leaf(self.db, seq, kind="verbatim", line=text, reason=None, limit=512, now="now",
                      stats=tree.TreeStats(), conv_id=cid)

    def test_two_tab_views_search_and_indexes_are_isolated_and_main_is_unchanged(self):
        self.add_leaf("main", 0, "old legacy record")
        self.add_leaf("cos-orchestrator:global", 0, "global decision")
        self.add_leaf("cos-orchestrator:project:alpha", 0, "alpha procedure")
        main_before = self.db.execute("SELECT line FROM ct_nodes WHERE conv_id='main'").fetchall()
        for cid, term in (("cos-orchestrator:global", "global"), ("cos-orchestrator:project:alpha", "alpha")):
            self.assertEqual(len(search_tree(self.db, term, conv_id=cid)), 1)
            self.assertEqual(search_tree(self.db, "legacy", conv_id=cid), [])
            refresh_view(self.db, conv_id=cid)
            self.assertIn(term, latest_view(self.db, cid)["body"])
            self.assertIn(cid, render_index(self.db, conv_id=cid))
        self.assertEqual(self.db.execute("SELECT line FROM ct_nodes WHERE conv_id='main'").fetchall(), main_before)
        self.assertEqual(search_tree(self.db, "legacy"), [(1, 0, 0, "old legacy record")])

    def test_new_title_mapping_is_strict_and_legacy_titles_remain_main(self):
        self.assertEqual(conversation_id("COS Orchestrator | 全体"), "cos-orchestrator:global")
        self.assertEqual(conversation_id("COS Orchestrator | alpha-1"), "cos-orchestrator:project:alpha-1")
        self.assertEqual(conversation_id("COS Orchestrator | Claude Code"), "main")
        self.assertEqual(conversation_id(None), "main")

    def test_cli_conversation_flag_is_optional_for_legacy_commands(self):
        parser = build_parser()
        self.assertEqual(parser.parse_args(["ct", "search", "query"]).conversation, "main")
        self.assertEqual(parser.parse_args(["ct", "search", "query", "--conversation", "cos-orchestrator:global"]).conversation,
                         "cos-orchestrator:global")


if __name__ == "__main__":
    unittest.main()
