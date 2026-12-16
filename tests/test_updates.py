import json
import runpy
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

PLUGINS = Path(__file__).resolve().parents[1]/"plugins"
TRAY = PLUGINS/"context-notifier-tray"
CORE = PLUGINS/"context-notifier"


class UpdateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.u = runpy.run_path(str(TRAY/"updates.py"))["install"].__globals__
        def next_patch(package):
            version = json.loads((package/"plugin.json").read_bytes())["version"]
            prefix, patch = version.rsplit(".", 1)
            return f"{prefix}.{int(patch)+1}"
        self.release = dict(sha="a"*40, latestCore=next_patch(CORE), latestTray=next_patch(TRAY))
        self.u.update(APP=self.home, latest=Mock(return_value=self.release))

    def test_update_refuses_unconfirmed_exit(self):
        dialog = Mock()
        fake = Mock()
        fake.windll.user32.MessageBoxW = dialog
        with patch.dict(self.u, wait_for_exit=Mock(return_value=False), ctypes=fake,
                        install=Mock(), subprocess=Mock()):
            self.u["worker"]("tray","a"*40,123)
            self.u["install"].assert_not_called()
            self.u["subprocess"].Popen.assert_not_called()
            dialog.assert_called_once()

    def test_launcher_preserves_crashes_and_omits_private_paths(self):
        launcher=runpy.run_path(str(TRAY/"tray.pyw"))
        for code in (4294967295, -1, 3221225477):
            detail=launcher["launch_error"](subprocess.CalledProcessError(code,["private-path"]))
            self.assertIn(f"0x{code & 0xffffffff:08X}",detail)
            self.assertNotIn("private-path",detail)
        self.assertNotIn("private-path",launcher["launch_error"](OSError("private-path")))

    def test_pin_stops_check_and_install_before_network(self):
        (self.home/"PINNED.json").write_text("{}")
        self.u["ROOT"]=self.home
        for mode in (True, False):
            self.assertIn("고정", self.u["check"](mode,CORE,self.home)["error"])
        with self.assertRaisesRegex(ValueError,"Pinned"):
            self.u["install"]("both","a"*40)
        self.u["latest"].assert_not_called()

    def test_cache_downgrade_offline_and_revision(self):
        check = self.u["check"]
        self.assertTrue(check(True,CORE,TRAY)["trayNew"])
        self.assertTrue(check(True,CORE,TRAY)["coreNew"])
        self.u["latest"].assert_called_once()
        self.release.update(latestCore="0.7.2",latestTray="0.9.0")
        result = check(False,CORE,TRAY)
        self.assertFalse(result["coreNew"] or result["trayNew"])
        with self.assertRaisesRegex(ValueError,"changed"):
            self.u["install"]("both","b"*40)
        self.u["latest"].side_effect = TimeoutError()
        self.assertIn("error",check(False,CORE,TRAY))
        self.u["latest"].reset_mock()
        self.assertIn("error",check(True,CORE,TRAY))
        self.u["latest"].assert_not_called()

    @unittest.skipUnless(shutil.which("git"),"Git required")
    def test_tray_only_git(self):
        git = self.u["git"]
        remote = self.home/"repo"
        remote.mkdir()
        source = self.home/"TraySource"
        git(remote,"init","-b","main")
        package = remote/"plugins"/TRAY.name
        package.mkdir(parents=True)
        def commit(v):
            (package/"plugin.json").write_text(json.dumps(dict(name=TRAY.name,version=v)))
            git(remote,"add",".")
            git(remote,"-c","user.email=test@example.invalid","-c","user.name=test","commit","-m",v)
            return git(remote,"rev-parse","HEAD")
        old = commit("0.9.0")
        git(self.home,"clone",remote.as_uri(),str(source))
        sha = commit(self.release["latestTray"])
        self.release["sha"] = sha
        self.u.update(ROOT=source/"plugins"/TRAY.name, INSTALLED=self.home/"absent")
        install = self.u["install"]
        with self.assertRaisesRegex(ValueError,"checkout"):
            install("tray",sha)
        self.u.update(ORIGIN=remote.as_uri())
        dirty = source/"local.txt"
        dirty.write_text("preserve")
        with self.assertRaisesRegex(ValueError,"checkout"):
            install("tray",sha)
        self.assertEqual(old,git(source,"rev-parse","HEAD"))
        dirty.unlink()
        install("tray",sha)
        self.assertEqual(sha,git(source,"rev-parse","HEAD"))
        with self.assertRaisesRegex(ValueError,"tray"):
            install("tray",sha)

    def test_policy_and_conflict(self):
        m = runpy.run_path(str(TRAY/"manager.py"))["manage"].__globals__
        m["startup"] = Mock(return_value=False)
        def call(action, **args):
            return m["manage"](self.home,CORE/"dashboard.py",action,args)
        original = call("settings")
        values = dict(original["options"], archive=False, days=21, automatic=False)
        payload = dict(options=values,optionsRevision=original["optionsRevision"])
        self.assertTrue(call("save",**payload)["saved"])
        self.assertEqual(values,call("boot")["options"])
        self.assertIn("error",call("save",**payload))
        current = call("settings")
        payload.update(options=dict(values,percent=100),optionsRevision=current["optionsRevision"])
        with self.assertRaises(ValueError):
            call("save",**payload)
        payload.update(options=dict(values,archive=True),changeLimit=True,revision="stale",amount="auto",window=123456)
        self.assertIn("error",call("save",**payload))
        self.assertEqual(values,call("boot")["options"])
        self.assertFalse((self.home/"config.toml").exists())
        self.assertTrue(all(not c.args for c in m["startup"].call_args_list))
