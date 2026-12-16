import io
import json
from datetime import datetime, timezone
from pathlib import Path
import runpy
import unittest

history = runpy.run_path(str(Path(__file__).resolve().parents[1] / "plugins/context-notifier-tray/history.py"))
now = 1800000000


def event(age, used, limit=100):
    info = dict(model_context_window=limit, last_token_usage=dict(total_tokens=used))
    timestamp = datetime.fromtimestamp(now-age, timezone.utc).isoformat()
    return json.dumps(dict(type="event_msg", payload=dict(type="token_count", info=info),
                           timestamp=timestamp)).encode() + b"\n"


class RunwayTests(unittest.TestCase):
    def events(self, count=10):
        for n in range(count):
            yield now-60*n, "sample", 9000-500*n, 12000
            yield now-60*n-1, "user", None, None
            yield now-60*n-2, "user", None, None

    def test_turns_and_time(self):
        pred=history["runway"](self.events(),now,10000)
        self.assertEqual((pred["turns"],pred["minutes"],pred["remaining"]),(2,2,1000))
        self.assertEqual((pred["intervals"],pred["averageGrowth"],pred["confidence"]),(8,500,"높음"))
        self.assertTrue(pred["nearLimit"])
        self.assertTrue(pred["compactTarget"])
        self.assertEqual(history["runway"](self.events(5),now,10000)["confidence"],"보통")

    def test_window_fallback_and_exhaustion(self):
        for limit in (0,None,14000):
            pred=history["runway"](self.events(),now,limit)
            self.assertEqual(pred["budget"],12000)
            self.assertFalse(pred["compactTarget"])
        self.assertEqual(history["runway"](self.events(),now,8000)["turns"],0)

    def test_compaction_switch_and_stale(self):
        recent=list(self.events(1))
        for stop in ((now-5,"compact",None,None),(now-5,"sample",5000,10000),
                     (now-901,"sample",5000,12000)):
            pred=history["runway"](recent+[stop]+list(self.events()),now,9200)
            self.assertNotIn("turns",pred)
            self.assertNotIn("minutes",pred)
        old=history["runway"](self.events(),now+901,9200)
        self.assertNotIn("nearLimit",old)
        self.assertNotIn("turns",old)

    def test_intermediate_tools_and_unstable_growth(self):
        tools=[(now-60*i,"sample",8000-i*100,11000) for i in range(8)]
        pred=history["runway"](tools,now,11000)
        self.assertNotIn("turns",pred)
        self.assertFalse(pred["nearLimit"])
        self.assertNotIn("minutes",history["runway"]([(t,k,8000,w) for t,k,u,w in tools],now,11000))
        spike=list(self.events())
        spike[0]=(now,"sample",11700,12000)
        self.assertEqual(history["runway"](spike,now,12000)["confidence"],"낮음")

    def test_handoff_preference_recency_and_chat_isolation(self):
        import sqlite3,tempfile
        from contextlib import closing
        module=Path(__file__).resolve().parents[1]/"plugins/context-notifier/hooks/handoff.py"
        with tempfile.TemporaryDirectory() as folder:
            home=Path(folder)
            data=home/"plugins/data/context-notifier-context-notifier-local"
            hint=lambda sid:history["handoff_hint"](home,sid,module,dict(nearLimit=True))
            self.assertTrue(hint("a"))
            self.assertFalse(data.exists())
            data.mkdir(parents=True)
            with closing(sqlite3.connect(data/"handoff.sqlite3")) as db:
                db.execute("CREATE TABLE vault(session,stamp)")
                db.execute("CREATE TABLE options(id,suggest)")
                db.execute("INSERT INTO options VALUES(1,0)")
                db.commit()
                self.assertFalse(hint("a"))
                db.execute("UPDATE options SET suggest=1")
                db.execute("INSERT INTO vault VALUES('a',datetime('now'))")
                db.commit()
                self.assertFalse(hint("a"))
                self.assertTrue(hint("b"))
                db.execute("UPDATE vault SET stamp=datetime('now','-31 minutes')")
                db.commit()
                self.assertTrue(hint("a"))


class HistoryTests(unittest.TestCase):
    def test_boundaries_and_compaction(self):
        stream = io.BytesIO(event(86401, 1)+event(86400, 50)+event(601, 90)+event(2, 25, 200)+event(-1, 88))
        self.assertEqual(history["series"](stream, now), [[now-86400, 50], [now-601, 90], [now-2, 12.5]])

    def test_bad_or_partial_lines(self):
        stream = io.BytesIO(event(8, 77)+event(5, 60)+event(4, True)+event(3, 44, 0)+
                            b'{"token_count":\n'+event(1, 3)[:-1])
        self.assertEqual(history["series"](stream, now), [[now-5, 60]])

    def test_large_unrelated_line(self):
        stream = io.BytesIO(event(610, 5) + b"x"*2000000 + b"\n" + event(10, 11))
        self.assertEqual(history["series"](stream, now), [[now-610, 5], [now-10, 11]])

    def test_unknown_chat(self):
        self.assertEqual(history["read_history"]({"request": lambda *_: {}}, None, "unknown"), [])
