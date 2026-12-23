"""在隔离的 CODEX_HOME 回放生成的脚本，不发送实际系统通知。"""

from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/token-optimization/scripts"
REGISTER = str(SCRIPTS / "register_hooks.py")


class TokenHooksTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.config = self.home / "token-optimization-hooks.json"
        self.hooks = self.home / "hooks.json"
        self.entry = self.home / "context-handoff-hook.py"
        self.toml = self.home / "config.toml"
        self.toml.write_text("model_provider='custom'\n[model_providers.custom]\nrequires_openai_auth=false\n")
        self.enterContext(patch.dict(os.environ, CODEX_HOME=str(self.home)))
        self.enterContext(patch.object(sys, "platform", "darwin"))
        self.enterContext(patch.object(sys, "dont_write_bytecode", True))
        self.enterContext(patch.object(sys, "path", [str(self.home), *sys.path]))
        self.enterContext(patch.dict(sys.modules))
        self.popen = self.enterContext(patch("subprocess.Popen"))

    def register(self, *args):
        out = io.StringIO()
        with patch.object(sys, "argv", [REGISTER, *args]), redirect_stdout(out):
            runpy.run_path(REGISTER, run_name="__main__")
        return out.getvalue()

    def change(self, group, **options):
        config = json.loads(self.config.read_text())
        config[group].update(options)
        self.config.write_text(json.dumps(config))
        self.register("--apply")

    def send(self, total=100000, cached=0, session="alpha", hook="PostModelRequest", **extra):
        event = dict(hook_event_name=hook, session_id=session, turn_id="turn", kind="sampling",
                     status="completed", transcript_path=str(self.home / (session + ".jsonl")),
                     token_usage=dict(input_tokens=total, cached_input_tokens=cached))
        transcript = Path(event["transcript_path"])
        if not transcript.exists():
            transcript.write_text(json.dumps({"type": "session_meta", "payload": {
                "session_id": session, "model_provider": "custom"}}) + "\n")
        event.update(extra)
        out = io.StringIO()
        self.popen.reset_mock()
        with patch.object(sys, "stdin", io.StringIO(json.dumps(event))), redirect_stdout(out):
            runpy.run_path(str(self.entry), run_name="__main__")
        if self.popen.called:
            self.popen.assert_called_once()
            return self.popen.call_args.args[0][-2]
        return out.getvalue().strip()

    def test_preview_adopt_existing_command_and_reapply(self):
        self.entry.write_text("# old")
        original = {"hooks": {event: [{"hooks": [{"type": "command", "command": f'python3 "{self.entry}"'}]}]
                              for event in ("PostModelRequest", "PostCompact", "Stop")}}
        original["hooks"]["Stop"].append({"hooks": [{"type": "command", "command": "other"}]})
        self.hooks.write_text(json.dumps(original))
        self.register("context", "cache", "--adopt")
        self.assertFalse(self.config.exists())
        self.assertEqual(self.entry.read_text(), "# old")
        self.register("context", "cache", "--adopt", "--apply")
        self.assertEqual(self.hooks.read_text(), json.dumps(original))
        self.assertNotIn("更新", self.register("--apply"))
        self.change("context", enabled=False)
        self.assertEqual(json.loads(self.hooks.read_text())["hooks"]["Stop"], original["hooks"]["Stop"][1:])
        self.change("cache", enabled=False)
        self.assertFalse(json.loads(self.hooks.read_text())["hooks"]["PostModelRequest"])
        self.assertEqual(self.send(250000, 1), "")

    def test_seven_zero_requests_identical_notification_and_popup(self):
        self.register("cache", "--apply")
        self.send(cached=90000)
        modes = []
        for n in range(1, 8):
            modes.append(self.send(60000))
            if n in (2, 5):
                self.assertEqual("$handoff" in self.popen.call_args.args[0][-3], n == 5)
        self.assertEqual(modes, ["notice", "alert", "", "", "alert", "", ""])
        self.send(cached=95000)
        self.assertEqual(self.send(172638), "alert")
        script, title, body, _, timeout = self.popen.call_args.args[0][-5:]
        self.assertEqual(script.count("display notification detailText with title heading"), 1)
        self.assertLess(script.index("display notification"), script.index('if item 3'))
        self.assertIn("display alert heading message detailText", script)
        self.assertIn("缓存零命中", title)
        for part in ("[alpha]", "95.0%", "0.0%", "172,638"):
            self.assertIn(part, body)
        self.assertEqual(timeout, "30")

    def test_legacy_interpreter_switch_before_reading_event(self):
        self.register("context", "--apply")
        with patch.object(sys, "version_info", (3, 9, 6)), patch.object(sys, "executable", "/old/python"), \
                patch.object(os, "execv", side_effect=SystemExit) as switch, self.assertRaises(SystemExit):
            self.send()
        self.assertEqual(switch.call_args.args[0], sys.executable)
        self.assertEqual(switch.call_args.args[1][:2], [sys.executable, str(self.entry)])

    def test_compact_first_missing_and_session_isolation(self):
        self.register("cache", "--apply")
        self.assertEqual(self.send(), "")
        self.assertEqual(self.send(), "")
        self.assertEqual(self.send(session="beta"), "")
        self.assertEqual(self.send(kind="background_compaction"), "")
        self.assertEqual(self.send(status="failed"), "")
        self.assertEqual(self.send(), "alert")

        self.assertEqual(self.send(hook="PostCompact"), "")
        self.assertEqual(self.send(), "")
        self.assertEqual(self.send(cached=None), "")
        self.assertEqual(self.send(), "")
        self.assertEqual(self.send(), "alert")

    def test_positive_cache_and_threshold_update(self):
        self.register("cache", "--init")
        self.assertFalse(self.hooks.exists())
        self.change("cache", remind_at=[1, 3], popup_from=3, uncached_notice_tokens=90000)
        self.assertEqual([self.send(cached=10000) for _ in range(4)], ["notice", "", "alert", ""])
        self.send(cached=90000)
        self.assertEqual(self.send(200001, 1), "alert")
        self.change("cache", popups=False)
        self.send(cached=90000)
        self.assertEqual(self.send(200001, 1), "notice")
        self.change("cache", zero_enabled=False, uncached_enabled=False)
        self.send(cached=90000)
        self.assertEqual(self.send(), "")
        self.assertEqual(self.send(200001, 1), "")

    def test_context_bands_legacy_state_and_compact(self):
        self.register("context", "--adopt", "--apply")
        self.toml.write_text("model_context_window=272000\nmodel_auto_compact_token_limit=230000\n" + self.toml.read_text())
        (self.home / "context-handoff").mkdir()
        (self.home / "context-handoff/alpha.json").write_text('{"warned":[60]}')
        self.send(140000)
        self.assertEqual(self.send(hook="Stop"), "")
        self.send(200000)
        self.assertEqual(self.send(hook="Stop", turn_id="other"), "")
        self.assertIn("85%", self.send(hook="Stop"))
        self.assertEqual(self.send(hook="Stop"), "")
        self.send(hook="PostCompact")
        self.change("context", bands_percent=[40, 55, 80])
        self.send(140000)
        self.assertIn("55%", self.send(hook="Stop"))

    def test_custom_zero_boundary_and_previous_rate(self):
        self.register("cache", "--init")
        self.change("cache", high_hit_percent=95, zero_notice_tokens=40000, zero_popup_tokens=70000)
        self.send(cached=94999)
        self.assertEqual(self.send(70000), "")
        self.send(cached=95000)
        self.assertEqual(self.send(39999), "")
        self.send(cached=95000)
        self.assertEqual(self.send(40000), "notice")
        self.send(cached=95000)
        self.assertEqual(self.send(70000), "alert")

    def test_invalid_config_does_not_replace_running_version(self):
        self.register("cache", "--apply")
        original = self.entry.read_bytes()
        with patch.object(sys, "stderr", io.StringIO()), self.assertRaises(SystemExit):
            self.change("cache", remind_at=[5, 2])
        self.assertEqual(self.entry.read_bytes(), original)

    def test_official_default_and_provider_switch_suppress_both_features(self):
        self.register("context", "cache", "--apply")
        original = self.toml.read_text()
        self.toml.write_text("model_auto_compact_token_limit=100000\n")
        self.assertEqual(self.send(250000, 1), "")
        self.assertFalse((self.home / "uncached-alert").exists())
        self.assertFalse((self.home / "context-reminder").exists())
        self.toml.write_text("model_auto_compact_token_limit=100000\n" + original)
        self.assertEqual(self.send(250000, 1), "alert")
        self.toml.write_text("model_provider='openai'\nmodel_auto_compact_token_limit=100000\n")
        self.assertEqual(self.send(hook="Stop"), "")
        self.assertEqual(self.send(250000, 1), "")

    def test_official_transcript_or_unknown_source_is_silent(self):
        self.register("context", "cache", "--apply")
        (self.home / "alpha.jsonl").write_text(json.dumps({"type": "session_meta", "payload": {
            "id": "alpha", "model_provider": "openai"}}))
        self.assertEqual(self.send(250000, 1), "")
        self.assertEqual(self.send(250000, 1, transcript_path=None), "")
        self.assertEqual(self.send(250000, 1, transcript_path=str(self.home / "missing")), "")
        self.assertFalse((self.home / "uncached-alert").exists())
        self.assertFalse((self.home / "context-reminder").exists())

    def test_auth_flag_official_endpoint_and_active_profile(self):
        self.register("cache", "--apply")
        self.toml.write_text("model_provider='custom'\n[model_providers.custom]\nrequires_openai_auth=true")
        self.assertEqual(self.send(250000, 1), "")
        self.toml.write_text("model_provider='custom'\n[model_providers.custom]\nbase_url='https://api.openai.com/v1'")
        self.assertEqual(self.send(250000, 1), "")
        self.toml.write_text("profile='dev'\n[profiles.dev]\nmodel_provider='custom'\n[model_providers.custom]\n"
                             "base_url='https://relay.example.org/v1'")
        self.assertEqual(self.send(250000, 1), "alert")
