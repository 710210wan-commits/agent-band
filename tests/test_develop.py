import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from scripts import develop as dev


def answer(path, source="value = 42"):
    return (f"diff --git a/{path} b/{path}\nnew file mode 100644\n"
            f"--- /dev/null\n+++ b/{path}\n@@ -0,0 +1,1 @@\n+" + source.replace("\n", "\n+") + "\n")


class DevelopTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("TEAM_REVIEW_TEST_APPCONTAINER") == "1",
                         "requires Windows AppContainer")
    def test_failed_assertion_identifies_test_without_logging_its_message(self):
        from scripts.check_candidate import isolated
        code = ("import unittest\nclass Check(unittest.TestCase):\n"
                "    def test_edge(self): self.fail('not for output')\n")
        with self.assertRaisesRegex(ValueError, "test_edge") as failure:
            isolated({"tests/test_demo.py": code})
        self.assertNotIn("not for output", str(failure.exception))

    def test_feedback_is_bound_to_attempt_not_shared_or_persisted(self):
        p = self.preview()
        note = "Keep the boundary at a slash"
        sent = []
        def client(w, job, stop):
            sent.append(job["prompt"])
            return answer(job["path"])
        first = dev.run(self.repo, p, p["sha256"], client, {})
        proposal = dev.retry_request(p, first["tasks"], "demo.test", "gemini", note)
        with self.assertRaises(ValueError):
            dev.run(self.repo, p, p["sha256"], client, {}, "demo.test", "gemini", note)
        result = dev.run(self.repo, p, proposal["sha256"], client, {}, "demo.test", "gemini", note)
        self.assertEqual(len(sent), 3)
        self.assertIn(note, sent[-1])
        self.assertEqual(result["tasks"]["demo.impl"], first["tasks"]["demo.impl"])
        self.assertNotIn(note, str(result))
        with self.assertRaises(ValueError):
            dev.run(self.repo, p, proposal["sha256"], client, {}, "demo.test", "gemini", note)

    def test_service_outage_is_not_unknown_quota_and_does_not_widen_scope(self):
        from unittest.mock import patch
        p = self.preview()
        seen = []
        def preflight(scope):
            if "gemini" in scope:
                raise ValueError("unavailable")
            return {"kimi": None}
        def client(worker, job, stop):
            seen.append(worker)
            return answer(job["path"])
        with patch.object(dev.pilot, "preflight", side_effect=preflight):
            result = dev.run(self.repo, p, p["sha256"], client, dev.live_capacity)
            self.assertEqual(seen, ["kimi", "kimi"])
            self.assertEqual(result["quota"], {"kimi": None, "gemini": "unavailable"})
            one = dev.preview(self.repo, "plan.json", {"gemini"})
            r = dev.run(self.repo, one, one["sha256"], client, dev.live_capacity)
            self.assertEqual(r["status"], "incomplete")
            self.assertEqual(r["dispatch"]["tasks"]["demo.test"]["status"], "unavailable")
            self.assertEqual(len(seen), 2)

    def test_skipped_retry_cannot_claim_success(self):
        p = self.preview()
        def client(w, job, stop):
            return answer(job["path"])
        first = dev.run(self.repo, p, p["sha256"], client, {})
        with self.assertRaisesRegex(ValueError, "exhausted"):
            dev.run(self.repo, p, p["sha256"], client, {"kimi": 0}, retry="demo.test", to="kimi")
        self.assertEqual(dev.inspect(self.repo, p)["bundle"], first["bundle"])

    def test_invalid_target_and_secret_escape_rejected(self):
        for name in ["class", "from", "nonlocal"]:
            with self.assertRaises(ValueError):
                dev.split({"features": [{"name": name, "contract": "ok"}]}, self.allow)

    def test_timing_requires_comparable_observations(self):
        rows = [dict(status="ok", id="m." + role, worker=w, elapsed_ms=ms)
                for role in ["impl", "test"] for w, ms in [("kimi", 15), ("gemini", 70)]]
        self.assertEqual(dev.estimates_from(rows), {})
        self.assertEqual(dev.estimates_from(rows * 3), {"kimi": 30, "gemini": 140})
        self.assertEqual(dev.estimates_from(rows * 2 + [dict(r, status="timeout") for r in rows]), {})

    def test_verify_and_apply_are_separate_and_revision_bound(self):
        p = self.preview()
        def model(worker, job, stop):
            return answer(job["path"])
        r = dev.run(self.repo, p, p["sha256"], model, {})
        key = r["bundle"]
        with self.assertRaises(ValueError):
            dev.apply(self.repo, p, key)
        with self.assertRaises(ValueError):
            dev.verify(self.repo, p, key, lambda files: False)
        with self.assertRaises(ValueError):
            dev.apply(self.repo, p, key)
        dev.verify(self.repo, p, key, lambda files: len(files) == 2)
        self.assertTrue(dev.inspect(self.repo, p)["verified"])
        with self.assertRaises(ValueError):
            dev.apply(self.repo, p, "other")
        r = dev.run(self.repo, p, p["sha256"], model, {}, retry="demo.impl", to="gemini")
        self.assertNotEqual(key, r["bundle"])
        self.assertFalse(r["verified"])
        self.assertEqual("gemini", r["tasks"]["demo.impl"]["worker"])
        with self.assertRaises(ValueError):
            dev.apply(self.repo, p, key)
        dev.verify(self.repo, p, r["bundle"], lambda files: True)
        dev.apply(self.repo, p, r["bundle"])
        self.assertEqual((self.repo / "scripts/demo.py").read_text("utf8"), "value = 42\n")
        self.assertTrue((self.repo / "tests/test_demo.py").exists())
        self.assertEqual(self.git("diff", "--cached"), b"")

    def test_reject_stale_head_after_verification(self):
        p = self.preview()
        r = dev.run(self.repo, p, p["sha256"], lambda w,j,s: answer(j["path"]), {})
        dev.verify(self.repo, p, r["bundle"], lambda files: True)
        self.git("commit", "--allow-empty", "-qm", "changed")
        with self.assertRaises(ValueError):
            dev.apply(self.repo, p, r["bundle"])
        self.assertFalse((self.repo / "scripts/demo.py").exists())

    def test_lock_and_no_auto_retry_for_interrupted_seat(self):
        p = self.preview()
        with dev.session(self.repo, p) as (path, state):
            with self.assertRaises(ValueError):
                dev.inspect(self.repo, p)
            state["tasks"]["demo.impl"] = dict(worker="kimi", model=dev.MODELS["kimi"],
                                               status="running", attempt=1)
            dev.persist(path, state)
        def model(w, job, stop):
            self.assertEqual(job["id"], "demo.test")
            return answer(job["path"])
        r = dev.run(self.repo, p, p["sha256"], model, {})
        self.assertEqual(r["status"], "incomplete")
        self.assertEqual(r["tasks"]["demo.impl"]["attempt"], 1)

    def test_restart_retry_and_tamper(self):
        p = self.preview()
        calls = []
        def send(worker, job, stop):
            calls.append(job["id"])
            if job["id"] == "demo.test" and calls.count("demo.test") == 1:
                raise TimeoutError
            return answer(job["path"])

        with self.assertRaises(ValueError):
            dev.run(self.repo, p, "wrong", send, {})
        self.assertEqual(calls, [])
        first = dev.run(self.repo, p, p["sha256"], send, {})
        self.assertEqual(first["tasks"]["demo.test"]["status"], "timeout")
        self.assertEqual(first["tasks"]["demo.impl"]["status"], "ok")
        again = dev.run(self.repo, p, p["sha256"], send, {})
        self.assertEqual(again["status"], "incomplete")
        self.assertEqual(len(calls), 2)
        last = dev.run(self.repo, p, p["sha256"], send, {}, retry="demo.test")
        self.assertEqual(last["status"], "complete")
        self.assertEqual(last["tasks"]["demo.test"]["attempt"], 2)
        self.assertEqual(calls.count("demo.impl"), 1)
        self.assertEqual(last["tasks"]["demo.impl"], first["tasks"]["demo.impl"])
        self.assertEqual(self.git("status", "--porcelain"), b"")
        state = next((self.repo / ".local/band").glob("*.json"))
        state.write_text(state.read_text("utf8").replace("value = 42", "value = 88"), "utf8")
        with self.assertRaises(ValueError):
            dev.inspect(self.repo, p)
        self.assertEqual(len(calls), 3)

    def test_routing_uses_only_granted_workers_and_balances_capacity(self):
        jobs = self.preview()["jobs"]
        for quota, want in [({"kimi": 90, "gemini": 85}, ["kimi", "gemini"]),
                            ({"kimi": 80, "gemini": 5}, ["kimi", "kimi"]),
                            ({"kimi": 0, "gemini": 92}, ["gemini", "gemini"]),
                            ({"kimi": None, "gemini": None}, ["kimi", "gemini"])]:
            self.assertEqual([j["worker"] for j in dev.route(jobs, quota)], want)
        single = dev.split(self.spec, {"kimi"})
        self.assertEqual([j["worker"] for j in dev.route(single, {"kimi": 0, "gemini": 100})],
                         ["kimi", "kimi"])
        self.assertEqual([j["worker"] for j in dev.route(jobs, {"kimi": 80, "gemini": 80},
                                                       {"kimi": 1000, "gemini": 100})],
                         ["gemini", "gemini"])

    def test_reject_alias_third_worker_existing_file_and_injected_fields(self):
        for name in ("../demo", "src/./demo", "Demo", "con", "x:", "demo.py", "a/b", ""):
            with self.assertRaises(ValueError):
                dev.split({"features": [{"name": name, "contract": "write x"}]}, self.allow)
        with self.assertRaises(ValueError):
            dev.split(self.spec, self.allow | {"third"})
        for bad in ({"command": "cmd"}, {"contract": "API_" + "KEY=examplevalue"}):
            with self.assertRaises(ValueError):
                dev.split({"features": [self.spec["features"][0] | bad]}, self.allow)
        (self.repo / "scripts").mkdir()
        (self.repo / "scripts/demo.py").write_text("keep")
        self.save()
        with self.assertRaises(ValueError):
            self.preview()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.git("init", "-q", "-b", "main")
        (self.repo / ".gitignore").write_text(".local/\n")
        self.spec = {"features": [{"name": "demo", "contract": "Implement identity(x). Return x."}]}
        self.save()
        self.allow = {"kimi", "gemini"}

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-c", "core.autocrlf=false", "-c", "core.hooksPath=NUL",
             "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
             "-c", "commit.gpgsign=false", *args], cwd=self.repo,
            env={k: v for k,v in os.environ.items() if not k.upper().startswith("GIT_")})

    def save(self):
        (self.repo / "plan.json").write_text(json.dumps(self.spec), "utf8")
        self.git("add", ".")
        self.git("commit", "-qm", "plan")

    def preview(self):
        return dev.preview(self.repo, "plan.json", self.allow)

    def test_split_is_bound_to_worker_scope_and_commit(self):
        p = self.preview()
        self.assertEqual([j["path"] for j in p["jobs"]], ["scripts/demo.py", "tests/test_demo.py"])
        self.assertIn("identity(x)", p["jobs"][0]["prompt"])
        self.assertNotEqual(p["jobs"][0]["prompt"], p["jobs"][1]["prompt"])
        self.assertNotEqual(p["sha256"], dev.preview(self.repo, "plan.json", {"kimi"})["sha256"])
        self.git("commit", "--allow-empty", "-qm", "changed")
        self.assertNotEqual(p["sha256"], self.preview()["sha256"])
