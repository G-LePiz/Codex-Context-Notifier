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
