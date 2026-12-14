from datetime import datetime, timezone
import io
import json
from pathlib import Path
import runpy
import unittest

plugins = Path(__file__).resolve().parents[1]/"plugins"
analyze = runpy.run_path(str(plugins/"context-notifier/insights.py"))["analyze"]
measure = runpy.run_path(str(plugins/"context-notifier-tray/history.py"))["measurements"]
now = 1800000000


def sample(age, used, window=10000):
    return now-age,"sample",used,window


def edge(age, kind="compact"):
    return now-age,kind,None,None


class AnalysisTests(unittest.TestCase):
    def test_time_and_turns_ignore_tool_calls(self):
        events = [sample(0,4000),edge(10,"user"),sample(60,3000),sample(90,2600),
                  edge(100,"user"),sample(120,2000),edge(130,"user"),sample(180,1000)]
        report = analyze(events,now,9000)
        self.assertEqual((report["minutes"],report["turns"]),(5,5))
        self.assertNotIn("turns",analyze([e for e in events if e[1]=="sample"],now,9000))
        self.assertNotIn("minutes",analyze(events,now,None))

    def test_pauses_window_change_compaction_stale_decline(self):
        for boundary in (edge(65),sample(65,2000,20000),sample(1100,1000)):
            self.assertNotIn("minutes",analyze([sample(0,3000),sample(60,2500),boundary,
                                                sample(1200,500)],now,9000))
        for rows in ([sample(0,10),sample(90,30),sample(180,80)],
                     [sample(910,30),sample(980,20),sample(1100,10)]):
            self.assertNotIn("minutes",analyze(rows,now,9000))

    def test_periods_spike_and_history(self):
        events = [sample(0,3000),sample(60,2000),sample(120,1900),sample(180,1800),
                  sample(240,1700),edge(300),edge(301),sample(380,8500),sample(4000,7000),
                  sample(24000,4000),sample(100000,3000),sample(604801,2000)]
        report = analyze(events,now,9000)
        self.assertEqual(report["spike"],1000)
        self.assertEqual(report["entries"],[dict(stamp=now-300,before=8500,after=1700)])
        self.assertEqual([g[0][0] for g in report["graphs"]],[now-380,now-4000,now-24000,now-100000])
        self.assertNotIn("spike",analyze(events[1:],now,9000))
        self.assertNotIn("spike",analyze(events[:2]+[edge(90)]+events[2:],now,9000))

    def test_large_compaction_and_missing_after(self):
        def line(t,payload):
            return json.dumps(dict(timestamp=datetime.fromtimestamp(now-t,timezone.utc).isoformat(),
                type="compacted" if t==10 else "event_msg",payload=payload)).encode()+b"\n"
        raw = line(80,dict(type="token_count", info=dict(model_context_window=5000,
                   last_token_usage=dict(total_tokens=4500))))+line(10,dict(message="x"*1800000))
        report = analyze(measure(io.BytesIO(raw),now,604800),now,5000)
        self.assertEqual(report["entries"],[dict(stamp=now-10,before=4500,after=None)])
        self.assertNotIn("minutes",report)

    def test_ordinal_and_response_items(self):
        rows = []
        def add(age, kind, **payload):
            rows.append(json.dumps(dict(timestamp=datetime.fromtimestamp(now-age,timezone.utc).isoformat(),
                ordinal=len(rows),type=kind,payload=payload),separators=(",",":")).encode()+b"\n")
        def count(age,used):
            add(age,"event_msg",type="token_count",info=dict(model_context_window=10000,
                last_token_usage=dict(total_tokens=used)))
        count(450,9000)
        add(420,"compacted",message="x"*1100000)
        for i in range(4):
            count(360-i*120,1000*(i+1))
            if i<3:
                add(350-i*120,"response_item",type="message",id="placeholder",role="user",content=[])
                add(340-i*120,"response_item",type="message",id=None,role="assistant",content=[])
        events=list(measure(io.BytesIO(b"".join(rows)),now,604800))
        self.assertEqual(sum(e[1]=="user" for e in events),3)
        result=analyze(events,now,9000)
        self.assertEqual(result["turns"],5)
        self.assertEqual(result["entries"],[dict(stamp=now-420,before=9000,after=1000)])
