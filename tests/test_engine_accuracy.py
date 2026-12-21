"""Recommendation accuracy checks using in-memory, synthetic examples only."""
from pathlib import Path
import runpy
import sqlite3
import unittest


HOOKS = Path(__file__).resolve().parents[1]/"plugins/context-notifier/hooks"
PERSONAL = runpy.run_path(str(HOOKS/"personal.py"))
STATS = runpy.run_path(str(HOOKS/"usage_stats.py"))


class CalibrationTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        PERSONAL["schema"](self.db)
        self.db.executescript("""
            INSERT INTO personal_state VALUES(1,1);
            CREATE TABLE advice_context(session,reason,level);
            INSERT INTO advice_context VALUES('s','check',1);
            CREATE TABLE tray_recent(session);
            INSERT INTO tray_recent VALUES('s');
        """)
        self.seq = 0

    def history(self, count, effort="Medium", task="검증", project="p"):
        for _ in range(count):
            self.seq += 1
            self.db.execute("INSERT INTO personal_use VALUES(?,?,?,'Astra',?,0)",
                            (str(self.seq),project,task,effort))

    def result(self, fresh=True, bounds=(1,0,2,0,2)):
        if fresh:
            PERSONAL["capture"](self.db,"s","p")
        return PERSONAL["profile"](self.db,"s","Astra High",bounds)

    def test_stable_recent_change_vs_two_conflicting_observations(self):
        self.history(12,"High")
        self.history(2)
        self.assertIsNone(PERSONAL["pattern"](self.db,"p","검증"))
        choice, info = self.result()
        self.assertEqual(choice,"Astra High")
        self.assertEqual(PERSONAL["confidence"]("높음",info),"보통")
        self.history(6)
        self.assertEqual(PERSONAL["pattern"](self.db,"p","검증"),("Astra","Medium",8,8))
        self.assertEqual(self.result()[0],"Astra Medium")
        self.assertEqual(self.result(bounds=(1,2,2,2,2))[0],"Astra High")

    def test_sparse_project_signal_is_capped_and_never_crosses_projects(self):
        self.history(1)
        self.history(7,task="일반",project="other")
        self.assertEqual(self.result()[0],"Astra High")
        self.history(7,task="일반")
        choice, info = self.result()
        self.assertEqual(choice,"Astra Medium")
        self.assertEqual(PERSONAL["confidence"]("높음",info),"보통")
        self.assertEqual(PERSONAL["confidence"]("낮음",info),"낮음")
        self.db.execute("UPDATE personal_state SET enabled=0")
        choice, info = self.result()
        self.assertEqual(choice,"Astra High")
        self.assertFalse(info["personalEnabled"])
        self.assertEqual(PERSONAL["confidence"]("높음",info),"높음")

    def test_small_sample_and_disabled_legacy_schema(self):
        self.db.execute("DROP TABLE personal_evidence")
        self.history(5)
        choice, info = self.result()
        self.assertEqual(choice,"Astra Medium")
        self.assertEqual(PERSONAL["confidence"]("높음",info),"보통")
        self.history(3)
        choice, info = self.result()
        self.assertEqual(choice,"Astra Medium")
        self.assertEqual(PERSONAL["confidence"]("높음",info),"높음")
        self.assertEqual(self.db.execute("SELECT count(*) FROM personal_evidence").fetchone()[0],1)
        self.db.execute("UPDATE personal_state SET enabled=0")
        self.assertEqual(self.result()[0],"Astra High")

    def test_split_feedback_applies_only_to_next_request(self):
        self.history(8)
        choice, info = self.result()
        self.assertEqual(choice,"Astra Medium")
        self.db.executemany("INSERT INTO personal_votes VALUES(?,'p','검증',?)",[("up",1),("down",-1)])
        same, frozen = self.result(fresh=False)
        self.assertEqual(same,choice)
        self.assertEqual(PERSONAL["confidence"]("높음",frozen),PERSONAL["confidence"]("높음",info))
        choice, info = self.result()
        self.assertEqual(choice,"Astra High")
        self.assertEqual(PERSONAL["confidence"]("높음",info),"낮음")


class AccuracyTests(unittest.TestCase):
    def test_paired_axes_and_repeated_direction(self):
        rows = [
            ((1,1,"1.2.12","Sol High","개발"),"Astra High","Astra Medium"),
            ((2,2,"1.2.12","Sol High","개발"),"Astra High","Astra Medium"),
            ((3,3,"1.2.12",None,"개발"),"Astra High","Astra Medium"),
            ((4,4,"1.2.12",None,"분석"),"Astra Low","Astra Medium"),
        ]
        text = "\n".join(STATS["performance"](rows))
        self.assertIn("모델 보정 전 0.0% (0/2) → 최종 100.0% (2/2)",text)
        self.assertIn("추론 보정 전 100.0% (2/2) → 최종 0.0% (0/2)",text)
        repeated = text.split("작업별 반복 불일치",1)[1]
        self.assertIn("개발 · 추론이 추천보다 높음 3건 · 평균 1.0단계",repeated)
        self.assertNotIn("분석 · 추론이 추천보다 낮음",repeated)

    def test_scenario_counts_only_complete_consistent_turns(self):
        class Sample(list):
            pass
        routing = STATS["Routing"]()
        def add(key, reasoning, model="Astra", effort="High"):
            reading = Sample([100,80,20,0,reasoning])
            reading.context = (key,model,effort)
            routing.add(reading,key,"Astra Medium")
        add("good",10)
        add("good",10)
        add("missing",20)
        add("missing",None)
        add("switch",10)
        add("switch",10,model="Sol")
        add("bad",21)
        add("unknown",10,effort="other")
        view = routing.view()
        self.assertEqual(view["eligibleTurns"],1)
        self.assertEqual(view["eligible"],20)
        self.assertEqual(view["eligiblePct"],2.5)
        self.assertEqual(view["scenario"],[2,5])
        self.assertEqual(view["excludedTurns"],3)
        self.assertEqual((view["turns"],view["compared"],view["higher"]),(5,3,3))
        self.assertEqual((view["modelMatches"],view["effortMatches"]),(3,0))
        add("good",10,effort="미확인")
        changed = routing.view()
        self.assertEqual((changed["eligibleTurns"],changed["excludedTurns"]),(0,4))
        self.assertIsNone(changed["scenario"])
