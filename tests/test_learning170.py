"""Personalization convergence, status privacy and compatibility."""
from pathlib import Path
import runpy
import sqlite3
import tempfile
import unittest

P = runpy.run_path(str(Path(__file__).resolve().parents[1]/"plugins/context-notifier/hooks/personal.py"))


class LearningTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name)
        self.db = sqlite3.connect(self.data/"notifications.sqlite3")
        self.addCleanup(self.db.close)
        P["schema"](self.db)
        self.db.executescript("""
            INSERT INTO personal_state VALUES(1,1);
            CREATE TABLE advice_context(session,reason,level);
            INSERT INTO advice_context VALUES('s','check',1);
        """)

    def add(self,n,model="Sol",effort="Medium",task="검증",project="p"):
        self.db.executemany("INSERT INTO personal_use VALUES(hex(randomblob(16)),?,?,?,?,0)",
                            [(project,task,model,effort)]*n)

    def choice(self,base="Sol High",bounds=(1,0,2,0,2)):
        P["capture"](self.db,"s","p")
        self.db.commit()
        return P["profile"](self.db,"s",base,bounds)

    def test_recent_weight_and_repeated_misses(self):
        self.add(12,effort="High")
        self.add(4)
        self.assertEqual(self.choice()[0],"Sol High")
        self.add(1)
        choice,info = self.choice()
        self.assertEqual(choice,"Sol Medium")
        self.assertIn("4배",info["personalEvidence"])
        self.assertEqual(info["personalConfidenceCap"],"보통")
        self.db.execute("UPDATE personal_use SET matched=1")
        self.assertEqual(self.choice()[0],"Sol High")

    def test_model_only_on_same_effort_and_same_task(self):
        self.add(8,model="Astra",task="개발")
        self.add(1,model="Astra")
        self.assertEqual(self.choice("Sol Medium")[0],"Sol Medium")
        self.add(7,model="Astra")
        self.assertEqual(self.choice("Sol Medium")[0],"Astra Medium")
        self.assertEqual(self.choice("Terra Medium")[0],"Terra Medium")
        self.assertEqual(self.choice("Sol Medium",(1,0,1,0,2))[0],"Sol Medium")
        self.assertEqual(self.choice("Sol Medium",(0,0,2,0,2))[0],"Sol Medium")
        self.assertEqual(self.choice("Sol High")[0],"Sol High")
        self.db.execute("INSERT INTO personal_rules VALUES('p','검증',1)")
        self.assertEqual(self.choice("Sol Medium")[0],"Sol Medium")

    def test_feedback_change_and_conflict(self):
        self.assertEqual(P["feedback"]([1,1,-1,-1,-1]),1)
        self.assertEqual(P["feedback"]([-1,1,1,1,1]),0)
        self.assertEqual(P["feedback"]([0,0,-1,-1,-1]),0)
        self.assertEqual(P["feedback"]([-1]),0)

    def test_exclusion_prevents_learning_and_sparse_leakage(self):
        self.add(8)
        _,info = self.choice()
        token = info["personalToken"]
        def act(op,value):
            return P["change"](self.data,dict(op=op,sid="s",token=token,value=value))
        self.assertTrue(act("exclude",1)["saved"])
        choice,now = P["profile"](self.db,"s","Sol High",(1,0,2,0,2))
        self.assertEqual(choice,"Sol High")
        self.assertEqual(now["personalToken"],token)
        self.assertTrue(now["personalExcluded"])
        self.assertIn("error",act("vote",1))
        self.assertFalse(P["excluded"](self.db,"other","검증"))
        with self.db:
            P["record"](self.db,dict(now,requestModel="Sol",requestEffort="High",advice=choice))
            self.assertEqual(self.db.execute("SELECT count(*) FROM personal_use").fetchone()[0],8)
            self.add(1,task="설명")
            self.assertIsNone(P["pattern"](self.db,"p","설명"))
        self.assertTrue(act("exclude",0)["saved"])
        self.assertEqual(self.choice()[0],"Sol Medium")
        token = self.choice()[1]["personalToken"]
        self.assertTrue(act("exclude",1)["saved"])
        self.assertTrue(act("reset",0)["saved"])
        self.assertFalse(P["excluded"](self.db,"p","검증"))

    def test_old_schema_can_still_capture_and_predict(self):
        self.db.executescript("DROP TABLE personal_excluded; DROP TABLE personal_signal;")
        self.add(8)
        self.assertEqual(self.choice()[0],"Sol Medium")
