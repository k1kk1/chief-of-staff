"""CT-DD-07 index file contract."""
import unittest

class Index(unittest.TestCase):
    def test_render_respects_total_byte_budget_and_rejects_fixed_overflow(self):
        import sqlite3
        from ai_companion.conversation.index import render_index
        from ai_companion.conversation.schema import create_tables
        c=sqlite3.connect(':memory:'); c.row_factory=sqlite3.Row
        create_tables(c); c.execute("INSERT INTO ct_conversations VALUES('main','now')")
        c.execute("INSERT INTO ct_items VALUES('main',0,'s','x','0','body','user','t','t','h',20,0)")
        c.execute("INSERT INTO ct_nodes(conv_id,level,idx,kind,line,line_bytes,created_at) VALUES('main',0,0,'verbatim',?,?,'now')", ('x'*20,20))
        text=render_index(c,max_bytes=240,recent=8)
        self.assertLessEqual(len(text.encode('utf-8')),240)
        self.assertNotIn('x'*20,text)  # oversized recent line is dropped, not truncated
        with self.assertRaisesRegex(ValueError,'fixed header'):
            render_index(c,max_bytes=1)

    def test_atomic_private_write_and_render(self):
        import os, tempfile, sqlite3
        from pathlib import Path
        from ai_companion.conversation.index import render_index, write_index
        c=sqlite3.connect(':memory:'); c.row_factory=sqlite3.Row
        from ai_companion.conversation.schema import create_tables
        create_tables(c)
        c.execute("INSERT INTO ct_conversations VALUES('main','now')")
        text=render_index(c, max_bytes=4096)
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'index.md'; write_index(p,text)
            self.assertEqual(p.read_text(),text)
            self.assertEqual(os.stat(p).st_mode & 0o777,0o600)
            self.assertNotIn('view body',text)

if __name__ == '__main__': unittest.main()
