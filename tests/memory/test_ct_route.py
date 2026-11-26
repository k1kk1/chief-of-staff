import sqlite3
import unittest
from cos_memory.conversation.search import route, search_tree

class RouteTests(unittest.TestCase):
    def test_rule_v1_table(self):
        cases = (
            ('今も有効な設定方法は？', 'verify', '今も'),
            ('まだ有効な手順は？', 'verify', 'まだ有効'),
            ('最新か確認して', 'verify', '最新か'),
            ('古くなっていないか', 'verify', '古くなって'),
            ('今でも正しい方法？', 'verify', '今でも正しい'),
            ('設定のやり方を教えて', 'knowledge', 'やり方'),
            ('昨日の設定方法は？', 'tree', '昨日'),
            ('この話はどうだった？', 'tree', None),
        )
        for query, decision, cue in cases:
            with self.subTest(query=query):
                self.assertEqual(route(query), (decision, cue))

    def test_tree_search_and_project(self):
        db=sqlite3.connect(':memory:'); db.row_factory=sqlite3.Row
        db.executescript("CREATE TABLE ct_nodes(conv_id,level,idx,kind,line); CREATE TABLE ct_projects(conv_id,level,idx,rule_version,state); CREATE TABLE ct_project_members(conv_id,level,idx,rule_version,project_id);")
        db.execute("INSERT INTO ct_nodes VALUES('main',0,3,'verbatim','青い会話の記録')")
        self.assertEqual(search_tree(db,'青い会話')[0][2],3)
        db.execute("INSERT INTO ct_projects VALUES('main',0,3,'v1','none')")
        self.assertEqual(search_tree(db,'青い会話',project='p'),[])

    def test_search_skips_concat_and_returns_matching_descendants(self):
        db=sqlite3.connect(':memory:'); db.row_factory=sqlite3.Row
        db.executescript("CREATE TABLE ct_nodes(conv_id,level,idx,kind,line); CREATE TABLE ct_projects(conv_id,level,idx,rule_version,state); CREATE TABLE ct_project_members(conv_id,level,idx,rule_version,project_id);")
        db.executemany("INSERT INTO ct_nodes VALUES('main',?,?,?,?)", [(1,0,'concat','青い会話 赤い会話'), (0,0,'verbatim','青い会話'), (0,1,'verbatim','赤い会話'), (0,2,'summary','青い会話の要約')])
        result=search_tree(db,'青い会話')
        self.assertEqual([(r[1],r[2],r[3]) for r in result], [(0,0,'青い会話'), (0,2,'青い会話の要約')])
