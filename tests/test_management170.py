"""Management bridge privacy and UI integration, in a temporary profile."""
from contextlib import closing
import json
import runpy
import sqlite3
import unittest
from pathlib import Path
from xml.etree import ElementTree

import test_model_advice as fixture


class LearningManagement(unittest.TestCase):
    def setUp(self):
        self.fx = fixture.AdviceTests()
        self.fx.setUp()
        self.addCleanup(self.fx.doCleanups)
        self.fx.options(suggest=True)
        self.fx.personal("enable")
        self.man = fixture.manager["manage"]
        self.dashboard = fixture.PLUGINS/"context-notifier/dashboard.py"

    def action(self, action, **args):
        return self.man(self.fx.home,self.dashboard,action,args)

    def test_export_only_allowlisted_aggregates(self):
        self.assertIn("error",self.action("learning-export"))
        with closing(sqlite3.connect(self.fx.data/"notifications.sqlite3")) as db, db:
            db.execute("INSERT INTO personal_votes VALUES('private-token','private-project','설명',1)")
            db.execute("INSERT INTO personal_excluded VALUES('private-project','설명')")
            db.execute("INSERT INTO personal_votes VALUES('private-token2','private-project','private-task',1)")
            db.execute("INSERT INTO personal_use VALUES('private-token','private-project','설명','Astra','High',1)")
            db.execute("INSERT INTO personal_use VALUES('private-x','private-project','설명','private-model','High',0)")
        raw = self.action("learning-export")["learningJson"]
        self.assertNotIn("private",raw)
        rows = json.loads(raw)["tasks"]
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["votes"]["higher"],1)
        self.assertEqual(rows[0]["excludedProjects"],1)
        self.assertEqual(rows[0]["usage"],{"Astra High":{"count":1,"matched":1}})
        self.fx.personal("reset")
        self.assertIn("error",self.action("learning-export"))

    def test_comparison_and_toggle(self):
        d=self.fx.sample("세 줄로 요약해 줘.")
        view=self.fx.explain(d)
        self.assertEqual(view["beforeChoice"],d["adviceBaseline"])
        self.assertEqual(view["afterChoice"],d["advice"])
        self.assertIn("추천 경로",view["explanation"])
        self.assertIn("error",self.action("personal",op="exclude",sid=d["sid"],token="wrong",value=1))
        for active in (1,0):
            self.assertTrue(self.action("personal",op="exclude",sid=d["sid"],token=d["personalToken"],value=active)["saved"])
            d=self.fx.sample()
            self.assertEqual(bool(d.get("personalExcluded")),bool(active))
            if active:
                self.assertIn("학습 제외",self.fx.explain(d)["personalAnalysis"])

    def test_controls(self):
        tree=ElementTree.parse(fixture.PLUGINS/"context-notifier-tray/Tray.xaml")
        names=[item.get("Name") for item in tree.iter()]
        for key in ("LearningExport","LearningToggle","LearningControls","LearningDelta","BeforeChoice","AfterChoice"):
            self.assertEqual(names.count(key),1)
