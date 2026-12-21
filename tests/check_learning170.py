"""Offline, deterministic scenario benchmark. Never uses the installed profile.

Run with python -I -B -X utf8 tests/check_learning170.py. Scores describe
synthetic preferences, not measured user outcomes or a version comparison.
"""
from contextlib import closing
import json
from pathlib import Path
import runpy
import sqlite3
import tempfile


ENGINE = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                            "plugins/context-notifier/hooks/personal.py"))
BOUNDS = (1, 0, 2, 0, 2)


def check(actual, expected):
    if actual != expected:
        raise AssertionError((actual, expected))


def benchmark(db, data):
    db.executescript("""
        CREATE TABLE advice_context(session PRIMARY KEY,reason,level);
        INSERT INTO advice_context VALUES('demo','check',1);
        CREATE TABLE tray_recent(session);
        INSERT INTO tray_recent VALUES('demo');
    """)
    check(ENGINE["change"](data, {"op":"enable"})["saved"], True)

    def predict(project, intent, base, bounds=BOUNDS):
        with db:
            db.execute("UPDATE advice_context SET reason=?", (intent,))
            ENGINE["capture"](db, "demo", project)
            return ENGINE["profile"](db, "demo", base, bounds)

    def action(info, op, value):
        return ENGINE["change"](data, dict(op=op, sid="demo",
                                            token=info["personalToken"], value=value))

    def observe(result, actual):
        choice, info = result
        model, effort = actual.split()
        with db:
            ENGINE["record"](db, dict(info, advice=choice,
                                      requestModel=model, requestEffort=effort))

    high, medium = "Astra High", "Astra Medium"
    # New, recent preference should supersede old habits only in its own scope.
    for actual in [high]*12 + [medium]*5:
        observe(predict("recent", "check", high), actual)
    check(predict("recent", "check", high)[0], medium)
    check(predict("recent", "check", high, (1,2,2,2,2))[0], high)
    check(predict("other", "check", high)[0], high)
    check(predict("recent", "implement", high)[0], high)
    # Opposite recent votes must be reflected in the next request.
    for vote in (-1, -1, -1, 1, 1):
        _, info = predict("feedback", "check", "Sol Medium")
        check(action(info, "vote", vote)["saved"], True)
    check(predict("feedback", "check", "Sol Medium")[0], high)
    # The hold-out stream contains occasional exceptions to stable preferences.
    # One user explicitly selects Sol for development in project B.
    _, info = predict("B", "implement", high)
    check(action(info, "model", 1)["saved"], True)
    scopes = [("A","check",medium), ("A","implement",high),
              ("B","check",high), ("B","implement","Sol Medium")]
    for _ in range(8):
        for project, task, target in scopes:
            observe(predict(project, task, high), target)
    before, after = [0]*3, [0]*3
    for n in range(25):
        for project, task, target in scopes:
            actual = target if n % 5 != 4 else (high if target != high else medium)
            result = predict(project, task, high)
            for guess, counts in [(high, before), (result[0], after)]:
                counts[0] += guess.split()[0] == actual.split()[0]
                counts[1] += guess.split()[1] == actual.split()[1]
                counts[2] += guess == actual
            observe(result, actual)
    if any(a < b for a,b in zip(after, before)) or after[2] <= before[2]:
        raise AssertionError((before, after))
    # Exclusions must not spill into other projects or overwrite retained history.
    _, info = predict("A", "check", high)
    check(action(info, "exclude", 1)["saved"], True)
    excluded = predict("A", "check", high)
    check(excluded[0], high)
    check(excluded[1]["personalExcluded"], True)
    check("error" in action(excluded[1], "vote", 1), True)
    rows = db.execute("SELECT * FROM personal_use ORDER BY rowid").fetchall()
    observe(excluded, high)
    check(db.execute("SELECT * FROM personal_use ORDER BY rowid").fetchall() == rows, True)
    check(predict("B", "check", high)[1]["personalExcluded"], False)
    check(predict("A", "implement", high)[1]["personalExcluded"], False)
    check("error" in action(excluded[1], "exclude", 0), True)
    _, info = predict("A", "check", high)
    check(action(info, "exclude", 0)["saved"], True)
    check(predict("A", "check", high)[0], medium)
    check(db.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
    print(json.dumps(dict(turns=100, columns=["model","effort","combined"],
                          baseline=before, personalized=after)))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        data = Path(folder)
        with closing(sqlite3.connect(data/"notifications.sqlite3")) as db:
            benchmark(db, data)
