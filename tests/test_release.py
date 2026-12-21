import hashlib
import json
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch
import zipfile

RELEASE = runpy.run_path(str(Path(__file__).resolve().parents[1] / "tools/release.py"))
release = RELEASE["release"]
SHA = "a" * 40
TAG = "v1.6.0"
ZIP = "ContextNotifier-v1.6.0-pinned.zip"
SUMS = "SHA256SUMS.txt"


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.output = Path(tmp.name) / "dist"
        self.pin = {"commit": SHA, "context-notifier": TAG[1:], "context-notifier-tray": TAG[1:]}
        self.refs = {"HEAD": SHA, "refs/tags/" + TAG: SHA}
        self.newline = "\n"
        mocked = patch.dict(release.__globals__, resolve=self.refs.__getitem__, export=self.export)
        mocked.start()
        self.addCleanup(mocked.stop)

    def export(self, commit, snapshot):
        self.assertEqual(commit, SHA)
        pin = snapshot / RELEASE["PIN"]
        pin.parent.mkdir(parents=True)
        pin.write_bytes((json.dumps(self.pin) + self.newline).encode())
        (snapshot / "source").write_bytes(b"preserve\r\n")

    def test_reproducible_across_native_newlines(self):
        release("build", self.output)
        self.newline = "\r\n"
        other = self.output.parent / "second"
        release("build", other, TAG)
        release("verify", self.output, TAG)
        for name in (ZIP, SUMS):
            self.assertEqual((self.output / name).read_bytes(), (other / name).read_bytes())
        with zipfile.ZipFile(other / ZIP) as bundle:
            self.assertEqual(bundle.read("source"), b"preserve\r\n")
            self.assertEqual(json.loads(bundle.read(RELEASE["PIN"])), self.pin)

    def test_rejects_corruption_even_with_recomputed_checksum(self):
        release("build", self.output)
        (self.output / SUMS).write_bytes(b"bad")
        with self.assertRaisesRegex(ValueError, "SHA256SUMS"):
            release("verify", self.output)
        data = (self.output / ZIP).read_bytes() + b"extra"
        (self.output / ZIP).write_bytes(data)
        (self.output / SUMS).write_bytes(f"{hashlib.sha256(data).hexdigest()}  {ZIP}\n".encode())
        with self.assertRaisesRegex(ValueError, "zip"):
            release("verify", self.output)

    def test_never_overwrites_existing_outputs(self):
        self.output.mkdir()
        (self.output / SUMS).write_bytes(b"keep")
        with self.assertRaises(ValueError):
            release("build", self.output)
        self.assertEqual((self.output / SUMS).read_bytes(), b"keep")
        self.assertFalse((self.output / ZIP).exists())

    def test_tag_must_be_stable_and_match_commit_and_version(self):
        self.refs["refs/tags/v1.6.1"] = SHA
        self.refs["refs/tags/" + TAG] = "b" * 40
        for tag in ("v1.6.0-rc1", "../HEAD", TAG, "v1.6.1"):
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                release("build", self.output, tag)
        self.assertFalse(self.output.exists())

    def test_rejects_wrong_commit_and_mixed_or_unsafe_versions(self):
        for change in ({"commit": "b" * 40}, {"context-notifier": "1.6.1"},
                       {"context-notifier": "../", "context-notifier-tray": "../"}):
            with patch.dict(self.pin, change), self.assertRaises(ValueError):
                release("build", self.output)
        self.assertFalse(self.output.exists())
