import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

TRAY = Path(__file__).resolve().parents[1] / "plugins/context-notifier-tray"


class WorkerTests(unittest.TestCase):
    def test_source_replacement_and_error_privacy(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "hooks").mkdir()
            for name in ("notify", "archive_policy"):
                (root / "hooks" / (name + ".py")).touch()
            manifest = root / "plugin.json"
            manifest.write_text('{"name":"context-notifier","version":"0.13.1"}')
            source = root / "dashboard.py"
            with subprocess.Popen([sys.executable, "-I", "-B", TRAY / "snapshot.py", source],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  env=os.environ | {"CODEX_HOME": folder}) as worker:
                def poll():
                    worker.stdin.write(b"\n")
                    worker.stdin.flush()
                    line = worker.stdout.readline()
                    self.assertNotIn(b"private-title", line)
                    return json.loads(line)

                try:
                    self.assertEqual(poll()["failure"], "missing")
                    source.write_text("def request(*args): raise PermissionError('private-title')")
                    self.assertEqual(poll()["failure"], "permission")
                    source.write_text("def request(*args): return {'choices': [], 'current': None}")
                    self.assertEqual(poll()["choices"], [])
                    original = manifest.read_bytes()
                    manifest.write_bytes(b"{")
                    self.assertEqual(poll()["failure"], "format")
                    manifest.write_bytes(original)
                    self.assertEqual(poll()["choices"], [])
                    # Same length and timestamp, different file identity.
                    stamp = source.stat().st_mtime_ns
                    replacement = root / "replacement.py"
                    replacement.write_text(source.read_text().replace("None", "1234"))
                    os.utime(replacement, ns=(stamp, stamp))
                    replacement.replace(source)
                    self.assertEqual(poll()["current"], 1234)
                finally:
                    worker.stdin.close()
                    worker.wait(timeout=5)
            self.assertEqual(worker.returncode, 0)

    def test_db_busy_classification(self):
        import runpy
        classify = runpy.run_path(str(TRAY / "snapshot.py"))["failure"]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "db"
            first, second = sqlite3.connect(path), sqlite3.connect(path, timeout=0)
            try:
                first.execute("BEGIN IMMEDIATE")
                with self.assertRaises(sqlite3.OperationalError) as conflict:
                    second.execute("BEGIN IMMEDIATE")
                self.assertEqual(classify(conflict.exception), "busy")
                self.assertEqual(classify(sqlite3.DatabaseError()), "database")
            finally:
                first.close()
                second.close()
