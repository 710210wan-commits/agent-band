import json
import subprocess
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from ai_jury import adapters, config
from scripts import agy, jury_worker, review


ANSWER = 'Checked: pricing.py\nTested: nothing run\nNo blocking issues found.\n```json\n[]\n```'


def reply(*, tools=None, answer=ANSWER, step="agent_response", model=agy.MODEL):
    events = [
        dict(event="init", init=dict(model=model, agent="team-review", permission_mode="request-review",
                                     tools=sorted(agy.HOST_TOOLS) if tools is None else tools)),
        dict(event="step_update", step_update=dict(step_type=step, state="DONE")),
        dict(event="result", result=dict(response=answer, status="SUCCESS", num_turns=1)),
    ]
    return subprocess.CompletedProcess([], 0, "\n".join(map(json.dumps, events)), "")


class HostTests(unittest.TestCase):
    def test_host_exception_does_not_cover_other_seats_or_stock_adapter(self):
        from scripts import host_agy, probe
        specs = config.load_config(jury_worker.ROOT / "config/dual.toml").enabled_agents
        specs = [*specs, config.AgentSpec("antigravity", "google", command="agy",
                                         model=agy.MODEL, extra_args=["--sandbox"])]
        registry = adapters._registry_state()
        self.addCleanup(adapters._restore_registry_state, registry)
        adapters.register_adapter("openai", probe.DesktopCodex)
        adapters.register_adapter("anthropic", probe.Kimi)
        adapters.register_adapter("google", host_agy.HostAgy)
        with patch.object(config, "load_config", return_value=SimpleNamespace(enabled_agents=specs)), \
                patch.object(probe.Kimi, "available", return_value=True), \
                patch.object(probe.DesktopCodex, "available", return_value=True), \
                patch.object(host_agy.HostAgy, "available", return_value=True):
            host_agy.check_panel("test")
            with patch.object(host_agy.privilege, "audit_agent", return_value=[agy.HOST_AUDIT]), \
                    self.assertRaises(agy.Blocked):
                host_agy.check_panel("test")
            adapters.register_adapter("google", adapters.AgyAdapter)
            with self.assertRaises(agy.Blocked):
                host_agy.check_panel("test")

    def test_only_matching_distinct_reviewers_form_a_triple(self):
        from scripts.report import candidates
        rows = [dict(reviewer=name, file="pricing.py", line=3, claim="wrong multiplier",
                     severity="critical", evidence="price * 9") for name in review.seats_for("trio")]
        valid = set(review.seats_for("trio"))
        group = dict(representative=rows[0], reviewers=sorted(valid), agreement=3, bucket="consensus")
        doc = dict(findings=rows, consensus=[group], reviewers=[
            dict(role="panelist", name=r["reviewer"], findings=[i]) for i, r in enumerate(rows)])
        def groups():
            return list(candidates(doc, valid, {("pricing.py", 3): "新增行"}))
        self.assertEqual(len(groups()), 1)
        self.assertIn("三席", groups()[0][0])
        self.assertEqual(len(groups()[0][1]), 3)
        rows[-1].update(evidence="different", claim="different")
        self.assertGreater(len(groups()), 1)

    def test_host_trust_is_explicit_and_limited_to_known_manifest(self):
        with self.assertRaisesRegex(agy.Blocked, "unexpected_tools"):
            agy.parse(reply(), agy.MODEL)
        self.assertEqual(agy.parse(reply(), agy.MODEL, host=True), ANSWER)
        for proc in (reply(step="run_command"), reply(tools=["extra"]), reply(tools=[]),
                     reply(model="gemini-4-neon-low"), reply(tools=sorted(agy.HOST_TOOLS) + ["extra"])):
            with self.assertRaises(agy.Blocked):
                agy.parse(proc, agy.MODEL, host=True)

    def test_only_explicit_host_admits_the_known_audit_warning(self):
        logged = subprocess.CompletedProcess([], 0, "Signed in", "")
        with patch.object(agy, "verify_cli"), patch.object(agy, "endpoint"), \
                patch.object(agy, "invoke", return_value=(logged, ["oauth2.googleapis.com"])) as invoke:
            agy.preflight(host=True)
            invoke.assert_called_once_with(["login", "--status"])
            with patch("ai_jury.privilege.audit_agent", return_value=["unrecognized warning"]), \
                    self.assertRaises(agy.Blocked):
                agy.preflight(host=True)

    def test_host_adapter_uses_real_prompt_and_rejects_bad_output(self):
        from scripts.host_agy import HostAgy
        agent = HostAgy(config.AgentSpec("antigravity", "google", command="agy",
                                        model=agy.MODEL, extra_args=["--sandbox"]))
        route = ["aicode.googleapis.com"]
        with patch.object(agy, "invoke", return_value=(reply(), route)) as invoke:
            self.assertTrue(agent.run("review this").ok)
            args, prompt = invoke.call_args.args
            self.assertEqual(prompt, "review this")
            self.assertEqual(args, ["--sandbox", *agy.arguments("gemini-4-neon-high")])
            self.assertNotIn("review this", args)
        for result, routes in ((reply(), []), (reply(answer="not a ballot"), route),
                               (reply(step="tool"), route), (reply(model="other"), route)):
            with patch.object(agy, "invoke", return_value=(result, routes)):
                fail = agent.run("review this")
                self.assertFalse(fail.ok)
                self.assertEqual(fail.output, "")
        with patch.object(agy, "invoke", side_effect=subprocess.TimeoutExpired("private", 1)):
            self.assertEqual(agent.run("review this").error_code, "timeout")

    def test_default_worker_is_strict_and_never_uses_google(self):
        args = jury_worker.arguments("normal", "dual")
        self.assertIn("--strict", args)
        self.assertEqual(set(review.seats_for("dual")), {"codex", "kimi"})
        with patch.object(agy, "preflight", side_effect=AssertionError), \
                patch.object(review, "refresh_quota") as refresh, \
                patch.object(review, "launch", return_value=(3, b"")) as launch:
            snap = review.Snapshot("staged", "a", "b", ("x",), 0, b"test")
            review.run_review(snap, "normal", "dual")
            self.assertEqual(launch.call_args.args[-1], "dual")
            self.assertTrue(all(c.kwargs == {"include_agy": False} for c in refresh.call_args_list))
        for mode in ("normal", "deep"):
            args = jury_worker.arguments(mode, "trio")
            self.assertIn("--strict-config", args)
            self.assertNotIn("--mock", args)
            for flag in ("--min-vendors", "--min-reviews"):
                self.assertEqual(args[args.index(flag)+1], "3")
