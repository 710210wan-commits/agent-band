import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import trial as t


class TrialTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def test_offline_default_and_strict_cli_consent(self):
        with patch.object(t, "execute") as execute, patch.object(t.sys, "stderr", io.StringIO()), \
                patch.object(t.sys, "stdout", io.StringIO()) as out, \
                patch.object(t.model_choices, "PREFS", self.folder / "prefs"):
            with patch.object(t.sys, "argv", ["trial"]):
                self.assertEqual(t.main(), 0)
                self.assertEqual(set(json.loads(out.getvalue())), set(t.MODELS))
            for args in ["--live", "--seat gemini --live", "--seat kimi --live --host-gemini",
                         "--seat kimi --seat kimi --live", "--seat kimi --li", "--prompt secret"]:
                with patch.object(t.sys, "argv", ["trial", *args.split()]), self.assertRaises(SystemExit):
                    t.main()
            execute.assert_not_called()
            self.assertFalse(list(self.folder.iterdir()))

    def test_fixed_text_models_no_search_and_host_opt_in(self):
        with patch.object(t, "preflight", return_value=None) as check, \
                patch.object(t.pilot, "kimi_reply", return_value="BAND_OK\n") as kimi, \
                patch.object(t.pilot, "gemini_reply", return_value="BAND_OK") as gemini, \
                patch.object(t.research, "codex", return_value=("BAND_OK", 0)) as codex:
            for name in ["gemini", "anything"]:
                with self.assertRaises(ValueError):
                    t.run(name)
            check.assert_not_called()
            for name in t.MODELS:
                r = t.execute(name, self.folder, host_gemini=name == "gemini")
                self.assertEqual(r["code"], "ok")
                self.assertTrue(r["saved"] and r["attempted"])
                self.assertEqual(t.last(name, self.folder)["code"], "ok")
            codex.assert_called_once_with(t.PROMPT, False)
            for name, fn in [("kimi", kimi), ("gemini", gemini)]:
                self.assertEqual(fn.call_count, 1)
                self.assertEqual(fn.call_args.args[::2], (t.PROMPT, t.MODELS[name]))

    def test_quota_zero_blocks_unknown_allows(self):
        with patch.object(t.pilot, "preflight", return_value={"kimi": 0}) as check, \
                patch.object(t.pilot, "kimi_reply", return_value="BAND_OK") as reply:
            self.assertEqual(t.run("kimi")["code"], "exhausted")
            check.assert_called_once_with(("kimi",))
            reply.assert_not_called()
            check.return_value = {"kimi": None}
            self.assertEqual(t.run("kimi")["code"], "ok")

    def test_codex_auth_and_zero_stop_before_inference(self):
        with patch.object(t.discovery, "codex") as client, patch.object(t.quota, "sample") as sample, \
                patch.object(t.research, "codex") as ask:
            for status, code in [("missing", "codex_client"), ("unknown", "login")]:
                client.return_value = {"auth": status}
                self.assertEqual(t.run("codex")["code"], code)
            sample.assert_not_called()
            client.return_value = {"auth": "signed_in"}
            sample.return_value = {"windows": [{"remaining_pct": 100}, {"remaining_pct": 0}]}
            self.assertEqual(t.run("codex")["code"], "exhausted")
            ask.assert_not_called()

    def test_failure_diagnosis_and_output_redaction(self):
        with patch.object(t.pilot, "preflight") as check, patch.object(t.pilot, "gemini_reply") as ask:
            for cause, code in [("proxy_unverified", "proxy"), ("login_unverified", "login"),
                                ("unexpected_tools", "guard"), ("binary_changed", "agy_client")]:
                check.side_effect = t.Blocked(cause)
                r = t.run("gemini", host_gemini=True)
                self.assertEqual(r["code"], code)
                self.assertFalse(r["attempted"])
            ask.assert_not_called()
            check.side_effect = None
            check.return_value = {"gemini": None}
            ask.side_effect = ["BAND_OK private", TimeoutError(), RuntimeError("private")]
            for code in ["mismatch", "timeout", "failed"]:
                r = t.execute("gemini", self.folder, host_gemini=True)
                self.assertTrue(r["attempted"])
                self.assertEqual(r["code"], code)
                self.assertNotIn("private", json.dumps(r))
                self.assertNotIn("private", (self.folder / "trial-gemini.json").read_text())
            self.assertEqual(ask.call_count, 3)

    def test_invalid_or_linked_records_are_ignored_and_never_overwritten(self):
        path = self.folder / "trial-kimi.json"
        with patch.object(t, "preflight", return_value="kimi_key"):
            r = t.run("kimi")
            for change in [dict(code="private"), dict(model="other"), dict(text="private"), dict(at="bad")]:
                path.write_text(json.dumps(r | change))
                self.assertIsNone(t.last("kimi", self.folder))
            path.write_text(json.dumps(r))
            alias = self.folder / "alias"
            alias.hardlink_to(path)
            self.assertIsNone(t.last("kimi", self.folder))
            self.assertFalse(t.execute("kimi", self.folder)["saved"])
            self.assertEqual(json.loads(alias.read_bytes()), r)

    def test_one_failure_keeps_other_requested_trials(self):
        args = ["trial", "--live", "--seat", "kimi", "--seat", "codex"]
        with patch.object(t.sys, "argv", args), patch.object(t.sys, "stdout", io.StringIO()), \
                patch.object(t, "execute", side_effect=[dict(code="timeout"), dict(code="ok")]) as run:
            self.assertEqual(t.main(), 3)
            self.assertEqual([c.args[0] for c in run.call_args_list], ["kimi", "codex"])
