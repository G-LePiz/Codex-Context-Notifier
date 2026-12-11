import concurrent.futures
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins" / "context-notifier"


class HookTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.log = self.root / "chat.jsonl"
        self.config = self.root / "config.toml"
        self.config.write_text("model_auto_compact_token_limit = 400000\n")

    def sample(self, used):
        info = {"last_token_usage": {"total_tokens": used}, "total_token_usage": {"total_tokens": 9000000},
                "model_context_window": 475000}
        with self.log.open("ab") as stream:
            record = {"timestamp": datetime.now(timezone.utc).isoformat(), "type": "event_msg",
                      "payload": {"type": "token_count", "info": info}}
            stream.write(json.dumps(record).encode() + b"\n")

    def output(self, name, **extra):
        event = dict(session_id="main", hook_event_name=name, cwd=str(self.root),
                     transcript_path=str(self.log), model="example", trigger="auto")
        result = subprocess.run(
            [sys.executable, "-I", PLUGIN / "hooks/notify.py"], check=True,
            input=json.dumps(event | extra), capture_output=True, text=True,
            env=os.environ | {"CODEX_HOME": str(self.root), "PLUGIN_DATA": str(self.root / "data")})
        self.assertEqual(result.stderr, "")
        return json.loads(result.stdout) if result.stdout else {}

    def fire(self, name, **extra):
        return self.output(name, **extra).get("systemMessage")

    def test_status_and_warning_share_boundary(self):
        self.config.write_text("model_auto_compact_token_limit = 400001")
        self.sample(360000)
        self.assertIn("오늘은 보관하지 않습니다", self.fire("UserPromptSubmit", prompt="안녕"))
        self.assertEqual(self.output("UserPromptSubmit", prompt="토큰 현황 기능 설명"), {})
        def query():
            return self.output("UserPromptSubmit", prompt="토큰 현황")
        first = query()
        self.assertNotIn("systemMessage", first)
        reply = first["hookSpecificOutput"]
        self.assertEqual(reply["hookEventName"], "UserPromptSubmit")
        for value in ("360,000", "360,001", "400,001"):
            self.assertIn(value, reply["additionalContext"])
        self.sample(360001)
        self.assertIn("systemMessage", query())
        self.assertEqual(set(query()), {"hookSpecificOutput"})
        self.fire("PostCompact")
        self.assertIn("최근 측정값 없음", query()["hookSpecificOutput"]["additionalContext"])
        self.sample(370000)
        self.assertNotIn("systemMessage", query())
        self.sample(300000)
        query()
        self.sample(370000)
        self.assertIn("systemMessage", query())

    def test_status_missing_measurements(self):
        def report():
            return self.output("UserPromptSubmit", prompt="토큰 현황")["hookSpecificOutput"]["additionalContext"]
        self.assertIn("최근 측정값 없음", report())
        self.assertIn("360,000", report())
        self.config.write_text('model_auto_compact_token_limit_scope = "body_after_prefix"')
        self.sample(12345)
        self.assertIn("12,345", report())
        self.assertIn("추정할 수 없음", report())

    def test_two_cycles(self):
        self.sample(359999)
        self.assertIsNone(self.fire("Stop"))
        self.sample(360000)
        self.assertIn("400,000", self.fire("PreToolUse"))
        self.assertIsNone(self.fire("UserPromptSubmit"))
        self.assertIsNone(self.fire("PreCompact"))
        self.assertIn("완료", self.fire("PostCompact"))
        self.assertIsNone(self.fire("Stop"))  # pre-compaction sample is still on disk
        self.sample(410000)
        self.assertIsNone(self.fire("Stop"))
        self.assertIsNone(self.fire("PreCompact"))
        self.sample(360000)
        self.assertIsNone(self.fire("UserPromptSubmit"))
        self.sample(359999)
        self.assertIsNone(self.fire("Stop"))
        self.assertIsNone(self.fire("PreCompact"))
        self.sample(360000)
        self.assertIn("360,000", self.fire("Stop"))
        self.assertIsNone(self.fire("UserPromptSubmit"))

    def test_crossing_between_hooks(self):
        self.sample(2000)  # This low predates compaction and cannot rearm the warning.
        self.fire("PostCompact")
        self.sample(365000)
        self.assertIsNone(self.fire("Stop"))
        self.sample(359000)
        self.sample(361000)
        with concurrent.futures.ThreadPoolExecutor(3) as pool:
            messages = list(pool.map(self.fire, ["PreToolUse"] * 3))
        self.assertEqual(sum(bool(message) for message in messages), 1)

    def test_default_window_and_project_override(self):
        self.config.write_text("")
        self.sample(405000)
        self.assertIn("450,000", self.fire("Stop"))
        project_config = self.root / ".codex"
        project_config.mkdir()
        (project_config / "config.toml").write_text("model_auto_compact_token_limit = 20000")
        self.sample(18000)
        self.assertIn("20,000", self.fire("Stop", session_id="second"))

    def test_transcript_unavailable_at_completion(self):
        self.sample(5000)
        self.fire("PostCompact", transcript_path=None)
        self.sample(380000)
        self.assertIsNone(self.fire("UserPromptSubmit"))
        self.sample(350000)
        self.sample(370000)
        self.assertIsNotNone(self.fire("Stop"))

    def test_parallel_and_subagent(self):
        self.sample(370000)
        self.assertIsNone(self.fire("Stop", agent_id="child"))
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            results = list(pool.map(self.fire, ["PreToolUse"] * 4))
        self.assertEqual(sum(bool(message) for message in results), 1)
        self.assertIsNotNone(self.fire("Stop", session_id="second"))

    def test_fallback_and_manual_compaction(self):
        self.assertIsNone(self.fire("UserPromptSubmit"))
        self.assertIsNone(self.fire("PreCompact", trigger="manual"))
        self.assertIn("시작", self.fire("PreCompact"))
        self.assertIsNone(self.fire("PreCompact"))
        self.assertIn("완료", self.fire("PostCompact", trigger="manual"))
        self.config.write_text('model_auto_compact_token_limit_scope = "body_after_prefix"')
        self.sample(495000)
        self.assertIsNone(self.fire("Stop"))
        self.assertIsNone(self.fire("PreCompact"))

    def test_hook_registration(self):
        market = json.loads((ROOT / ".agents/plugins/marketplace.json").read_text(encoding="utf-8"))
        package = ROOT / market["plugins"][0]["source"]["path"]
        manifest = json.loads((package / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(market["plugins"][0]["name"], manifest["name"])
        hooks_path = package / manifest["extensions"]["com.openai"]["hooks"]
        hooks = json.loads(hooks_path.read_text(encoding="utf-8"))["hooks"]
        self.assertEqual(set(hooks), {"UserPromptSubmit", "Stop", "PreToolUse", "PreCompact", "PostCompact"})
        self.assertEqual(hooks["PreCompact"][0]["matcher"], "^auto$")
        if os.name == "nt":
            # Run the manifest's actual command through the Windows shell with a spaced path.
            command = hooks["PostCompact"][0]["hooks"][0]["commandWindows"]
            result = subprocess.run(command, shell=True, check=True, capture_output=True,
                                    input=b'{"session_id":"demo","hook_event_name":"PostCompact","trigger":"auto"}',
                                    env=os.environ | {"PLUGIN_ROOT": str(package), "PLUGIN_DATA": str(self.root)})
            self.assertIn("완료", json.loads(result.stdout)["systemMessage"])


if __name__ == "__main__":
    unittest.main()
