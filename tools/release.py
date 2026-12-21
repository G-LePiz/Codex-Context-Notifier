"""Build or verify the pinned release from HEAD, optionally requiring its stable tag."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import runpy
import subprocess
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
export = runpy.run_path(str(ROOT / "tools/freeze.py"))["export"]
VERSION = r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}"
PIN = "plugins/context-notifier-tray/PINNED.json"


def resolve(ref):
    return subprocess.check_output(
        ["git", "rev-parse", "--verify", ref + "^{commit}"], cwd=ROOT, text=True
    ).strip()


def archive(snapshot, commit, tag):
    pin = json.loads((snapshot / PIN).read_bytes())
    version = pin["context-notifier"]
    if pin["commit"] != commit or pin["context-notifier-tray"] != version or not re.fullmatch(VERSION, version):
        raise ValueError("Expected matching stable plugin versions and commit")
    if tag is not None and tag != "v" + version:
        raise ValueError("Tag does not match plugin versions")

    # Fixed timestamps, modes, ordering and uncompressed bytes avoid OS/zlib drift.
    output = io.BytesIO()
    files = sorted(p.relative_to(snapshot).as_posix() for p in snapshot.rglob("*") if p.is_file())
    with zipfile.ZipFile(output, "w") as bundle:
        for name in files:
            entry = zipfile.ZipInfo(name)
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            data = (snapshot / name).read_bytes()
            if name == PIN:  # freeze writes native newlines for this generated file.
                data = data.replace(b"\r\n", b"\n")
            bundle.writestr(entry, data)
    return f"ContextNotifier-v{version}-pinned.zip", output.getvalue()


def artifacts(commit, tag):
    with tempfile.TemporaryDirectory() as folder:
        snapshot = Path(folder) / "snapshot"
        export(commit, snapshot)
        name, payload = archive(snapshot, commit, tag)
    digest = hashlib.sha256(payload).hexdigest()
    return {name: payload, "SHA256SUMS.txt": f"{digest}  {name}\n".encode("ascii")}


def release(action, output, tag=None):
    commit = resolve("HEAD")
    if tag is not None and (not re.fullmatch("v" + VERSION, tag) or resolve("refs/tags/" + tag) != commit):
        raise ValueError("Expected a stable release tag pointing to HEAD")
    expected = artifacts(commit, tag)
    if output.is_symlink() or getattr(output, "is_junction", lambda: False)():
        raise ValueError("Choose a regular output directory")
    if action == "build":
        output.mkdir(parents=True, exist_ok=True)
        if any(output.iterdir()):
            raise ValueError("Build requires an empty output directory")
        for name, payload in expected.items():
            with (output / name).open("xb") as stream:
                stream.write(payload)
    # Compare to a fresh export, never trust a checksum shipped beside an altered ZIP.
    if {p.name for p in output.iterdir()} != set(expected):
        raise ValueError("Unexpected release file set")
    for name, payload in expected.items():
        path = output / name
        if (path.is_symlink() or not path.is_file() or path.stat().st_size != len(payload)
                or path.read_bytes() != payload):
            raise ValueError(f"Release mismatch for {name}")
    return commit, expected["SHA256SUMS.txt"].decode("ascii").strip()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["build", "verify"])
    parser.add_argument("--output", type=Path, required=True, help="Dedicated release directory")
    parser.add_argument("--tag", help="Require the specified local Git tag at HEAD")
    args = parser.parse_args()
    try:
        print(*release(args.action, args.output, args.tag), sep="\n")
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))
