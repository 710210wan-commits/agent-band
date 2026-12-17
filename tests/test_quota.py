import io
import json
import os
import subprocess
import sys
from types import SimpleNamespace
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from threading import Event
from unittest.mock import MagicMock, patch

from scripts import probe, quota

FUTURE = 2208988800  # 2040-01-01 UTC
CODEX = {"primary": {"windowDurationMins": 10080, "usedPercent": 36, "resetsAt": FUTURE}}
KIMI = {"usages": {"limit_5h": {"used_ratio": 0.0134, "reset_time": "2040-01-01T00:00:00Z"},
                   "limit_7d": {"used_ratio": 0.0027, "reset_time": "2040-01-02T00:00:00Z"}}}


class QuotaTests(unittest.TestCase):
    def test_codex_uses_own_pool_and_strict_warning_threshold(self):
        bucket = dict(CODEX, secondary={"windowDurationMins": 300, "usedPercent": 81,
                                         "resetsAt": FUTURE})
        rows = quota.codex_windows({"rateLimitsByLimitId": {"other": {}, "codex": bucket}})
        self.assertEqual([r["minutes"] for r in rows], [10080, 300])
        self.assertEqual([r["remaining_pct"] for r in rows], [64, 19])
        self.assertTrue(rows[1]["low"])
        exact = dict(CODEX["primary"], usedPercent=80)
        self.assertFalse(quota.codex_windows({"rateLimits": {"primary": exact}})[0]["low"])

    def test_kimi_prefers_precise_ratios_and_never_invents_a_week(self):
        rows = quota.kimi_windows(dict(KIMI, usage={"remaining": "100"}))
        self.assertEqual([r["remaining_pct"] for r in rows], [98.66, 99.73])
        self.assertEqual(rows[0]["resets_at"], "2040-01-01T08:00:00+08:00")
        single = {"usages": {"limit_5h": {"used_ratio": 1, "reset_time": "2040-01-01T00:00:00Z"}}}
        self.assertEqual(len(quota.kimi_windows(single)), 1)
        self.assertTrue(quota.kimi_windows(single)[0]["low"])

    def test_missing_expired_or_malformed_values_never_mean_full_quota(self):
        for value in (None, False, -1, 1.5, "0", float("nan")):
            with self.subTest(value=value):
                row = quota.kimi_windows({"usages": {"limit_5h": {"used_ratio": value}}})[0]
                self.assertIsNone(row["remaining_pct"])
                self.assertFalse(row["low"])
        stale = dict(CODEX["primary"], resetsAt=1)
        self.assertIsNone(quota.codex_windows({"rateLimits": {"primary": stale}})[0]["remaining_pct"])

    def test_failure_is_isolated_and_never_prints_exception_body(self):
        with patch.object(quota, "read_codex", side_effect=TimeoutError("sensitive message")), \
             patch.object(quota, "read_kimi", return_value=KIMI):
            report = quota.collect()
        self.assertEqual(report["codex"]["status"], "unknown")
        self.assertEqual(report["kimi"]["status"], "ok")
        self.assertEqual(report["antigravity"]["status"], "not_connected")
        self.assertIn("未知", quota.render(report))
        self.assertNotIn("sensitive message", json.dumps(report))

    def test_partial_responses_preserve_alerts_and_strict_boundary(self):
        data = {"usages": {"limit_5h": dict(KIMI["usages"]["limit_5h"], used_ratio=0.800000001),
                           "limit_7d": "invalid"}}
        with patch.object(quota, "read_codex", return_value={"rateLimits": dict(CODEX, secondary=[])}), \
             patch.object(quota, "read_kimi", return_value=data):
            report = quota.collect()
        for provider in ("codex", "kimi"):
            self.assertEqual(report[provider]["status"], "partial")
        self.assertTrue(report["kimi"]["windows"][0]["low"])
        self.assertIn("低于 20%", quota.render(report))
        self.assertNotIn("20.00%", quota.render(report))

    def test_stalled_kimi_cannot_erase_codex_result(self):
        release = Event()
        try:
            with patch.object(quota, "read_codex", return_value={"rateLimits": CODEX}), \
                 patch.object(quota, "read_kimi", side_effect=lambda: release.wait(2) and KIMI):
                report = quota.collect(timeout=0.05)
                self.assertEqual(report["codex"]["status"], "ok")
                self.assertEqual(report["kimi"]["status"], "unknown")
        finally:
            release.set()

    def test_app_server_environment_excludes_provider_keys(self):
        names = {"MOONSHOT_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CUSTOM_API_KEY"}
        with patch.dict(os.environ, dict.fromkeys(names, "dummy")):
            self.assertTrue(names.isdisjoint(quota.child_env()))

    def test_kimi_credentials_cannot_follow_redirects(self):
        self.assertIsNone(quota.NoRedirect().redirect_request(
            None, None, 302, "moved", {}, "https://other.invalid/"))

    def test_missing_pool_and_bad_rpc_do_not_fall_back_to_other_limits(self):
        self.assertEqual(quota.codex_windows({"rateLimitsByLimitId": {"other": CODEX},
                                               "rateLimits": CODEX}), [])
        with self.assertRaises(RuntimeError):
            quota.rpc(['{"id": 1, "error": {}}'], io.StringIO())

    def test_rpc_ignores_notifications_and_reads_limits_only(self):
        wire = io.StringIO()
        messages = [json.dumps(m) for m in (
            {"id": 1, "result": {}}, {"method": "account/rateLimits/updated"},
            {"id": 2, "result": {"rateLimits": CODEX}})]
        self.assertEqual(quota.rpc(messages, wire), {"rateLimits": CODEX})
        methods = [json.loads(s)["method"] for s in wire.getvalue().splitlines()]
        self.assertEqual(methods, ["initialize", "initialized", "account/rateLimits/read"])

    def test_codex_uses_its_own_directory_and_closes_stdin_before_wait(self):
        binary = str(Path.home() / "DesktopApp/codex.exe")
        proc = MagicMock()
        proc.stdout = ['{"id":1,"result":{}}', '{"id":2,"result":{}}']
        with patch.object(quota, "desktop_cli", return_value=binary), \
             patch.object(subprocess, "Popen") as popen:
            popen.return_value.__enter__.return_value = proc
            quota.read_codex()
            self.assertEqual(Path(popen.call_args.kwargs["cwd"]), Path(binary).parent)
            proc.stdin.close.assert_called_once()
            proc.wait.assert_called_once()


