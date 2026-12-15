"""Export a reviewed, offline pair. Never edit installed plugins or trust."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def export(sha, destination, *, without_pre_tool=False):
    if not re.fullmatch("[0-9a-f]{40}", sha):
        raise ValueError("Use a full commit SHA")
    target = Path(destination).resolve()
    if target.exists() or ROOT in target.parents:
        raise ValueError("Choose a new directory outside the repository")
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=ROOT)
    if git("cat-file", "-t", sha).strip() != b"commit":
        raise ValueError("Not a commit")
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        stage = Path(tmp)/"snapshot"
        for item in git("ls-tree","-rz",sha,"--","plugins",".agents/plugins/marketplace.json").split(b"\0"):
            if not item:
                continue
            metadata, raw = item.split(b"\t",1)
            mode, kind, blob = metadata.decode().split()
            path = stage/raw.decode()
            if (mode not in ("100644","100755") or kind!="blob" or stage not in path.resolve().parents
                    or b"\\" in raw or b":" in raw or ".." in path.parts or ".git" in path.parts):
                raise ValueError("Unexpected tree entry")
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(git("cat-file","blob",blob))
        pair = {"commit":sha}
        for key in ("context-notifier","context-notifier-tray"):
            root = stage/"plugins"/key
            pair[key] = json.loads((root/"plugin.json").read_bytes())["version"]
        if b"PINNED.json" not in (root/"updates.py").read_bytes():
            raise ValueError("Choose a revision with pinned update support")
        hooks = stage/"plugins/context-notifier/hooks/hooks.json"
        spec = json.loads(hooks.read_bytes())
        if without_pre_tool:
            del spec["hooks"]["PreToolUse"]
            hooks.write_text(json.dumps(spec,indent=2)+"\n",encoding="utf8")
        pair["hooks"] = list(spec["hooks"])
        (root/"PINNED.json").write_text(json.dumps(pair,indent=2)+"\n",encoding="utf8")
        (stage/".agents/plugins/marketplace.json").stat()
        stage.rename(target)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("commit")
    parser.add_argument("destination")
    parser.add_argument("--without-pre-tool",action="store_true")
    args = parser.parse_args()
    export(args.commit,args.destination,without_pre_tool=args.without_pre_tool)
