import os
from pathlib import Path
import runpy
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from unittest.mock import patch


class SyncDiagnostics(unittest.TestCase):
    def test_local_times_without_identifiers(self):
        root = Path(__file__).resolve().parents[1]
        diagnose = runpy.run_path(str(root/"plugins/context-notifier-tray/manager.py"))["diagnostics"]
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, CONTEXT_NOTIFIER_HEALTH="1"):
            data = Path(tmp)
            now = int(time.time())
            with closing(sqlite3.connect(data/"notifications.sqlite3")) as db, db:
                db.execute("CREATE TABLE recommendation_log(turn_hash,stamp)")
                db.execute("INSERT INTO recommendation_log VALUES('private',?)",(now,))
                db.execute("CREATE TABLE recommendation_gaps(reason,stamp)")
                db.executemany("INSERT INTO recommendation_gaps VALUES(?,?)",[("turn",now),("session",now),("context",now-8*86400)])
            with closing(sqlite3.connect(data/"health.sqlite3")) as db, db:
                db.execute("CREATE TABLE outcomes(hook,last_ok,last_issue)")
                db.executemany("INSERT INTO outcomes VALUES(?,?,NULL)",[("Stop","private"),("UserPromptSubmit","2026-01-01T00:00:00+00:00")])
            report = diagnose(data)["diagnosis"]
            self.assertIn("전체 대화 마지막 저장  "+time.strftime("%m-%d %H:%M:%S",time.localtime(now)),report)
            self.assertIn("기록 0 · 설정 0 · 요청 ID 1 · 대화 ID 1",report)
            self.assertIn("Stop · 미확인",report)
            self.assertNotIn("private",report)
