"""Offline recovery checks using disposable installs only."""
import json
from pathlib import Path
import runpy
import shutil
import tempfile
import unittest
from unittest.mock import patch


class Recovery192(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        script = Path(__file__).resolve().parents[1]/"plugins/context-notifier-tray/updates.py"
        self.u = runpy.run_path(str(script))["rollback"].__globals__
        self.live = root/"cache/local"
        self.old = root/"backup"
        self.u.update(APP=root/"app", HOME=root/"home", ROOT=root/"tray", INSTALLED=self.live)
        for path, value in ((self.old/"core", b"old"), (self.live, b"new")):
            path.mkdir(parents=True)
            (path/"plugin.json").write_text(json.dumps(dict(name=self.u["CORE"], version="1.0.0")))
            (path/"worker.py").write_bytes(value)

    def test_same_version_and_length_are_insufficient(self):
        with self.assertRaises(ValueError):
            self.u["verify_copy"](self.old/"core", self.live)

    def test_missing_cache_and_runtime_parents(self):
        shutil.rmtree(self.live.parent)
        (self.old/"Runtime").mkdir()
        (self.old/"Runtime/ContextNotifier.exe").write_bytes(b"fixture")
        self.u["rollback"]([], "unused", self.old, True)
        self.assertEqual((self.live/"worker.py").read_bytes(), b"old")
        self.assertEqual((self.u["APP"]/"Runtime/ContextNotifier.exe").read_bytes(), b"fixture")

    def test_corrupt_staging_never_replaces_existing_cache(self):
        copy = shutil.copytree
        def incomplete(source, dest):
            copy(source, dest)
            (dest/"worker.py").unlink()
        with patch.object(shutil, "copytree", incomplete):
            with self.assertRaises(self.u["RecoveryError"]):
                self.u["rollback"]([], "unused", self.old, True)
        self.assertEqual((self.live/"worker.py").read_bytes(), b"new")

    def test_bad_final_copy_puts_original_directory_back(self):
        with patch.dict(self.u, verify_copy=unittest.mock.Mock(side_effect=[None, ValueError()])):
            with self.assertRaises(self.u["RecoveryError"]):
                self.u["rollback"]([], "unused", self.old, True)
        self.assertEqual((self.live/"worker.py").read_bytes(), b"new")
