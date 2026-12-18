import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import check_candidate, planner, workflow as wf
from scripts.snapshot import Blocked


class ProjectTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.git("init", "-q", "-b", "main")
        self.write(".gitignore", ".local/\n")
        self.write("scripts/dispatch.py", "def retry(): pass\n")
        self.write("scripts/routing.py", "value = 1\n")
        self.write("scripts/middle.py", "from . import dispatch\n")
        self.write("scripts/quota.py", "from scripts.middle import dispatch\nimport scripts.routing\n")
        self.write("scripts/client.py", "from scripts import quota\n")
        self.write("tests/test_client.py", "import scripts.client\n")
        self.write("tests/test_dispatch.py", "import scripts.dispatch\n")
        self.save()
        self.flow_args = ["--repo", str(self.root), "--project", "--goal", "add count and summary",
                          "--target", "scripts/summary.py", "--target", "scripts/count.py", "--new",
                          "--after", "scripts/summary.py=scripts/count.py", "--allow", "kimi", "--allow", "gemini"]
        self.book = wf.mc.legacy(wf.mc.MODELS)

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-c", "core.autocrlf=false", "-c", "core.hooksPath=NUL",
             "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
             "-c", "commit.gpgsign=false", *args], cwd=self.root,
            env={k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")})

    def write(self, name, value):
        file = self.root / name
        file.parent.mkdir(exist_ok=True, parents=True)
        file.write_text(value, encoding="utf8", newline="\n")

    def save(self):
        self.git("add", ".")
        self.git("commit", "-qm", "fixture")

    def test_chinese_goal_discovers_transitive_edges_and_regression_tests(self):
        out = planner.analyze(self.root, "派单额度", None, [])
        self.assertEqual(out["batches"], [["scripts/dispatch.py", "scripts/routing.py"], ["scripts/quota.py"]])
        self.assertIn("tests/test_client.py", out["affected_tests"])
        self.assertIn("scripts/middle.py", out["suggested_support"])
        self.assertEqual(out["sha256"], planner.analyze(self.root, "派单额度", None, [])["sha256"])
        self.assertNotIn("def retry", json.dumps(out))
        self.assertFalse((self.root / ".local").exists())

    def test_named_scope_overrides_rank_and_options_feed_workflow(self):
        out = planner.analyze(self.root, "额度重派", ["scripts/dispatch.py"], [])
        self.assertEqual(out["status"], "suggested")
        flow = wf.plan(wf.parse(["--repo", str(self.root), "--goal", "额度重派", "--allow", "kimi",
                                 *out["workflow_options"], "preview"]), self.book)
        self.assertEqual(flow["plan"]["project"]["depends"], out["depends"])
        self.assertEqual([j["path"] for j in flow["plan"]["jobs"]], ["scripts/dispatch.py", "tests/test_dispatch.py"])

    def test_unknown_goal_dirty_and_unsafe_scope(self):
        out = planner.analyze(self.root, "新需求", None, [])
        self.assertIn("no_match", out["blockers"])
        self.assertFalse(out["workflow_options"])
        for target in ("../scripts/dispatch.py", "tests/test_client.py", "scripts/missing.py"):
            with self.assertRaises(Blocked):
                planner.analyze(self.root, "example", [target], [])
        self.write("scripts/client.py", "value = 3\n")
        with self.assertRaises(Blocked):
            planner.analyze(self.root, "额度", None, [])

    def test_no_execution_or_source_dump(self):
        self.write("scripts/shy.py", "raise Exception('private fixture')\n")
        self.write("scripts/bad.py", "not! valid\n")
        self.write("scripts/secrets.py", "raise Exception('private fixture')\n")
        self.save()
        out = planner.analyze(self.root, "scripts/shy.py", None, [])
        self.assertEqual(out["skipped"]["parse"], 1)
        self.assertNotIn("private fixture", json.dumps(out))
        self.assertEqual(out["tasks"][0]["target"], "scripts/shy.py")

    def test_oversized_aggregate_only_suggests_unblocked_first_steps(self):
        self.write("scripts/quota.py", "import scripts.dispatch\n#" + "x"*33000 + "\n")
        self.save()
        out = planner.analyze(self.root, "test", ["scripts/dispatch.py", "scripts/quota.py"], [])
        self.assertEqual(out["oversized"], ["scripts/quota.py"])
        self.assertFalse(out["workflow_options"])
        self.assertEqual([p["target"] for p in out["first_steps"]], ["scripts/dispatch.py"])
        self.assertIn("scripts/dispatch.py", out["first_steps"][0]["workflow_options"])

    def test_js_ts_and_csharp(self):
        files = {"src/a.ts": "import {b} from './b.js';", "src/b.ts": "export const b=1;",
                 "src/lib/index.js": "exports.x=1;", "src/app.js": "require('./lib');",
                 "src/Root.cs": "class Root { Child field; }", "src/Child.cs": "class Child {}"}
        graph, failed = planner.references(files)
        self.assertFalse(failed)
        self.assertEqual(graph["src/a.ts"], {"src/b.ts"})
        self.assertEqual(graph["src/app.js"], {"src/lib/index.js"})
        self.assertEqual(graph["src/Root.cs"], {"src/Child.cs"})

    def test_cycle_reports_component_not_its_consumers(self):
        self.write("scripts/dispatch.py", "from scripts import quota\n")
        self.save()
        out = planner.analyze(self.root, "test", ["scripts/dispatch.py", "scripts/quota.py", "scripts/client.py"], [])
        self.assertEqual(out["cycles"], [["scripts/dispatch.py", "scripts/quota.py"]])
        self.assertFalse(out["workflow_options"])
        self.assertIn("cycle", out["blockers"])
        for extra in ["scripts/count.py=scripts/summary.py", "x=y", "scripts/count.py=scripts/count.py"]:
            with self.assertRaises(Blocked):
                wf.plan(wf.parse(self.flow_args+["--after", extra, "preview"]), self.book)

    def setup_dispatch(self, extra=()):
        argv = self.flow_args + list(extra)
        self.flow = wf.plan(wf.parse(argv + ["preview"]), self.book)
        self.args = wf.parse(argv + ["run", "--sha256", self.flow["sha256"], "--approve-review", "--host-gemini"])
        self.sent = []
        self.enterContext(patch.object(wf.activity, "Stage"))
        for owner, attr in ((wf.dev, "live_capacity"), (wf.coordinate, "capacity")):
            self.enterContext(patch.object(owner, attr, side_effect=lambda workers: dict.fromkeys(workers, 75)))
        self.enterContext(patch.object(wf.dev, "live_client", side_effect=self.generate))
        self.check = self.enterContext(patch.object(check_candidate, "isolated", return_value=True))
        self.review = self.enterContext(patch.object(wf.dev, "review_candidate",
            side_effect=lambda repo, p, bundle, *args: dict(status="complete", exit_code=0, clear=True, bundle=bundle)))

    def generate(self, worker, job, stop):
        path = job["path"]
        self.sent.append(path)
        if path == "scripts/count.py" and self.sent.count(path) == 1:
            raise TimeoutError
        return (f"diff --git a/{path} b/{path}\nnew file mode 100644\n"
                f"--- /dev/null\n+++ b/{path}\n@@ -0,0 +1,1 @@\n+value = 1\n")

    def test_recovery_opens_gate_only_after_both_prerequisites(self):
        self.setup_dispatch()
        result = wf.execute(self.args, self.flow)
        self.assertTrue(result["candidate"]["ready"])
        self.assertEqual(set(self.sent[:2]), {"scripts/count.py", "tests/test_count.py"})
        self.assertEqual(self.sent[2], "scripts/count.py")
        self.assertEqual(set(self.sent[3:]), {"scripts/summary.py", "tests/test_summary.py"})
        self.assertEqual(wf.execute(self.args, self.flow)["status"], "ready")
        self.assertEqual(len(self.sent), 5)
        self.check.assert_called_once()
        self.review.assert_called_once()

    def test_failure_and_resume_cannot_bypass_dependencies(self):
        self.setup_dispatch(["--retries", "0"])
        for _ in range(2):
            self.assertEqual(wf.execute(self.args, self.flow)["status"], "generation_incomplete")
        self.assertEqual(len(self.sent), 2)
        self.assertFalse(any("summary" in p for p in self.sent))
        self.check.assert_not_called()
        self.review.assert_not_called()

    def test_implicit_graph_and_explicit_edges_bound_to_fingerprint(self):
        base = ["--repo", str(self.root), "--goal", "update scripts/quota.py and scripts/routing.py",
                "--allow", "kimi", "--new-test"]
        plan = wf.plan(wf.parse(base + ["--project", "preview"]), self.book)["plan"]
        self.assertEqual(plan["jobs"][0]["depends"], ["routing.impl", "test_routing.test"])
        plain = wf.plan(wf.parse(base + ["preview"]), self.book)["plan"]
        self.assertNotEqual(plan["sha256"], plain["sha256"])
        self.assertNotIn("depends", plain["jobs"][0])
        with self.assertRaises(Blocked):
            wf.plan(wf.parse(base + ["--after", "a=b", "preview"]), self.book)

    def setup_batches(self, extra=("--share-interfaces",), goal=None):
        self.events = []
        self.prompts = {}
        if goal:
            self.flow_args = self.flow_args[:3] + ["--goal", goal, "--new", "--allow", "kimi"]
        self.setup_dispatch(["--batch-size", "1", *extra])
        self.check.side_effect = lambda files: self.events.append(set(files)) or True

    def scripted(self, worker, job, stop):
        tid = job["id"]
        self.sent.append(tid)
        self.prompts.setdefault(tid, []).append(job["prompt"])
        body = "value = 1"
        if tid == "count.impl":
            param = "states" if self.sent.count(tid) == 1 else "labels"
            body = f"def count({param}, mode='internal_literal'):\n    return 3\n# private_note"
        path = job["path"]
        lines = body.splitlines()
        return (f"diff --git a/{path} b/{path}\nnew file mode 100644\n--- /dev/null\n+++ b/{path}\n"
                f"@@ -0,0 +1,{len(lines)} @@\n" + "".join("+" + line + "\n" for line in lines))

    def test_batch_context_is_verified_minimal_and_cumulative(self):
        self.generate = self.scripted
        self.setup_batches()
        out = wf.execute(self.args, self.flow)
        self.assertEqual(out["status"], "ready")
        self.assertEqual(self.events[0], {"scripts/count.py", "tests/test_count.py"})
        self.assertTrue(self.events[0] < self.events[1])
        self.assertEqual(len(out["candidate"]["integration"]["passed"]), 2)
        for tid in ["summary.impl", "test_summary.test"]:
            prompt = self.prompts[tid][0]
            self.assertIn("count(states, mode?)", prompt)
            self.assertNotIn("private_note", prompt)
            self.assertNotIn("internal_literal", prompt)
            self.assertIn("context_sha256", out["candidate"]["tasks"][tid])
        self.assertNotIn("API metadata", self.prompts["test_count.test"][0])
        self.assertEqual(self.git("status", "--porcelain"), b"")
        self.assertEqual(wf.execute(self.args, self.flow)["status"], "ready")
        self.assertEqual(len(self.sent), 4)
        self.assertEqual(len(self.events), 2)
        self.review.assert_called_once()
        wf.dev.apply(self.root, self.flow["plan"], out["candidate"]["bundle"])
        self.assertTrue((self.root/"scripts/summary.py").is_file())

    def test_batch_sharing_off_by_default_and_plan_bound(self):
        self.generate = self.scripted
        self.setup_batches([])
        other = wf.plan(wf.parse(self.flow_args + ["--batch-size", "1", "--share-interfaces", "preview"]), self.book)
        self.assertNotEqual(other["sha256"], self.flow["sha256"])
        self.assertEqual(wf.execute(self.args, self.flow)["status"], "ready")
        self.assertNotIn("API metadata", self.prompts["summary.impl"][0])
        with self.assertRaises(Blocked):
            wf.plan(wf.parse(self.flow_args + ["--share-interfaces", "preview"]), self.book)

    def test_batch_stops_before_downstream_and_resumes_at_failed_check(self):
        self.generate = self.scripted
        self.setup_batches()
        self.check.side_effect = [Blocked("isolated environment not available"), True, True]
        self.assertEqual(wf.execute(self.args, self.flow)["status"], "verification_failed")
        self.assertEqual(set(self.sent), {"count.impl", "test_count.test"})
        self.review.assert_not_called()
        self.assertEqual(wf.execute(self.args, self.flow)["status"], "ready")
        self.assertEqual(len(self.sent), 4)
        self.assertEqual(self.check.call_count, 3)

    def test_second_batch_retry_keeps_first_and_transmits_same_metadata(self):
        self.generate = self.scripted
        self.setup_batches()
        self.check.side_effect = [True, False, True]
        self.assertEqual(wf.execute(self.args, self.flow)["status"], "ready")
        self.assertEqual(self.sent.count("count.impl"), 1)
        self.assertEqual(self.sent.count("summary.impl"), 2)
        self.assertEqual(self.sent.count("test_summary.test"), 1)
        for prompt in self.prompts["summary.impl"]:
            self.assertEqual(prompt.count("count(states, mode?)"), 1)

    def test_batch_repair_rebuilds_changed_interface_consumers_before_review(self):
        self.generate = self.scripted
        self.setup_batches()
        self.review.side_effect = lambda repo, p, bundle, *args: dict(
            status="complete", exit_code=0, clear=self.review.call_count > 1, bundle=bundle)
        out = wf.execute(self.args, self.flow)
        self.assertEqual(out["status"], "review_attention")
        self.args.action = "repair-preview"
        self.args.bundle, self.args.job = out["candidate"]["bundle"], "count.impl"
        self.args.to, self.args.note = "kimi", "rename parameter"
        self.args.correction = wf.execute(self.args, self.flow)["correction"]
        self.args.action = "repair"
        fixed = wf.execute(self.args, self.flow)
        self.assertEqual(fixed["status"], "ready")
        self.assertNotEqual(fixed["candidate"]["bundle"], self.args.bundle)
        self.assertEqual(self.check.call_count, 4)
        for tid in ("summary.impl", "test_summary.test"):
            self.assertEqual(len(self.prompts[tid]), 2)
            self.assertIn("count(labels, mode?)", self.prompts[tid][-1])

    def test_five_modules_fit_in_multiple_batches(self):
        self.generate = self.scripted
        self.setup_batches(goal=" ".join(f"scripts/demo{i}.py" for i in range(5)))
        self.assertEqual(wf.execute(self.args, self.flow)["status"], "ready")
        self.assertEqual(list(map(len, self.events)), [2, 4, 6, 8, 10])
        self.review.assert_called_once()

    def test_planner_support_budget_is_local_only(self):
        self.write("scripts/helper.py", "# local_only\n#" + "x"*34000 + "\n")
        self.write("scripts/dispatch.py", "import scripts.helper\n")
        self.save()
        out = planner.analyze(self.root, "dispatch", None, [])
        self.assertFalse(out["workflow_options"])
        self.assertEqual(out["batch_blockers"], [])
        plan = wf.plan(wf.parse(["--repo", str(self.root), "--goal", "dispatch", "--allow", "kimi",
                                 *out["batch_options"], "preview"]), self.book)["plan"]
        self.assertIn("scripts/helper.py", plan["support"])
        self.assertNotIn("local_only", json.dumps(plan))

    def test_js_export_metadata_skips_bodies_comments_and_literals(self):
        job = {"path": "src/tool.ts"}
        row = {"diff": "a\nb\nc\nd\ne\n+/*\n+export const fake = 1;\n+*/\n"
               "+export function count(items: string[]) { return 1; }\n"
               "+const sample = \x60\n+export const ignored = 'hidden';\n+\x60;\n"
               "+exports.more = () => 1;\n"}
        self.assertEqual(wf.integration.api(job, row)["exports"], ["count", "more"])

    def test_interface_size_and_batch_size_caps(self):
        jobs = [dict(path=f"{i}.py", id=str(i), prompt="p"*35000, depends=[]) for i in range(4)]
        p = dict(project=dict(batches=[["0.py", "2.py"]]), jobs=jobs)
        wf.integration.bind(p, 2, True)
        self.assertEqual(p["integration"]["batches"], [["0", "1"], ["2", "3"]])
        p["integration"]["max_context_bytes"] = 32
        with self.assertRaises(Blocked):
            wf.integration.handoff(p, {"interfaces_from": ["0"]}, {"0": {"diff": "a\nb\nc\nd\ne\n+x=1\n"}})

    def test_pinned_dependency_is_only_available_inside_verification(self):
        self.write("scripts/dispatch.py", "from ai_jury import findings\n")
        self.save()
        opts = planner.analyze(self.root, "dispatch", None, [])["batch_options"]
        self.assertEqual(opts[-2:], ["--verify-package", "ai_jury"])
        base = ["--repo", str(self.root), "--goal", "dispatch", "--allow", "kimi"]
        plan = wf.plan(wf.parse(base+opts+["preview"]), self.book)["plan"]
        self.assertEqual(plan["integration"]["verify_package"]["ai_jury"], wf.integration.JURY_SOURCES)
        self.assertFalse(any("ai_jury/" in j["prompt"] for j in plan["jobs"]))
        with patch.object(wf.integration, "JURY_SOURCES", "altered"), self.assertRaises(Blocked):
            wf.plan(wf.parse(base+opts+["preview"]), self.book)
        with self.assertRaises(Blocked):
            wf.plan(wf.parse(base+["--verify-package", "ai_jury", "preview"]), self.book)

    def test_mixed_fixture_line_endings_preserve_the_pinned_blob(self):
        path = "tests/fixtures/discount.diff"
        self.write(path, "first\nsecond\n")
        self.save()
        head = self.git("rev-parse", "HEAD").decode().strip()
        (self.root/path).write_bytes(b"first\nsecond\r\n")
        self.assertEqual(wf.integration.fixtures(self.root, head, [path])[path], "first\nsecond\n")
        (self.root/path).write_bytes(b"first\nchanged\r\n")
        with self.assertRaises(Blocked):
            wf.integration.fixtures(self.root, head, [path])

    def test_fixture_is_bound_to_plan_and_kept_out_of_prompts(self):
        path = "tests/fixtures/sample.txt"
        self.write(path, "local fixture 1234\n")
        self.save()
        self.generate = self.scripted
        self.setup_batches(["--fixture", path])
        self.check.side_effect = lambda files, fixtures: fixtures == {path: "local fixture 1234\n"}
        self.assertEqual(wf.execute(self.args, self.flow)["status"], "ready")
        self.assertNotIn("local fixture 1234", json.dumps(self.prompts))
        for bad in ("tests/fixtures/sample.py", "tests/fixtures/../sample.txt", "data/sample.txt"):
            with self.assertRaises(Blocked):
                wf.plan(wf.parse(self.flow_args + ["--batch-size", "1", "--fixture", bad, "preview"]), self.book)

    @unittest.skipUnless(os.environ.get("TEAM_REVIEW_TEST_APPCONTAINER") == "1", "requires AppContainer")
    def test_isolated_temporary_directory_and_local_fixture(self):
        code = ("import tempfile, pathlib, unittest\n"
                "class Sample(unittest.TestCase):\n"
                "    def test_create(self):\n"
                "        with tempfile.TemporaryDirectory() as folder:\n"
                "            self.assertEqual(pathlib.Path(folder).parent, pathlib.Path.cwd()/'_scratch')\n"
                "            self.assertEqual(pathlib.Path('tests/fixtures/data.txt').read_text(), 'sample')\n")
        self.assertTrue(check_candidate.isolated({"tests/test_case.py": code}, container_temp=True,
                                                 fixtures={"tests/fixtures/data.txt": "sample"}))
