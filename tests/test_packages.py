"""The UI may depend on the core, but an installed hook never loads tray code."""
import json
from pathlib import Path
import runpy
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "plugins/context-notifier"
TRAY = ROOT / "plugins/context-notifier-tray"
resolve_dashboard = runpy.run_path(str(TRAY / "tray.pyw"))["dashboard_path"]


class PackageTests(unittest.TestCase):
    def test_independent_packages(self):
        catalog = json.loads((ROOT / ".agents/plugins/marketplace.json").read_text(encoding="utf8"))
        paths = {entry["name"]: entry["source"]["path"] for entry in catalog["plugins"]}
        for package in [CORE, TRAY]:
            info = json.loads((package / "plugin.json").read_text(encoding="utf8"))
            self.assertEqual(ROOT / paths[info["name"]], package)
            self.assertEqual("hooks" in info["extensions"]["com.openai"], package == CORE)
        self.assertFalse((TRAY / "hooks").exists())
        self.assertFalse((CORE / "tray.pyw").exists())
        self.assertEqual(resolve_dashboard(TRAY), CORE / "dashboard.py")

    def test_standalone_tray_uses_installed_core(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            with self.assertRaises(RuntimeError):
                resolve_dashboard(TRAY, home)
            core = home / "plugins/cache/context-notifier-local/context-notifier/local"
            core.mkdir(parents=True)
            (core / "plugin.json").write_bytes((CORE / "plugin.json").read_bytes())
            (core / "dashboard.py").touch()
            self.assertEqual(resolve_dashboard(TRAY, home), core / "dashboard.py")

    def test_installed_packages(self):
        with tempfile.TemporaryDirectory() as tmp:
            tray = Path(tmp) / TRAY.name / "local"
            core = Path(tmp) / CORE.name / "local"
            core.mkdir(parents=True)
            with self.assertRaises(RuntimeError):
                resolve_dashboard(tray)
            dashboard = core / "dashboard.py"
            dashboard.touch()
            for version in ("0.6.2", "0.6.3", "0.6.4", "0.7.0", "0.7.1", "0.7.2", "0.7.3", "0.8.0", "0.9.0", "0.10.0", "0.10.1"):
                (core / "plugin.json").write_text(json.dumps(dict(name=CORE.name, version=version)))
                if version == "0.6.2":
                    with self.assertRaises(RuntimeError):
                        resolve_dashboard(tray)
                else:
                    self.assertEqual(resolve_dashboard(tray), dashboard)
