"""CT-DD-04 view regressions."""
import unittest

from test_ct_ingest import CtCase, add_msg


class View(CtCase):
    def test_cli_refresh_view_index_and_expand_in_isolated_home(self):
        self.default_projects = {"proj-a": ["/x"]}
        add_msg(self.h, "u1", "user", "proj-a CLI fixture", ts=1)
        self.ready_ct()
        self.ok("ct", "ingest")
        self.ok("ct", "view", "--refresh")
        view = self.ok("ct", "view")
        self.assertIn("proj-a CLI fixture", view)
        self.ok("ct", "index", "--write")
        index_path = self.home / "conversation" / "index.md"
        self.assertTrue(index_path.is_file())
        self.assertIn("proj-a CLI fixture", index_path.read_text())
        expanded = self.ok("ct", "expand", "--project", "proj-a", "--id", "0", "--size", "1")
        self.assertIn("元の発言:\nproj-a CLI fixture", expanded)
    def test_due_and_validation_contract(self):
        from cos_memory.conversation.view import due, validate_entries
        self.assertEqual(due(8, 1, 0), 5 / 2)
        self.assertTrue(validate_entries([(0, 0), (0, 1), (1, 1)], 4))
        self.assertFalse(validate_entries([(0, 1), (2, 1)], 3))

    def test_refresh_extends_saved_view_incrementally(self):
        import sqlite3
        from cos_memory.conversation.schema import create_tables
        from cos_memory.conversation.view import refresh_view, latest_view
        c = sqlite3.connect(':memory:'); c.row_factory = sqlite3.Row
        create_tables(c); c.execute("INSERT INTO ct_conversations VALUES('main','now')")
        for i in range(2):
            c.execute("INSERT INTO ct_items VALUES('main',?,?,?,?,?,?,?,?,?,?,0)", (i,'s','x',str(i),'body','user','t','t','h',1))
            c.execute("INSERT INTO ct_nodes(conv_id,level,idx,kind,line,line_bytes,created_at) VALUES('main',0,?,'verbatim',?,1,'now')", (i,str(i)))
        refresh_view(c)
        c.execute("INSERT INTO ct_items VALUES('main',?,?,?,?,?,?,?,?,?,?,0)", (2,'s','x','2','body','user','t','t','h',1))
        c.execute("INSERT INTO ct_nodes(conv_id,level,idx,kind,line,line_bytes,created_at) VALUES('main',0,2,'verbatim','2',1,'now')")
        entries, _ = refresh_view(c)
        self.assertEqual(entries, [(0,0),(0,1),(0,2)])
        self.assertTrue(latest_view(c)['body'].endswith('2:1 未判定 2'))

    def test_refresh_savepoint_rolls_back_partial_view(self):
        import sqlite3
        from cos_memory.conversation.schema import create_tables
        from cos_memory.conversation.view import refresh_view
        c = sqlite3.connect(':memory:'); c.row_factory = sqlite3.Row
        create_tables(c); c.execute("INSERT INTO ct_conversations VALUES('main','now')")
        c.execute("INSERT INTO ct_items VALUES('main',0,'s','x','0','body','user','t','t','h',1,0)")
        c.execute("CREATE TRIGGER reject_view_entry BEFORE INSERT ON ct_view_entries BEGIN SELECT RAISE(ABORT,'forced'); END")
        with self.assertRaises(sqlite3.IntegrityError): refresh_view(c)
        self.assertEqual(c.execute('SELECT COUNT(*) FROM ct_views').fetchone()[0], 0)
        self.assertEqual(c.execute('SELECT COUNT(*) FROM ct_view_entries').fetchone()[0], 0)

    def test_view_budget_counts_interline_newline_and_reaches_target(self):
        import sqlite3
        from cos_memory.conversation.schema import create_tables
        from cos_memory.conversation.view import refresh_view, latest_view
        c = sqlite3.connect(':memory:'); c.row_factory = sqlite3.Row
        create_tables(c); c.execute("INSERT INTO ct_conversations VALUES('main','now')")
        for i, line in enumerate(('aa','bb')):
            c.execute("INSERT INTO ct_items VALUES('main',?,?,?,?,?,?,?,?,?,?,0)", (i,'s','x',str(i),'body','user','t','t','h',1))
            c.execute("INSERT INTO ct_nodes(conv_id,level,idx,kind,line,line_bytes,created_at) VALUES('main',0,?,'verbatim',?,2,'now')", (i,line))
        c.execute("INSERT INTO ct_nodes(conv_id,level,idx,kind,line,line_bytes,created_at) VALUES('main',1,0,'concat','aa bb',5,'now')")
        for level, idx in ((0,0),(0,1),(1,0)):
            c.execute("INSERT INTO ct_projects VALUES('main',?,?, 'v1','none')", (level,idx))
        entries, warning = refresh_view(c, limit_bytes=128, target_bytes=64)
        self.assertFalse(warning)
        self.assertEqual(entries, [(0,0),(0,1)])
        self.assertNotIn("1:2 aa bb", latest_view(c)['body'])
        self.assertIn("0:1 aa", latest_view(c)['body'])
        self.assertIn("1:1 bb", latest_view(c)['body'])

    def test_concat_chain_transparency_warns_when_expanded_output_cannot_fit(self):
        import sqlite3
        from cos_memory.conversation.schema import create_tables
        from cos_memory.conversation.view import refresh_view, latest_view
        c = sqlite3.connect(':memory:'); c.row_factory = sqlite3.Row
        create_tables(c); c.execute("INSERT INTO ct_conversations VALUES('main','now')")
        for i in range(4):
            c.execute("INSERT INTO ct_items VALUES('main',?,?,?,?,?,?,?,?,?,?,0)", (i,'s','x',str(i),'body','user','t','t','h',1))
            c.execute("INSERT INTO ct_nodes(conv_id,level,idx,kind,line,line_bytes,created_at) VALUES('main',0,?,'verbatim','x',1,'now')", (i,))
        for level, idx, line in ((1,0,'x x'),(1,1,'x x'),(2,0,'x x x x')):
            c.execute("INSERT INTO ct_nodes(conv_id,level,idx,kind,line,line_bytes,created_at) VALUES('main',?,?,'concat',?,?, 'now')", (level,idx,line,len(line)))
        entries, warning = refresh_view(c, limit_bytes=1, target_bytes=0)
        self.assertTrue(warning)
        self.assertEqual(entries, [(0,0),(0,1),(0,2),(0,3)])
        self.assertGreater(len(latest_view(c)['body'].encode()), 1)
        self.assertNotIn('concat', latest_view(c)['body'])

    def test_view_shrinks_rendered_size_using_nonconcat_parent(self):
        import sqlite3
        from cos_memory.conversation.schema import create_tables
        from cos_memory.conversation.view import refresh_view, latest_view
        c = sqlite3.connect(':memory:'); c.row_factory = sqlite3.Row
        create_tables(c); c.execute("INSERT INTO ct_conversations VALUES('main','now')")
        for i in range(4):
            line = chr(ord('a') + i) * 80
            c.execute("INSERT INTO ct_items VALUES('main',?,?,?,?,?,?,?,?,?,?,0)", (i,'s','x',str(i),'body','user','t','t','h',1))
            c.execute("INSERT INTO ct_nodes(conv_id,level,idx,kind,line,line_bytes,created_at) VALUES('main',0,?,'verbatim',?,?, 'now')", (i,line,len(line)))
        c.execute("INSERT INTO ct_nodes(conv_id,level,idx,kind,line,line_bytes,created_at) VALUES('main',1,0,'concat','a b',3,'now')")
        c.execute("INSERT INTO ct_nodes(conv_id,level,idx,kind,line,line_bytes,created_at) VALUES('main',1,1,'summary','要約',6,'now')")
        entries, warning = refresh_view(c, limit_bytes=220, target_bytes=0)
        self.assertFalse(warning)
        self.assertEqual(entries, [(0,0),(0,1),(1,1)])
        self.assertLessEqual(len(latest_view(c)['body'].encode()), 220)
        self.assertNotIn('1:2 a b', latest_view(c)['body'])

    def test_refresh_save_load_and_pending_parent_limit(self):
        from cos_memory.conversation.view import refresh_view, latest_view
        import sqlite3
        c = sqlite3.connect(':memory:'); c.row_factory = sqlite3.Row
        from cos_memory.conversation.schema import create_tables
        create_tables(c)
        c.execute("INSERT INTO ct_conversations VALUES('main','now')")
        for i in range(4): c.execute("INSERT INTO ct_items VALUES('main',?,?,?,?,?,?,?,?,?,?,0)",(i,'s','x',str(i),'body','user','t','t','h',1))
        entries, warning = refresh_view(c, limit_bytes=1, target_bytes=0)
        self.assertTrue(warning)
        self.assertEqual(latest_view(c)['entries'], entries)


if __name__ == '__main__': unittest.main()
