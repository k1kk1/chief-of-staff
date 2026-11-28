import sqlite3
import unittest
from helpers import CompanionCase
from cos_memory.conversation.search import search_knowledge, terms

class SearchTests(unittest.TestCase):
    def test_nfkc_terms(self):
        self.assertEqual(terms('ＡＢＣ 方法'), ['abc', '方法'])

    def test_knowledge_status_project_and_rank(self):
        db=sqlite3.connect(':memory:'); db.row_factory=sqlite3.Row
        db.executescript("""
        CREATE TABLE memory_entries(memory_id,version,scope,statement,status);
        CREATE TABLE knowledge_origins(knowledge_id,version,origin);
        CREATE TABLE skills(skill_id,scope,name);
        CREATE TABLE skill_versions(skill_id,version,content,status);
        INSERT INTO memory_entries VALUES('published',1,'p','設定 方法 設定','published');
        INSERT INTO memory_entries VALUES('revoked',1,'p','設定 方法','revoked');
        INSERT INTO knowledge_origins VALUES('published',1,'manual');
        """)
        results=search_knowledge(db,'設定 方法',project='p')
        self.assertEqual(len(results),1)
        self.assertEqual(results[0][1]['id'],'published')
        self.assertEqual(results[0][2],['設定','方法'])
        self.assertEqual(search_knowledge(db,'設定',project='other'),[])

    def test_knowledge_search_rank_and_limit_across_candidates(self):
        db=sqlite3.connect(':memory:'); db.row_factory=sqlite3.Row
        db.executescript("""
        CREATE TABLE memory_entries(memory_id,version,scope,statement,status);
        CREATE TABLE knowledge_origins(knowledge_id,version,origin);
        CREATE TABLE skills(skill_id,scope,name);
        CREATE TABLE skill_versions(skill_id,version,content,status);
        INSERT INTO memory_entries VALUES('one',1,'p','設定','published');
        INSERT INTO memory_entries VALUES('two',1,'p','設定 方法','published');
        INSERT INTO memory_entries VALUES('three',1,'p','設定 方法 手順','published');
        INSERT INTO memory_entries VALUES('four',1,'p','設定 方法','published');
        """)

        results=search_knowledge(db,'設定 方法 手順',project='p',limit=3)
        self.assertEqual([(item[1]['id'],item[0],item[2]) for item in results],[
            ('three',3,['設定','方法','手順']),
            ('four',2,['設定','方法']),
            ('two',2,['設定','方法']),
        ])
        self.assertEqual(len(search_knowledge(db,'設定 方法 手順',project='p',limit=2)),2)


class SearchCliTests(CompanionCase):
    def setUp(self):
        super().setUp()
        self.init()
        conn=self.db()
        conn.execute("INSERT INTO ct_conversations VALUES ('main','now')")
        conn.executemany("INSERT INTO ct_nodes (conv_id,level,idx,kind,line,line_bytes,created_at) VALUES ('main',?,?, 'verbatim',?,?, 'now')",[
            (0,0,'昨日の作業青い記録',24),(0,1,'設定方法青い記録',20),(0,2,'青い一般会話',20),(0,3,'青い別記録',20),
            (0,4,'やり方 局所語',20),(0,5,'先日 独特語',20),(1,0,'青い混在親の設定方法',30)])
        conn.executemany("INSERT INTO ct_projects VALUES ('main',?,?, 'v1',?)",[(0,0,'set'),(0,1,'set'),(0,2,'unknown'),(0,3,'none'),(0,4,'set'),(0,5,'set'),(1,0,'set')])
        conn.executemany("INSERT INTO ct_project_members VALUES ('main',?,?, 'v1',?)",[(0,0,'p'),(0,1,'q'),(0,4,'p'),(0,5,'p'),(1,0,'p'),(1,0,'q')])
        conn.execute("INSERT INTO memory_entries VALUES ('k-p',1,'p','昨日 設定 方法 手順 青い 先日 独特語 いつ 知識専用','published','now')")
        conn.execute("INSERT INTO knowledge_origins (knowledge_id,version,origin,author,created_at) VALUES ('k-p',1,'manual','owner','now')")
        conn.commit(); conn.close()

    def test_cli_search_project_mixed_unknown_and_none(self):
        code,out,err=self.cli('ct','search','青い','--project','p')
        self.assertEqual(code,0,err)
        self.assertIn('0:1',out)
        self.assertIn('2:1',out)       # unknown is retained
        self.assertNotIn('1:1',out)    # nonmatching project leaf
        self.assertNotIn('3:1',out)    # none is pruned
        self.assertNotIn('0:2',out)    # mixed parent descends rather than appears

    def test_cli_search_ranking_and_limit(self):
        code,out,err=self.cli('ct','search','青い 記録','--limit','1')
        self.assertEqual(code,0,err)
        self.assertEqual(sum(' score=' in line for line in out.splitlines()),1)
        self.assertIn('score=2',out)

    def test_ct_ask_fallback_both_directions_and_nonempty_primary(self):
        code,out,err=self.cli('ct','ask','いつ 知識専用')
        self.assertEqual(code,0,err); self.assertTrue(out.startswith('route=tree'))
        self.assertIn('知識:',out) # tree empty; published knowledge fallback found
        self.assertIn('searched=tree,knowledge',out.splitlines()[0])
        code,out,err=self.cli('ct','ask','やり方 局所語')
        self.assertEqual(code,0,err); self.assertTrue(out.startswith('route=knowledge'))
        self.assertIn('会話木:',out)  # knowledge empty, tree fallback found
        self.assertIn('searched=knowledge,tree',out.splitlines()[0])
        code,out,err=self.cli('ct','ask','方法')
        self.assertEqual(code,0,err); self.assertIn('route=knowledge',out)
        self.assertNotIn('会話木:',out) # nonempty primary suppresses fallback

    def test_verify_searches_both_and_header_is_first(self):
        code,out,err=self.cli('ct','ask','今も正しい 設定')
        self.assertEqual(code,0,err)
        self.assertTrue(out.startswith('route=verify rule=v1'))
        self.assertIn('searched=tree,knowledge',out.splitlines()[0])
        self.assertIn('会話木:',out); self.assertIn('知識:',out)
        self.assertIn('verify knowledge: k-p v1 status=published',out)

    def test_cli_search_and_ask_use_temporary_home_database(self):
        code,out,err=self.cli('ct','search','昨日の作業')
        self.assertEqual(code,0,err); self.assertIn('0:1',out)
        code,out,err=self.cli('ct','ask','昨日の作業')
        self.assertEqual(code,0,err); self.assertIn('route=tree',out); self.assertIn('会話木:',out)
        code,out,err=self.cli('ct','ask','未知の不存在語')
        self.assertEqual(code,0,err); self.assertIn('searched=tree,knowledge',out.splitlines()[0]); self.assertIn('結果なし',out)
