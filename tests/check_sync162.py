"""Offline integration checks for missed hooks. Measures sync calls, not desktop polling."""
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import runpy
import sqlite3
from statistics import median
from time import perf_counter
from uuid import uuid4


def check():
    fixtures = runpy.run_path(str(Path(__file__).with_name("test_model_advice.py")))
    sync = runpy.run_path(str(fixtures["PLUGINS"] / "context-notifier/hooks/resync.py"))["sync"]
    fx = fixtures["AdviceTests"]()
    fx.setUp()
    try:
        fx.options(suggest=True)
        anchor, first = fx.ids
        fx.sample("foreground")
        second, foreign, archived, mismatch, other_user = (str(uuid4()) for _ in range(5))
        with closing(sqlite3.connect(fx.home / "state_1.sqlite")) as state, state:
            for sid in (second, foreign, archived, mismatch, other_user):
                path = fx.home / "sessions" / (sid + ".jsonl")
                state.execute("INSERT INTO threads VALUES(?,?,?,?,NULL,'test',?,?,'test')",
                              (sid, 2 if sid == foreign else 1, 2 if sid == other_user else 1,
                               int(sid == archived), str(path), str(fx.home)))

        def append(sid, turn, finish=False):
            path = fx.home / "sessions" / (sid + ".jsonl")
            now = datetime.now(timezone.utc).isoformat()
            rows = []
            if finish:
                rows.append(("event_msg", dict(type="task_complete", turn_id=turn)))
            else:
                if not path.exists() or not path.stat().st_size:
                    rows.append(("session_meta", dict(id=anchor if sid == mismatch else sid,
                                                       cwd=str(fx.home))))
                text = "세 줄 요약" if sid == first else "정상적으로 동작하는지 확인해 줘."
                rows.extend([
                    ("event_msg", dict(type="task_started", turn_id=turn)),
                    ("turn_context", dict(turn_id=turn, model="gpt-6.3-astra", effort="medium")),
                    ("event_msg", dict(type="item_completed", thread_id=sid, turn_id=turn,
                                       item=dict(type="UserMessage", content=[dict(type="text", text=text)])))
                ])
            with path.open("a", encoding="utf8") as out:
                for kind, payload in rows:
                    print(json.dumps(dict(timestamp=now, type=kind, payload=payload)), file=out)

        with closing(sqlite3.connect(fx.data / "notifications.sqlite3")) as db:
            def current():
                return db.execute("SELECT session FROM tray_input WHERE id=1").fetchone()[0]

            for sid in (foreign, archived, mismatch, other_user):
                turn = str(uuid4())
                append(sid, turn)
                append(sid, turn, finish=True)
                r = sync(fx.home, fx.data, sid, visible=True)
                assert not any(r[k] for k in ("recovered", "promoted", "saved")), r
                assert current() == anchor
                assert not db.execute("SELECT 1 FROM advice_context WHERE session=?", (sid,)).fetchone()

            timings = {"recover": [], "save": [], "repeat": []}
            expected = set()
            for i in range(50):
                # Same turn ID across two sessions. Stop arrives in reverse order.
                turn = str(uuid4())
                for stage, sessions in (("recover", (first, second)), ("save", (second, first)),
                                        ("repeat", (first, second))):
                    for sid in sessions:
                        if stage != "repeat":
                            append(sid, turn, finish=stage == "save")
                        started = perf_counter()
                        result = sync(fx.home, fx.data, sid, visible=False)
                        timings[stage].append((perf_counter() - started) * 1000)
                        assert current() == anchor, (i, stage, result)
                        key = fixtures["core"]["turn_key"](sid, turn)
                        if stage == "recover":
                            assert result["recovered"] and not result["saved"], (i, result)
                            assert db.execute("SELECT turn,recovered FROM advice_turn WHERE session=?",
                                              (sid,)).fetchone() == (turn, 1)
                        elif stage == "save":
                            assert result["saved"], (i, result)
                            expected.add(key)
                        else:
                            assert not result["saved"] and not result["recovered"], (i, result)
                    if stage == "repeat":
                        rows = db.execute("SELECT turn_hash,task FROM recommendation_log "
                                          "JOIN recommendation_metrics USING(turn_hash)").fetchall()
                        assert len(rows) == len(expected) and {h for h, _ in rows} == expected
                        assert len({task for _, task in rows}) == 2
            assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
            print("rejected=4 recovered=100 saved=100 duplicate_replays=100 duplicates=0 integrity=ok")
            for stage, values in timings.items():
                print(stage, "median_ms=%.2f p95_ms=%.2f max_ms=%.2f" %
                      (median(values), sorted(values)[94], max(values)))
    finally:
        fx.doCleanups()


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O")
    check()
