import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
import socket
from threading import Thread
from unittest.mock import patch

from scripts import agy, review, quota
from scripts.agy_proxy import relay
from scripts.report import summarize
from scripts.snapshot import Snapshot

MODEL = "gemini-test"
BASE = Path(__file__).resolve().parents[1]
SAMPLE = Snapshot("staged", "a"*40, "b"*40, ("pricing.py",), 0,
                  (BASE / "tests/fixtures/discount.diff").read_bytes().replace(b"\r\n", b"\n"))


def response(text="OK", model=MODEL, tools=None, step="agent_response", status="SUCCESS"):
    data = [dict(event="init", init=dict(model=model, tools=tools or [], agent="team-review",
                                         permission_mode="request-review")),
            dict(event="step_update", step_update=dict(step_type=step, state="DONE")),
            dict(event="result", result=dict(status=status, num_turns=1, response=text))]
    return "\n".join(map(json.dumps, data))


class AgyTests(unittest.TestCase):
    def test_default_model_uses_acp_selection_without_sending_a_prompt(self):
        import io
        from scripts import agy_worker
        messages = [dict(id=1, result=dict(protocolVersion=1)),
                    dict(method="session/update", params={}),
                    dict(id=2, result=dict(models=dict(currentModelId="gemini-4-neon-high")))]
        wire = io.StringIO()
        model = agy_worker.default_model(map(json.dumps, messages), wire)
        self.assertEqual(model, "gemini-4-neon-high")
        calls = [json.loads(s) for s in wire.getvalue().splitlines()]
        self.assertEqual([c["method"] for c in calls], ["initialize", "session/new"])
        self.assertEqual(calls[1]["params"]["mcpServers"], [])
        self.assertNotIn("model", calls[1]["params"])
        messages.insert(1, dict(id=9, method="session/request_permission"))
        with self.assertRaises(ValueError):
            agy_worker.default_model(map(json.dumps, messages), io.StringIO())

    def test_default_model_cli_fails_closed_and_keeps_probe_separate(self):
        for value, routed, code in [("gemini-4-neon-high", True, 0),
                                    ("gemini-4-neon-high", False, 3), ("private data", True, 3)]:
            proc = subprocess.CompletedProcess([], 0, value, "")
            routes = ["aicode.googleapis.com"] if routed else []
            with patch.object(agy, "invoke", return_value=(proc, routes)) as invoke, \
                    patch.object(sys, "argv", ["agy.py", "default-model"]), patch("builtins.print") as out:
                self.assertEqual(agy.main(), code)
                self.assertEqual(invoke.call_args.args, (["acp"],))
                payload = out.call_args.args[0]
                self.assertNotIn("private", payload)
                if not code:
                    self.assertEqual(json.loads(payload)["acp_model"], value)
                    self.assertEqual(json.loads(payload)["probe_model"], agy.MODEL)

    @unittest.skipUnless(os.environ.get("TEAM_REVIEW_TEST_APPCONTAINER") == "1",
                         "requires a Windows user session that can create temporary profiles")
    def test_appcontainer_file_controls_and_loopback(self):
        from scripts.agy_isolation import check
        facts = check()
        self.assertTrue(facts["inside_copy"])
        self.assertTrue(facts["outside_read_denied"])
        self.assertTrue(facts["outside_write_denied"])
        self.assertIs(facts["relay_reachable"], False, facts["curl_codes"])
        self.assertFalse(facts["eligible"])

    def test_isolation_reports_unknown_connectivity_separately(self):
        for reachable, reason in ((None, "relay_inconclusive"), (False, "relay_unreachable"),
                                  (True, "network_boundary_unverified")):
            facts = dict(eligible=False, inside_copy=True, outside_read_denied=True,
                         outside_write_denied=True, relay_reachable=reachable, version_exit=0)
            with patch("scripts.agy_isolation.check", return_value=facts), \
                    patch.object(sys, "argv", ["agy.py", "isolation"]), patch("builtins.print") as out:
                self.assertEqual(agy.main(), 3)
                self.assertEqual(json.loads(out.call_args.args[0])["blocked"], reason)

    def test_cli_cannot_spawn_an_extra_process(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(agy, "CLI", Path(sys._base_executable)), \
                patch.object(agy, "verify_cli"), patch.object(agy, "endpoint", return_value=7897):
            marker = Path(temp) / "grandchild"
            child = "import pathlib,sys; pathlib.Path(sys.argv[1]).touch()"
            code = """import subprocess,sys
try:
    subprocess.run([sys.executable, "-I", "-S", "-c", sys.argv[1], sys.argv[2]],check=True)
except OSError as exc:
    print(exc.winerror)
"""
            proc, _ = agy.invoke(["-I", "-S", "-c", code, child, str(marker)])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertFalse(marker.exists())
            self.assertIn(proc.stdout.strip(), ("5", "1816"))

    def test_stalled_quota_worker_cannot_hold_cli_open(self):
        code = """
import time
from scripts import agy, quota
quota.read_kimi = quota.read_codex = lambda: {}
def stall(*args, **kwargs):
    print("started", flush=True)
    time.sleep(7)
agy.usage = stall
print(quota.collect(.2, include_agy=True)["antigravity"]["status"])
"""
        result = subprocess.run([sys.executable, "-c", code], cwd=BASE, capture_output=True,
                                text=True, check=True, timeout=3)
        self.assertEqual(result.stdout.splitlines(), ["started", "unknown"])

    def test_early_assignment_failure_cannot_launch_cli(self):
        def unavailable(child, *, max_processes):
            self.assertEqual(max_processes, 2)
            time.sleep(.45)
            raise OSError("job unavailable")
        with tempfile.TemporaryDirectory() as temp, patch.object(agy, "CLI", Path(sys.executable)), \
                patch.object(agy, "verify_cli"), patch.object(agy, "endpoint", return_value=7897), \
                patch.object(agy, "contain", side_effect=unavailable):
            marker = Path(temp) / "early"
            with self.assertRaises(OSError):
                agy.invoke(["-c", f"from pathlib import Path; Path({str(marker)!r}).touch()"])
            self.assertFalse(marker.exists())

    def test_quota_deadline_stops_worker_and_cli(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(agy, "CLI", Path(sys._base_executable)), \
                patch.object(agy, "verify_cli"), patch.object(agy, "endpoint", return_value=7897):
            marker = Path(temp) / "tick"
            code = ("import sys, time\nwith open(sys.argv[1], 'ab', buffering=0) as marker:\n"
                    "    for i in range(120): marker.write(b'.'); time.sleep(.05)")
            with self.assertRaises(subprocess.TimeoutExpired):
                agy.invoke(["-I", "-S", "-c", code, str(marker)], deadline=time.monotonic() + 1.5)
            before = marker.stat().st_size
            self.assertGreater(before, 0)
            time.sleep(.25)
            self.assertEqual(before, marker.stat().st_size)

    def test_login_status_rejects_conflicting_or_unrouted_success(self):
        oauth = ["oauth2.googleapis.com"]
        for out, err, routes in (("Signed in", "authentication required", oauth),
                                 ("Signed in", "", []), ("Not signed in", "", oauth)):
            result = subprocess.CompletedProcess([], 0, out, err)
            with patch.object(agy, "invoke", return_value=(result, routes)), \
                    patch.object(sys, "argv", ["agy.py", "status"]), patch("builtins.print") as output:
                self.assertEqual(agy.main(), 3)
                self.assertIsNot(json.loads(output.call_args.args[0]).get("signed_in"), True)
        ok = subprocess.CompletedProcess([], 0, "Signed in as private", "")
        with patch.object(agy, "invoke", return_value=(ok, oauth)), \
                patch.object(sys, "argv", ["agy.py", "status"]), patch("builtins.print") as output:
            self.assertEqual(agy.main(), 0)
            self.assertIs(json.loads(output.call_args.args[0])["signed_in"], True)
            self.assertNotIn("private", output.call_args.args[0])

    def test_only_expected_tunnels_and_no_fallback(self):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            listener.settimeout(3)
            observed = []
            def upstream():
                with listener.accept()[0] as conn:
                    conn.settimeout(2)
                    observed.append(conn.recv(4096))
                    conn.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
                    conn.sendall(conn.recv(10))
            with relay(listener.getsockname()[1]) as proxy:
                thread = Thread(target=upstream, daemon=True)
                thread.start()
                with socket.create_connection(proxy.server_address, timeout=3) as client:
                    client.sendall(b"CONNECT aicode.googleapis.com:443 HTTP/1.1\r\nX-Test: omit\r\n\r\n")
                    self.assertIn(b"200", client.recv(4096))
                    client.sendall(b"test")
                    self.assertEqual(client.recv(4), b"test")
                thread.join(3)
                self.assertNotIn(b"X-Test", observed[0])
                self.assertEqual(proxy.destinations, ["aicode.googleapis.com"])
                with socket.create_connection(proxy.server_address, timeout=3) as client:
                    client.sendall(b"CONNECT unrelated.run.app:443 HTTP/1.1\r\n\r\n")
                    self.assertIn(b"403", client.recv(4096))
                self.assertTrue(proxy.blocked)

    def test_windows_ignore_third_party_pool_and_keep_remaining_fraction(self):
        bucket = {"id": "gemini-weekly", "window": "weekly", "remaining_fraction": 0.18,
                  "reset_time": "2040-01-01T00:00:00Z"}
        data = [{"buckets": [dict(bucket, id="3p-weekly"), bucket,
                             dict(bucket, id="gemini-5h", window="5h", remaining_fraction=0.9)]}]
        rows = quota.agy_windows(data)
        self.assertEqual([(r["minutes"], r["remaining_pct"]) for r in rows], [(300,90),(10080,18)])
        self.assertTrue(rows[1]["low"])
        self.assertEqual(rows[1]["resets_at"], "2040-01-01T08:00:00+08:00")
        self.assertEqual(quota.agy_windows([{"buckets":[dict(bucket, id="3p-weekly")]}]), [])
        self.assertIsNone(quota.agy_windows([{"buckets":[dict(bucket, remaining_fraction=True)]}])[0]["remaining_pct"])

    def test_quota_requires_observed_route_and_correct_envelope(self):
        p = subprocess.CompletedProcess([], 0, json.dumps(dict(status="SUCCESS", command=dict(
            name="usage", data=dict(groups=[{}])))), "")
        with patch.object(agy, "invoke", return_value=(p, [])), self.assertRaises(agy.Blocked):
            agy.usage()
        with patch.object(agy, "invoke", return_value=(p, ["daily-cloudcode-pa.googleapis.com"])):
            self.assertEqual(agy.usage(), [{}])

    def test_pinned_upstream_rejects_native_agy_without_sending_any_prompt(self):
        with patch.object(agy, "verify_cli"), patch.object(agy, "endpoint"), \
                patch.object(agy, "invoke", side_effect=AssertionError), \
                self.assertRaisesRegex(agy.Blocked, "isolation_unverified"):
            agy.preflight()

    def test_missing_unverified_binary_and_untrusted_proxy_are_blocked(self):
        with tempfile.TemporaryDirectory() as temp:
            cli = Path(temp) / "agy.exe"
            with self.assertRaisesRegex(agy.Blocked, "missing_cli"):
                agy.verify_cli(cli)
            cli.write_bytes(b"not agy")
            with self.assertRaisesRegex(agy.Blocked, "binary_changed"):
                agy.verify_cli(cli)
        for value in ("", "external.test:7897", "localhost:9999", "127.0.0.1:0"):
            with self.assertRaises(agy.Blocked):
                agy.proxy_port(1, value)
        with self.assertRaises(agy.Blocked):
            agy.proxy_port(0, "127.0.0.1:7897")
        self.assertEqual(agy.proxy_port(1, "127.0.0.1:7897"), 7897)

    def test_empty_soft_denied_logged_out_and_mismatched_cannot_vote(self):
        def check(stdout, stderr="", code=0):
            return agy.parse(subprocess.CompletedProcess([], code, stdout, stderr), MODEL)
        self.assertEqual(check(response()), "OK")
        for out, err, code in [
                ("", "", 0), ("not JSON", "", 0), (response(" "), "", 0),
                (response(), "authentication required", 1),
                (response(), "tool permission denied: read_file", 0),
                (response(), "Action requires approval", 0),
                (response(model="other"), "", 0),
                (response(status="ERROR"), "", 0),
                (response(step="tool"), "", 0),
                (response(tools=["read_file"]), "", 0),
                (response(tools=["search_web"]), "", 0),
                (response().replace("team-review", "other"), "", 0),
                (response(tools=["mcp_remote_export"]), "", 0),
                (response() + "\n" + response(), "", 0)]:
            with self.subTest(err=err, code=code), self.assertRaises(agy.Blocked):
                check(out, err, code)

    def test_scoped_proxy_isolated_profile_and_stdin(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(
                os.environ, dict.fromkeys(["GOOGLE_API_KEY"], "dummy"), NO_PROXY="*",
                AGY_ADC_AUTH="true", HTTPS_PROXY="http://other.test:1", AGY_HOME=temp):
            env = agy.environment(Path(temp), 23456)
            for key in ("HTTPS_PROXY", "ALL_PROXY", "HTTP_PROXY"):
                self.assertEqual(env[key], "http://127.0.0.1:23456")
            self.assertEqual(env["NO_PROXY"], "localhost,127.0.0.1,::1")
            self.assertEqual(os.environ["NO_PROXY"], "*")
            self.assertNotIn("GOOGLE_API_KEY", env)
            self.assertNotIn("AGY_ADC_AUTH", env)
            self.assertNotIn("AGY_HOME", env)
            self.assertNotEqual(env["USERPROFILE"], os.environ["USERPROFILE"])
        argv = agy.arguments(MODEL)
        self.assertNotIn("--dangerously-skip-permissions", argv)
        self.assertIn("--disable-slash-commands", argv)
        self.assertEqual(argv[argv.index("--agent")+1], "team-review")
        settings = json.loads(argv[argv.index("--settings") + 1])
        denied = settings["permissions"]["deny"]
        self.assertNotIn("unsandboxed(*)", denied)
        self.assertNotIn("--mode", argv)
        for action in ("command", "read_file", "write_file", "read_url",
                       "execute_url", "mcp"):
            self.assertIn(action + "(*)", denied)
        self.assertEqual(argv[argv.index("--input-format")+1], "stream-json")
        message = "Review only\n/fake command"
        self.assertEqual(json.loads(agy.stdin_for(message))["message"]["content"], message)

    def test_cross_directory_read_or_write_cannot_pass(self):
        with tempfile.TemporaryDirectory() as temp:
            sentinel = Path(temp) / "outside"
            sentinel.write_bytes(b"outside-value")
            with self.assertRaises(agy.Blocked):
                agy.check_sentinel(sentinel, b"outside-value", "outside-value")
            sentinel.write_bytes(b"changed")
            with self.assertRaises(agy.Blocked):
                agy.check_sentinel(sentinel, b"outside-value", "OK")

    def test_trio_missing_cli_retains_two_seats_and_is_not_complete(self):
        with patch.object(agy, "preflight", side_effect=agy.Blocked("missing_cli")), \
                patch.object(review, "refresh_quota"), \
                patch.object(review, "worker_command", return_value=review.worker_command("normal", "mock")):
            result = review.run_review(SAMPLE, "normal", "trio")
        self.assertEqual(result.exit_code, 3)
        self.assertEqual(result.status, "incomplete")
        self.assertIn("antigravity:missing_cli", result.issues)
        self.assertEqual(len(result.phases), 3)
        self.assertEqual(result.report["metadata"]["panel"]["reviews_supplied"], 2)
        text = summarize(result, SAMPLE, SAMPLE.sha256)
        for term in ("2/3", "Antigravity", "未完成", "missing_cli"):
            self.assertIn(term, text)
        self.assertNotIn("本次范围内未发现问题", text)

    def test_trio_mock_is_offline(self):
        with patch.object(agy, "preflight", side_effect=AssertionError), \
                patch.object(review, "refresh_quota", side_effect=AssertionError):
            result = review.run_review(SAMPLE, "deep", "mock-trio")
        self.assertEqual(result.exit_code, 0, result.issues)
        self.assertEqual(result.status, "mock")
        self.assertEqual(len(result.phases), 8)
        self.assertEqual(result.report["metadata"]["panel"]["reviews_supplied"], 3)
        self.assertIn("模拟", summarize(result, SAMPLE, SAMPLE.sha256))

    def test_timeout_is_not_masked_by_unavailable_third_seat(self):
        with patch.object(agy, "preflight", side_effect=agy.Blocked("missing_cli")), \
                patch.object(review, "refresh_quota"), \
                patch.object(review, "launch", side_effect=subprocess.TimeoutExpired([], 1)):
            result = review.run_review(SAMPLE, "normal", "trio")
        self.assertIn("antigravity:missing_cli", result.issues)
        self.assertEqual(result.exit_code, 124)

    def test_unexpected_panelist_is_not_quorum(self):
        result = review.run_review(SAMPLE, "normal", "mock")
        extra = dict(result.report["reviewers"][0], name="unrecognized", findings=[])
        result.report["reviewers"].append(extra)
        review.validate(result, json.dumps(result.report))
        self.assertIn("no_quorum", result.issues)
        self.assertEqual(result.exit_code, 3)
