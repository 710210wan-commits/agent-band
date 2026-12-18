import unittest

from scripts.pilot import canonical_patch


IMPL = "scripts/wave.py"
TEST = "tests/test_wave.py"


def patch_text(path=IMPL, line="def select_wave(jobs, available): return []"):
    return (f"diff --git a/{path} b/{path}\nnew file mode 100644\n"
            f"--- /dev/null\n+++ b/{path}\n@@ -0,0 +1 @@\n+{line}\n")


class PatchTests(unittest.TestCase):
    def test_wait_retries_without_resending_stdin_and_cancels(self):
        from scripts.winjob import communicate_until
        from threading import Event
        import subprocess
        import sys
        from unittest.mock import Mock

        stop = Event()
        child = Mock()
        child.communicate.side_effect = [subprocess.TimeoutExpired("client", .5), ("out", "")]
        self.assertEqual(communicate_until(child, "prompt", 3, stop), ("out", ""))
        self.assertEqual([c.args[0] for c in child.communicate.call_args_list], ["prompt", None])
        stop.set()
        with self.assertRaises(TimeoutError):
            communicate_until(child, "secret", 3, stop)
        self.assertEqual(child.communicate.call_count, 2)
        with subprocess.Popen([sys.executable, "-I", "-S", "-c",
                               "import sys,time; data=sys.stdin.read(); time.sleep(.7); print(data)"],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as proc:
            self.assertEqual(communicate_until(proc, "once", 5, Event())[0].strip(), "once")

    def test_wrong_digest_or_missing_host_flag_never_preflights(self):
        from scripts import pilot
        from unittest.mock import patch
        with patch.object(pilot, "preview", return_value={"sha256": "a"*64}), \
                patch.object(pilot, "preflight") as start:
            for expected, host in (("a"*64, False), (None, True), ("b"*64, True)):
                with self.assertRaises(ValueError):
                    pilot.live(expected, host)
            start.assert_not_called()

    def test_fixed_kimi_command_and_refuse_missing_proxy_evidence(self):
        from scripts.pilot import kimi_argv, gemini_reply
        from unittest.mock import patch
        cmd = kimi_argv()
        self.assertEqual(cmd[cmd.index("--model")+1], "k3.1-pro[1m]")
        self.assertEqual(cmd[cmd.index("--tools")+1], "")
        for opt in ("--strict-mcp-config", "--safe-mode", "--no-session-persistence"):
            self.assertIn(opt, cmd)
        with patch("scripts.agy.invoke", return_value=(None, [])):
            with self.assertRaisesRegex(ValueError, "proxy_unverified"):
                gemini_reply("test", None)

    def test_parallel_separate_prompts_and_one_invalid_patch(self):
        from scripts.pilot import dispatch_pair
        from threading import Barrier

        both = Barrier(2)
        calls = []

        def client(worker, prompt):
            calls.append((worker, prompt))
            both.wait(timeout=2)
            return patch_text()

        report = dispatch_pair({"kimi": "implementation", "gemini": "test"}, client)
        self.assertEqual(report["status"], "incomplete")
        self.assertEqual(report["peak"], 2)
        self.assertCountEqual(calls, [("kimi", "implementation"), ("gemini", "test")])
        self.assertEqual(report["tasks"]["implementation"]["status"], "ok")
        self.assertEqual(report["tasks"]["tests"]["status"], "wrong_target")
        self.assertNotIn("diff", report["tasks"]["tests"])

    def test_timeout_does_not_leak_or_erase_peer(self):
        from scripts.pilot import dispatch_pair
        import subprocess
        def client(worker, prompt):
            if worker == "kimi":
                raise subprocess.TimeoutExpired("private", 1)
            return patch_text(TEST, "import unittest")
        r = dispatch_pair({"kimi": "a", "gemini": "b"}, client)
        self.assertNotIn("private", str(r))
        self.assertEqual(r["tasks"]["implementation"]["status"], "timeout")
        self.assertIn("diff", r["tasks"]["tests"])

    def test_only_one_new_file_recount_metadata_without_changing_source(self):
        original = patch_text()
        raw = original.replace("+1 @@", "+1,42 @@")
        patch = canonical_patch(raw, IMPL)
        self.assertEqual(patch["diff"], original.replace("+1 @@", "+1,1 @@"))
        self.assertTrue(patch["recounted"])
        self.assertFalse(canonical_patch(patch["diff"], IMPL)["recounted"])
        self.assertEqual(len(patch["sha256"]), 64)

    def test_reject_scope_escape_and_non_source(self):
        good = patch_text()
        for text in (patch_text(TEST), patch_text("../x"), good + patch_text(TEST),
                     good.replace("100644", "120000"), good.replace("/dev/null", "a/f"),
                     good.replace("+def", "-def"), good + "@@ -0,0 +1 @@\n+pass\n",
                     good.replace("+++ b/", "+++ b/../"), "BLOCKED", good + "comment\n",
                     patch_text(line="pass" + "\0"), patch_text(line="if !"),
                     patch_text(line="API_" + "KEY='12345678'"), good + "+#" + "x"*140000):
            with self.subTest(sample=text[:30]), self.assertRaises(ValueError):
                canonical_patch(text, IMPL)
