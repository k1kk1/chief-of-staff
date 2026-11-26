import unittest
from ai_companion.learn import tokens_used_today

class BudgetTests(unittest.TestCase):
    def test_conversation_tokens_are_shared_with_learn(self):
        class Conn:
            def execute(self, *args):
                self.sql=args[0]
                return type('R',(),{'fetchone':lambda s:(37,)})()
        conn=Conn()
        self.assertEqual(tokens_used_today(conn,'UTC'),37)
        self.assertIn("'ct_summary'",conn.sql)

if __name__=='__main__': unittest.main()
