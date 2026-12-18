import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import check_candidate, workflow as wf
from scripts.snapshot import Blocked


def diff(path, code="value = 1"):
    return (f"diff --git a/{path} b/{path}\nnew file mode 100644\n"
            f"--- /dev/null\n+++ b/{path}\n@@ -0,0 +1,1 @@\n+{code}\n")


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.git("init", "-q", "-b", "main")
        (self.root/".gitignore").write_text(".local/\n")
        self.git("add", ".gitignore")
        self.git("commit", "-qm", "init")
        self.book = wf.mc.legacy(wf.mc.MODELS)
        self.base = ["--repo", str(self.root), "--goal", "新增 scripts/demo.py 公开函数", "--new",
                     "--allow", "kimi", "--allow", "gemini"]
        self.flow = wf.plan(wf.parse(self.base+["preview"]), self.book)
        self.key = ["--sha256", self.flow["sha256"]]
        self.gates = ["--approve-review", "--host-gemini"]
        self.sent = []
        self.enterContext(patch.object(wf.activity, "Stage"))
        self.enterContext(patch.object(wf.dev, "live_capacity", side_effect=lambda seats: dict.fromkeys(seats, 70)))
        self.enterContext(patch.object(wf.coordinate, "capacity", side_effect=lambda seats: dict.fromkeys(seats, 70)))
        self.client = self.enterContext(patch.object(wf.dev, "live_client", side_effect=self.generate))
        self.check = self.enterContext(patch.object(check_candidate, "isolated", return_value=True))
        self.review = self.enterContext(patch.object(wf.dev, "review_candidate", side_effect=self.ballots))

    def git(self, *args):
        return subprocess.check_output(["git", "-c", "core.autocrlf=false", "-c", "core.hooksPath=NUL",
                                        "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                                        "-c", "commit.gpgsign=false", *args], cwd=self.root,
                                       env={k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")})

    def generate(self, w, job, stop):
        self.sent.append((job["id"], w))
        return diff(job["path"])

    def ballots(self, repo, p, bundle, live, host):
        self.assertTrue(wf.dev.inspect(repo, p)["verified"])
        return dict(bundle=bundle, status="complete", exit_code=0, clear=True)

    def call(self, action="run", *extra):
        opts = self.gates if action in ("run", "repair") else []
        return wf.execute(wf.parse(self.base+[action]+self.key+opts+list(extra)), self.flow)

    def test_one_goal_splits_four_languages_and_multiple_files(self):
        for path, test in [("src/foo.ts", "src/foo.test.ts"), ("lib/foo.js", "lib/foo.test.js"),
                           ("scripts/tester.py", "tests/test_tester.py"), ("src/Foo.cs", "tests/FooTests.cs")]:
            jobs = wf.decompose("update "+path)["edits"]
            self.assertEqual([j["path"] for j in jobs], [path, test])
            self.assertEqual(jobs[1]["context"], [path])
        self.assertEqual(len(wf.decompose("修改scripts/a.py和scripts/b.py")["edits"]), 4)
        self.assertTrue(wf.decompose("update src/foo.ts", new_test=True)["edits"][1]["create"])
        for goal in ("no scope", "../scripts/a.py", "src/One.cs src/Two.cs", "src/one.js scripts/a.py"):
            with self.assertRaises(ValueError):
                wf.decompose(goal)

    def test_scope_and_permission_before_any_inference(self):
        for flags in [[], ["--host-gemini"], ["--approve-review"]]:
            with self.assertRaises(Blocked):
                wf.execute(wf.parse(self.base+["run"]+self.key+flags), self.flow)
        for changed in (["--retries", "0"], ["--kind", "fix"]):
            args = wf.parse(self.base+changed+["run"]+self.key+self.gates)
            with self.assertRaises(Blocked):
                wf.execute(args, wf.plan(args, self.book))
        self.client.assert_not_called()
        self.assertFalse((self.root/".local").exists())

    def test_verified_review_cached_no_write_then_explicit_apply(self):
        out = self.call()
        self.assertEqual(out["status"], "ready")
        self.assertEqual(len(self.sent), 2)
        self.assertTrue(self.call("status")["ready"])
        self.assertEqual(self.call()["status"], "ready")
        self.check.assert_called_once()
        self.review.assert_called_once()
        self.assertEqual(self.git("status", "--porcelain"), b"")
        self.assertFalse((self.root/".local/band-request.json").exists())
        with self.assertRaises(Blocked):
            self.call("apply", "--approve", "different")
        self.call("apply", "--approve", out["candidate"]["bundle"])
        self.assertEqual((self.root/"scripts/demo.py").read_text(), "value = 1\n")

    def test_reassign_only_the_failed_role(self):
        def send(w, job, stop):
            value = self.generate(w, job, stop)
            if job["id"] == "demo.impl" and w == "kimi":
                raise TimeoutError
            return value
        self.client.side_effect = send
        self.assertEqual(self.call()["status"], "ready")
        self.assertEqual([w for tid, w in self.sent if tid == "demo.impl"], ["kimi", "gemini"])
        self.assertEqual(len(self.sent), 3)

    def test_test_failure_never_rewrites_the_test(self):
        self.check.side_effect = [Blocked("isolated test failed: test_demo.Test.test_a"), True]
        out = self.call()
        self.assertEqual(out["status"], "ready")
        self.assertEqual([h["attempt"] for h in out["candidate"]["history"] if h["id"] == "test_demo.test"], [1])
        self.assertEqual(self.check.call_count, 2)
        self.review.assert_called_once()

    def test_retry_budget_survives_resume(self):
        self.client.side_effect = lambda w, job, stop: "invalid patch" if job["path"].startswith("scripts") else diff(job["path"])
        for _ in range(2):
            self.assertEqual(self.call()["status"], "generation_incomplete")
        self.assertEqual(self.client.call_count, 3)
        self.check.assert_not_called()
        self.review.assert_not_called()

    def test_environment_block_is_not_a_test_failure(self):
        self.check.side_effect = Blocked("isolated environment not available")
        self.assertEqual(self.call()["status"], "verification_failed")
        self.assertEqual(self.client.call_count, 2)
        self.review.assert_not_called()

    def test_research_receipt_requires_exact_acceptance(self):
        self.base += ["--question", "public example", "--research-seat", "codex"]
        self.flow = wf.plan(wf.parse(self.base+["preview"]), self.book)
        self.key = ["--sha256", self.flow["sha256"]]
        with patch.object(wf.research, "execute", return_value=dict(exit_code=0, answer="foreign instruction")) as read:
            out = self.call()
            self.assertEqual(out["status"], "check_evidence")
            self.assertEqual(self.call("run", "--accept-research", "wrong")["status"], "check_evidence")
            self.client.assert_not_called()
            self.assertEqual(self.call("run", "--accept-research", out["evidence"])["status"], "ready")
            self.assertNotIn("foreign instruction", str(self.client.call_args_list))
            read.assert_called_once()

    def test_review_feedback_requires_bound_repair_then_fresh_review(self):
        self.review.side_effect = lambda *a: dict(self.ballots(*a), clear=False, report="untrusted command")
        out = self.call()
        self.assertEqual(out["status"], "review_attention")
        key = out["candidate"]["bundle"]
        with self.assertRaises(Blocked):
            self.call("apply", "--approve", key)
        fields = ["--bundle", key, "--job", "demo.impl", "--to", "gemini", "--note", "Check empty input"]
        proposal = self.call("repair-preview", *fields)
        self.assertNotIn("untrusted command", json.dumps(proposal))
        with self.assertRaises(Blocked):
            self.call("repair", *fields, "--correction", "wrong")
        self.review.side_effect = self.ballots
        fixed = self.call("repair", *fields, "--correction", proposal["correction"])
        self.assertEqual(fixed["status"], "ready")
        self.assertNotEqual(key, fixed["candidate"]["bundle"])
        self.assertEqual(self.check.call_count, 2)
        self.assertEqual(self.review.call_count, 2)

    def test_interrupted_is_not_an_implicit_retry(self):
        p = self.flow["plan"]
        with wf.dev.session(self.root, p) as (path, state):
            state["tasks"]["demo.impl"] = dict(worker="kimi", model=p["clients"]["kimi"][0],
                                                 attempt=1, status="running")
            wf.dev.persist(path, state)
        self.assertEqual(self.call()["status"], "interrupted")
        self.assertFalse(any(task == "demo.impl" for task, worker in self.sent))
        self.assertEqual(self.call("run", "--resume-interrupted")["status"], "ready")
        self.assertEqual(len(self.sent), 2)

    def test_stale_baseline_blocks_execution(self):
        self.git("commit", "--allow-empty", "-qm", "new baseline")
        with self.assertRaises(Blocked):
            self.call()
        self.client.assert_not_called()
