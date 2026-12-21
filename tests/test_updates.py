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
        self.home = Path(tmp.name).resolve()
        self.u = runpy.run_path(str(TRAY/"updates.py"))["install"].__globals__
        def next_patch(package):
            version = json.loads((package/"plugin.json").read_bytes())["version"]
            prefix, patch = version.rsplit(".", 1)
            return f"{prefix}.{int(patch)+1}"
        self.release = dict(sha="a"*40, latestCore=next_patch(CORE), latestTray=next_patch(TRAY))
        self.release["tag"]="v"+self.release["latestTray"]
        self.u.update(APP=self.home, HOME=self.home, latest=Mock(return_value=self.release))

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
        git(remote,"-c","user.email=test@example.invalid","-c","user.name=test","tag","-a",self.release["tag"],"-m","stable")
        commit("9.9.9")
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
        with patch.dict(self.u,snapshot=Mock(side_effect=OSError("full"))):
            with self.assertRaises(OSError):
                install("tray",sha)
        self.assertEqual(old,git(source,"rev-parse","HEAD"))
        with self.assertRaises(self.u["Reverted"]):
            install("tray",sha,Mock(side_effect=RuntimeError("startup")))
        self.assertEqual(old,git(source,"rev-parse","HEAD"))
        backup=install("tray",sha)
        self.assertEqual("0.9.0",self.u["local"](backup/"tray",TRAY.name))
        self.assertEqual(old,json.loads((backup/"restore.json").read_bytes())["previous"][str(source)])
        self.assertEqual(sha,git(source,"rev-parse","HEAD"))
        with self.assertRaisesRegex(ValueError,"tray"):
            install("tray",sha)

    def test_stable_release_selection(self):
        latest = runpy.run_path(str(TRAY/"updates.py"))["latest"]
        meta = dict(tag_name="v1.0.2",draft=False,prerelease=False)
        for bad in [dict(draft=True),dict(prerelease=True),dict(tag_name="v1.0.2-beta")]:
            with patch.dict(latest.__globals__,get=Mock(return_value={**meta,**bad})):
                with self.assertRaises(ValueError):
                    latest()
        get=Mock(side_effect=[meta,{"sha":"a"*40},dict(name=CORE.name,version="1.0.0"),
                              dict(name=TRAY.name,version="1.0.2")])
        with patch.dict(latest.__globals__,get=get):
            self.assertEqual(latest()["tag"],"v1.0.2")
        self.assertTrue(get.call_args_list[0].args[0].endswith("/releases/latest"))
        self.assertTrue(get.call_args_list[1].args[0].endswith("/commits/v1.0.2"))

    def test_live_database_snapshot(self):
        import sqlite3
        from contextlib import closing
        folder=self.home/"plugins/data/context-notifier-context-notifier-local"
        folder.mkdir(parents=True)
        self.u.update(INSTALLED=self.home/"missing")
        with closing(sqlite3.connect(folder/"archive.sqlite3")) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE test(x)")
            db.execute("INSERT INTO test VALUES(42)")
            db.commit()
            backup=self.u["snapshot"]()
            db.execute("INSERT INTO test VALUES(99)")
            db.commit()
            with closing(sqlite3.connect(backup/"data/archive.sqlite3")) as copy:
                self.assertEqual(copy.execute("SELECT x FROM test").fetchall(),[(42,)])
            self.assertEqual(db.execute("SELECT count(*) FROM test").fetchone()[0],2)

    @unittest.skipUnless(shutil.which("git"),"Git required")
    def test_combined_failure_restores_both_checkouts_and_cache(self):
        git=self.u["git"]
        remote=self.home/"remote"
        remote.mkdir()
        git(remote,"init","-b","main")
        def commit(v):
            for name in (CORE.name,TRAY.name):
                folder=remote/"plugins"/name
                folder.mkdir(parents=True,exist_ok=True)
                (folder/"plugin.json").write_text(json.dumps(dict(name=name,version=v)))
            git(remote,"add",".")
            git(remote,"-c","user.email=test@example.invalid","-c","user.name=test","commit","-m",v)
            return git(remote,"rev-parse","HEAD")
        old=commit("1.0.0")
        market=self.home/"market"
        tray=self.home/"TraySource"
        for path in (market,tray):
            git(self.home,"clone",remote.as_uri(),str(path))
        cache=self.home/"cache/local"
        shutil.copytree(market/"plugins"/CORE.name,cache)
        sha=commit("1.0.2")
        git(remote,"tag","v1.0.2")
        self.release.update(sha=sha,tag="v1.0.2",latestCore="1.0.2",latestTray="1.0.2")
        command=self.u["command"]
        def cli(*args):
            if args[0]=="git":
                return command(*args)
            if "list" in args:
                return json.dumps(dict(marketplaces=[dict(name="context-notifier-local",root=str(market))]))
            self.assertEqual(args[1:3],("plugin","add"))
            shutil.copy2(market/"plugins"/CORE.name/"plugin.json",cache)
        self.u.update(ROOT=tray/"plugins"/TRAY.name,INSTALLED=cache,ORIGIN=remote.as_uri(),command=cli)
        import os
        with patch.dict(os.environ,CODEX_APP_RUNTIME_CLI_PATH="test-cli"):
            with self.assertRaises(self.u["Reverted"]):
                self.u["install"]("both",sha,Mock(side_effect=RuntimeError("startup")))
            for path in (market,tray):
                self.assertEqual(git(path,"rev-parse","HEAD"),old)
            self.assertEqual(self.u["local"](cache,CORE.name),"1.0.0")
            self.u["install"]("both",sha)
            self.assertEqual(self.u["local"](cache,CORE.name),"1.0.2")
            for path in (market,tray):
                self.assertEqual(git(path,"rev-parse","HEAD"),sha)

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