class ProbeQuotaTests(unittest.TestCase):
    def run_probe(self, mode, result=0):
        runtime = SimpleNamespace(argv=["probe.py", mode], flags=SimpleNamespace(utf8_mode=1))
        with patch.object(probe, "sys", runtime), patch.object(sys, "argv", runtime.argv), \
             patch.object(probe, "clean_environment"), \
             patch.object(probe, "desktop_cli", return_value="unused"), \
             patch.object(probe.adapters, "register_adapter"), \
             patch.object(probe.cli, "main", side_effect=lambda args: result), \
             patch.object(probe, "refresh_quota") as refresh:
            self.assertEqual(probe.main(), result)
            return [call.args[0] for call in refresh.call_args_list]

    def test_only_live_refreshes_even_on_failure(self):
        self.assertEqual(self.run_probe("--live", 3), ["审查前", "审查后"])
        self.assertEqual(self.run_probe("--mock"), [])
        self.assertEqual(self.run_probe("--validate"), [])

    def test_timeout_does_not_break_review_or_print_secrets(self):
        messages = io.StringIO()
        with patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("private", 1)), \
             redirect_stderr(messages):
            probe.refresh_quota("审查前")
        self.assertIn("未知", messages.getvalue())
        self.assertNotIn("private", messages.getvalue())

    def test_closed_diagnostics_stream_is_nonfatal(self):
        with patch.object(subprocess, "run", return_value=SimpleNamespace(stdout="test")), \
             patch.object(sys.stderr, "write", side_effect=BrokenPipeError):
            probe.refresh_quota("审查后")
