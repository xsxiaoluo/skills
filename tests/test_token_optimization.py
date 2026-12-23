"""只用合成事件和隔离目录验证提醒，不启动系统通知或模型调用。"""

from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/token-optimization/scripts"
sys.path.insert(0, str(SCRIPTS))
import context_reminder
import register_hooks
import uncached_alert


class ReminderTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.event = dict(session_id="first", turn_id="turn", hook_event_name="PostModelRequest",
                          status="completed", kind="sampling")
        self.process = self.enterContext(patch.object(uncached_alert.subprocess, "Popen"))

    def request(self, total, cached, **changes):
        usage = dict(input_tokens=total, cached_input_tokens=cached)
        event = dict(self.event, token_usage=usage, **changes)
        self.process.reset_mock()
        uncached_alert.handle(event, self.home, register_hooks.DEFAULTS["cache"])
        context_reminder.handle(event, self.home, register_hooks.DEFAULTS["context"])
        if self.process.called:
            self.process.assert_called_once()
            return self.process.call_args.args[0][-2]

    def stop(self, turn="turn"):
        with redirect_stdout(io.StringIO()) as output:
            context_reminder.handle(dict(self.event, hook_event_name="Stop", turn_id=turn), self.home,
                                    register_hooks.DEFAULTS["context"])
        if output.getvalue():
            return json.loads(output.getvalue())["systemMessage"]

    def test_zero_and_recovery(self):
        self.assertIsNone(self.request(250000, 0))
        self.request(100000, 90000)
        self.assertEqual(self.request(50000, 0), "notice")
        self.assertEqual(self.request(50000, 0), "alert")
        self.assertIn("上次命中率 0.0%", self.process.call_args.args[0][-3])
        self.request(100000, 99000)
        self.assertIsNone(self.request(49999, 0))
        self.request(100000, 99000)
        self.assertEqual(self.request(100000, 0), "alert")
        self.assertIn("普通请求", self.process.call_args.args[0][-3])
        self.assertIn("上次命中率 99.0%", self.process.call_args.args[0][-3])

    def test_nonzero(self):
        self.assertIsNone(self.request(200000, 100001))
        self.assertEqual(self.request(200000, 100000), "notice")
        self.assertEqual(self.request(200000, 100000), "alert")
        self.assertIsNone(self.request(200000, 199999))
        self.assertEqual(self.request(250000, 50000), "alert")
        self.assertIsNone(self.request(50000, 0))
        self.assertEqual(self.request(200000, 100000), "notice")

    def test_unknown_and_isolation(self):
        self.request(160000, 159999)
        self.assertIsNone(self.request(160000, 0, session_id="second"))
        self.assertIsNone(self.request(160000, 0, status="failed"))
        self.assertIsNone(self.request(160000, 0, status="cancelled"))
        self.assertIsNone(self.request(160000, 0, kind=None))
        self.assertEqual(self.request(160000, 0), "alert")
        self.assertIsNone(self.request(160000, None))
        self.assertIsNone(self.request(160000, 0))

    def test_compaction(self):
        for kind in ("foreground_compaction", "background_compaction"):
            self.request(120000, 119000)
            self.assertIsNone(self.request(280000, 0, kind=kind))
            self.request(0, None, hook_event_name="PostCompact")
            state = json.loads((self.home / "uncached-alert/first.json").read_text())
            self.assertEqual(state["last_compaction"]["kind"], kind)
            self.assertIsNone(self.request(180000, 0))
            self.assertIsNone(self.request(70000, 0))

    def test_context(self):
        config = self.home / "config.toml"
        config.write_text("model_auto_compact_token_limit = 100_000\n")
        self.request(59999, 0)
        self.assertIsNone(self.stop())
        self.request(60000, 59000)
        self.assertIsNone(self.stop("different"))
        self.assertIn("60% 档", self.stop())
        self.assertIsNone(self.stop())
        self.request(85000, 84000)
        self.assertIn("85% 档", self.stop())
        self.request(75000, 74000)
        self.assertIsNone(self.stop())
        self.request(0, None, hook_event_name="PostCompact")
        self.assertIsNone(self.stop())
        self.request(75000, 74000)
        self.assertIn("75% 档", self.stop())
        config.write_text('profile = "dev"\n[profiles.dev]\nmodel_auto_compact_token_limit = 125000\n')
        self.assertIn("125,000", self.stop())
        config.write_text('model_auto_compact_token_limit = 80000\n'
                          'model_auto_compact_token_limit_scope = "body_after_prefix"\n')
        self.assertIsNone(self.stop())
        config.write_text("")
        self.assertIsNone(self.stop())

    def test_registration(self):
        path = self.home / "hooks.json"
        entry = {"hooks": [{"type": "command", "command": "existing"}]}
        path.write_text(json.dumps({"description": "keep", "hooks": {"Stop": [entry]}}))
        original = path.read_bytes()

        def run(*args):
            with patch.dict(os.environ, CODEX_HOME=str(self.home)), patch.object(sys, "platform", "darwin"), \
                    patch.object(sys, "argv", ["register_hooks.py", *args]), redirect_stdout(io.StringIO()):
                register_hooks.main()

        run("cache", "context")
        self.assertEqual(original, path.read_bytes())
        run("cache", "--apply")
        self.assertEqual(json.loads(path.read_bytes())["hooks"]["Stop"], [entry])
        run("context", "--apply")
        both = path.read_bytes()
        config = json.loads(both)
        self.assertEqual(config["description"], "keep")
        self.assertEqual(config["hooks"]["Stop"][0], entry)
        for name in ("PostModelRequest", "PostCompact", "Stop"):
            self.assertEqual(len(config["hooks"][name]), 2 if name == "Stop" else 1)
        run("context", "cache", "--apply")
        self.assertEqual(both, path.read_bytes())


if __name__ == "__main__":
    unittest.main()
