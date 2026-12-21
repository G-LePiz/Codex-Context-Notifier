import json
import os
from pathlib import Path
import runpy
from unittest.mock import Mock, patch
import sqlite3
import subprocess
import sys
import tempfile
import unittest

TRAY = Path(__file__).resolve().parents[1] / "plugins/context-notifier-tray"


class WorkerTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform=="win32", "Windows worker")
    @patch.dict(os.environ, CONTEXT_NOTIFIER_SYNTHETIC="0")
    def test_probe_retry_is_bounded_and_skips_ambiguous_signals(self):
        probe_type=runpy.run_path(str(TRAY/"snapshot.py"))["WindowProbe"]
        with tempfile.TemporaryDirectory() as folder:
            script=Path(folder)/"child.py"
            script.write_text('import sys,json\n'
                              'values=[{"miss":"uia"},{"header":"fresh"},{"miss":"window"},'
                              '{"miss":"element"},{"miss":"uia"},{"miss":"uia"},'
                              '{"miss":"uia_exhausted"},"after"]\n'
                              'for line in sys.stdin: print(json.dumps(values.pop(0)),flush=True)\n')
            # Isolate retry count from Python startup under concurrent load.
            probe=probe_type(script,timeout=5)
            try:
                self.assertEqual(probe(),{"header":"fresh"},probe.miss)
                self.assertIsNone(probe.miss)
                for code in ("window","element","uia","uia"):
                    self.assertIsNone(probe())
                    self.assertEqual(probe.miss,code)
                self.assertEqual(probe(),"after")
                self.assertIsNone(probe.miss)
            finally:
                probe.close()

    @unittest.skipUnless(sys.platform=="win32", "Windows worker")
    @patch.dict(os.environ, CONTEXT_NOTIFIER_SYNTHETIC="0")
    def test_probe_repeated_timeout_cooldown_and_reset(self):
        probe_type=runpy.run_path(str(TRAY/"snapshot.py"))["WindowProbe"]
        with tempfile.TemporaryDirectory() as folder:
            script=Path(folder)/"child.py"
            script.write_text('import sys,time\nfor line in sys.stdin:\n'
                              ' time.sleep(10)\n print(\'"late"\',flush=True)\n')
            probe=probe_type(script,timeout=.35)
            clock=Mock()
            clock.monotonic.return_value=10
            try:
                with patch.dict(probe.__call__.__globals__,time=clock):
                    for _ in range(2):
                        self.assertIsNone(probe())
                        self.assertEqual(probe.miss,"timeout")
                    self.assertIsNone(probe())
                    self.assertEqual(probe.miss,"cooldown")
                    self.assertIsNone(probe.elapsed_ms)
                    self.assertIsNone(probe.process)
                    clock.monotonic.return_value=11.1
                    script.write_text('import sys,time\nfor i,line in enumerate(sys.stdin):\n'
                                      ' if i: time.sleep(10)\n print(\'"fresh"\',flush=True)\n')
                    probe.timeout=5
                    self.assertEqual(probe(),"fresh")
                    probe.timeout=.35
                    self.assertIsNone(probe())
                    self.assertEqual(probe.miss,"timeout")
                    probe.timeout=5
                    self.assertEqual(probe(),"fresh")
            finally:
                probe.close()

    @unittest.skipUnless(sys.platform=="win32", "Windows worker")
    @patch.dict(os.environ, CONTEXT_NOTIFIER_SYNTHETIC="0")
    def test_probe_restarts_without_stale_response(self):
        probe_type=runpy.run_path(str(TRAY/"snapshot.py"))["WindowProbe"]
        with tempfile.TemporaryDirectory() as folder:
            script=Path(folder)/"child.py"
            script.write_text('import sys,time,json\nfor i,line in enumerate(sys.stdin):\n'
                              ' if i==2: time.sleep(10)\n print(json.dumps(str(i)),flush=True)\n')
            probe=probe_type(script)
            try:
                self.assertEqual(probe(),"0")
                first=probe.process
                self.assertEqual(probe(),"1")
                self.assertIs(probe.process,first)
                self.assertIsNone(probe())
                self.assertEqual(probe.miss,"timeout")
                self.assertIsNotNone(first.poll())
                self.assertEqual(probe(),"0")
                last=probe.process
            finally:
                probe.close()
            self.assertIsNotNone(last.poll())

    @unittest.skipUnless(sys.platform=="win32", "Windows selection")
    def test_probe_revalidates_row_window_and_expiry(self):
        selection=runpy.run_path(str(TRAY/"window_selection.py"))["Selection"](1)
        window=Mock(return_value=1)
        find=Mock(side_effect=[1,2,3,4])
        active=Mock(side_effect=["A","A",None,"B","C","D"])
        with patch.dict(selection.read.__globals__,codex_window=window,find_row=find,
                        active_row=active,invoke=Mock()):
            self.assertEqual([selection.read() for _ in range(3)],["A","A","B"])
            window.return_value=2
            self.assertEqual(selection.read(),"C")
            selection.expires=0
            self.assertEqual(selection.read(),"D")
            window.return_value=0
            self.assertIsNone(selection.read())
            self.assertEqual(find.call_count,4)

    @unittest.skipUnless(sys.platform=="win32", "Windows header")
    def test_only_visible_stable_title(self):
        read=runpy.run_path(str(TRAY/"window_selection.py"))["active_row"]
        classes="conversation-header-control text-conversation-title"
        for visible,title,expected in [(True,"A",{"header":"A"}),(False,"A",None),(True,"B",None)]:
            with patch.dict(read.__globals__,visible=lambda e:visible,
                            prop=Mock(side_effect=[classes,"A",title])):
                self.assertEqual(read(1),expected)

    def test_reader_retries_busy_once_and_counts_missing_windows(self):
        import io
        from types import SimpleNamespace
        worker=runpy.run_path(str(TRAY/"snapshot.py"))["serve_requests"]
        busy=sqlite3.OperationalError()
        busy.sqlite_errorcode=sqlite3.SQLITE_BUSY
        read=Mock(side_effect=[busy,{"current":{"windowVerified":False}},
                               {"current":{"windowVerified":True}},busy,busy])
        lines=[]
        with patch.dict(worker.__globals__,read_selection=read,
                        sys=SimpleNamespace(stdin=SimpleNamespace(buffer=[b"@screen"]*3)),
                        print=lambda s,**kw:lines.append(json.loads(s))):
            worker(TRAY.parent/"context-notifier"/"dashboard.py",TRAY,Mock())
        self.assertEqual(read.call_count,5)
        self.assertEqual(lines[1]["screenSamples"],2)
        self.assertEqual(lines[1]["screenFallbacks"],1)
        self.assertEqual(lines[2]["failure"],"busy")

    def test_miss_categories_are_aggregate_and_private(self):
        from types import SimpleNamespace
        worker=runpy.run_path(str(TRAY/"snapshot.py"))["serve_requests"]
        rows=[{"current":{"windowVerified":False},"screenMiss":key}
              for key in ("account","ambiguous","ambiguous","private-title")]
        rows.extend([{"navigating":True},{"current":{"windowVerified":True,"windowMatched":False}}])
        lines=[]
        with patch.dict(worker.__globals__,read_selection=Mock(side_effect=rows),
                        sys=SimpleNamespace(stdin=SimpleNamespace(buffer=[b"@screen"]*len(rows))),
                        print=lambda s,**kw:lines.append(json.loads(s))):
            worker(TRAY.parent/"context-notifier"/"dashboard.py",TRAY,Mock())
        self.assertEqual(lines[-1]["screenSamples"],6)
        self.assertEqual(lines[-1]["screenFallbacks"],5)
        self.assertEqual(lines[-1]["screenMissSummary"],"제목 중복 2회 · 계정 미확인·불일치 1회 · 화면 전환 중 1회 · 기타 1회")
        self.assertNotIn("private-title",str(lines))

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
