"""Offline recovery tests. All updater paths point at disposable fixtures."""
from contextlib import closing
import json
from pathlib import Path
import runpy
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name).resolve()
        app = home/"app"
        script = Path(__file__).resolve().parents[1]/"plugins/context-notifier-tray/updates.py"
        u = self.u = runpy.run_path(str(script))["install"].__globals__
        self.core = home/"cache"
        self.tray = app/"TraySource/plugins"/u["TRAY"]
        self.data = home/"plugins/data"/(u["CORE"]+"-"+u["MARKET"])
        self.exe = app/"Runtime/ContextNotifier.exe"
        u.update(HOME=home, APP=app, INSTALLED=self.core, ROOT=self.tray)
        for folder in (self.core, self.tray, self.data, self.exe.parent):
            folder.mkdir(parents=True)
        for folder, name in ((self.core,u["CORE"]), (self.tray,u["TRAY"])):
            (folder/"plugin.json").write_text(json.dumps(dict(name=name,version="0.1.0")))
        self.exe.write_bytes(b"original")
        self.code = self.core/"module.py"
        self.code.write_bytes(b"original")

    def test_recovery_preserves_writes_after_backup(self):
        settings = self.data/"settings.txt"
        settings.write_bytes(b"before")
        with closing(sqlite3.connect(self.data/"events.sqlite3")) as live:
            live.execute("PRAGMA journal_mode=WAL")
            live.execute("CREATE TABLE events(id INTEGER PRIMARY KEY)")
            live.execute("INSERT INTO events VALUES(1)")
            live.commit()
            backup = self.u["snapshot"]()
            self.exe.write_bytes(b"changed")
            self.code.write_bytes(b"changed")
            settings.write_bytes(b"after")
            live.execute("INSERT INTO events VALUES(2)")
            live.commit()
            self.u["rollback"]([], "unused", backup, True)
            self.assertEqual(live.execute("SELECT id FROM events ORDER BY id").fetchall(), [(1,), (2,)])
        self.assertEqual(self.exe.read_bytes(), b"original")
        self.assertEqual(self.code.read_bytes(), b"original")
        self.assertEqual(settings.read_bytes(), b"after")
        self.assertEqual((backup/"data/settings.txt").read_bytes(), b"before")
        with closing(sqlite3.connect((backup/"data/events.sqlite3").as_uri()+"?mode=ro",uri=True)) as saved:
            self.assertEqual(saved.execute("SELECT id FROM events").fetchall(), [(1,)])

    def test_locked_restore_keeps_existing_cache_and_reports_backup(self):
        backup = self.u["snapshot"]()
        self.code.write_bytes(b"current")
        rename = Path.rename
        def locked(path, target):
            if path.name == "restored" and target == self.core:
                raise PermissionError("locked")
            return rename(path, target)
        with patch.object(Path, "rename", locked), self.assertRaises(self.u["RecoveryError"]) as err:
            self.u["rollback"]([], "unused", backup, True)
        self.assertEqual(err.exception.args, (backup,))
        self.assertEqual(self.code.read_bytes(), b"current")
        self.assertEqual((backup/"core/module.py").read_bytes(), b"original")

    def test_unconfirmed_startup_does_not_replace_running_files(self):
        sha = "a"*40
        release = dict(tag="v0.2.0", sha=sha, latestTray="0.2.0")
        def merge(root, *args):
            self.assertEqual(root, self.tray.parents[1])
            if args == ("merge", "--ff-only", sha):
                (self.tray/"plugin.json").write_text(json.dumps(dict(name=self.u["TRAY"], version="0.2.0")))
                return ""
            self.assertEqual(args, ("rev-parse","HEAD"))
            return "old" if self.u["local"](self.tray,self.u["TRAY"])=="0.1.0" else sha
        rollback = Mock()
        self.u.update(latest=lambda:release, prepare=Mock(return_value="old"), git=merge,
                      clean_marketplace=Mock(return_value=True), rollback=rollback)
        with self.assertRaises(self.u["RecoveryError"]) as err:
            self.u["install"]("tray", sha, Mock(side_effect=self.u["StartupTimeout"]()))
        rollback.assert_not_called()
        backup, = err.exception.args
        self.assertEqual(json.loads((backup/"restore.json").read_bytes())["target"], release)
        self.assertEqual(self.u["local"](backup/"tray", self.u["TRAY"]), "0.1.0")
        self.assertEqual(self.u["local"](self.tray, self.u["TRAY"]), "0.2.0")
