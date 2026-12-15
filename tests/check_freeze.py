"""Windows offline integration check, after committing the candidate."""
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile

root=Path(__file__).resolve().parents[1]
sha=subprocess.check_output(["git","rev-parse","HEAD"],cwd=root,text=True).strip()
export=runpy.run_path(str(root/"tools/freeze.py"))["export"]
with tempfile.TemporaryDirectory() as folder:
    for count in [4,5]:
        base=Path(folder)/str(count)
        home=Path(folder)/("home"+str(count))
        home.mkdir()
        export(sha,base,without_pre_tool=count==4)
        tray=base/"plugins/context-notifier-tray"
        core=base/"plugins/context-notifier"
        manifest=json.loads((tray/"PINNED.json").read_bytes())
        assert not (base/".git").exists() and manifest["commit"]==sha
        hooks=json.loads((core/"hooks/hooks.json").read_bytes())["hooks"]
        assert len(hooks)==count and ("PreToolUse" in hooks)==(count==5)
        env=dict(os.environ,CODEX_HOME=str(home),LOCALAPPDATA=str(home),APPDATA=str(home),
                 PLUGIN_DATA=str(home/"plugin-data"),PLUGIN_ROOT=str(core))
        for mode in ("auto","manual"):
            info=json.loads(subprocess.check_output([sys.executable,"-I","-B",tray/"updates.py",mode,
                                                     core/"dashboard.py"],env=env))
            assert "고정" in info["error"]
        path=home/"test.jsonl"
        path.write_bytes(b'{"type":"event_msg","payload":{"type":"token_count","info":{"last_token_usage":{"total_tokens":380000},"model_context_window":475000}}}\n')
        (home/"config.toml").write_text("model_auto_compact_token_limit = 400000\n")
        for name in ["UserPromptSubmit"]+["PreToolUse"]+["Stop","PreCompact","PostCompact"]:
            if name not in hooks:
                continue
            event=dict(session_id="fixture",cwd=str(home),transcript_path=str(path),trigger="auto",
                       hook_event_name=name,prompt="test")
            result=subprocess.check_output(hooks[name][0]["hooks"][0]["commandWindows"],
                input=json.dumps(event).encode(),env=env,timeout=10)
            if name=="PreToolUse":
                (home/"tool-ran").touch()
            if name=="PostCompact":
                assert "완료" in json.loads(result)["systemMessage"]
        assert (home/"tool-ran").exists()==(count==5)
        try:
            export(sha,base)
        except ValueError:
            pass
        else:
            raise AssertionError("overwrote snapshot")
        print("verified",count,"hooks",manifest)
