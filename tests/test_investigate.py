import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import activity, investigate as flow
from scripts.snapshot import Blocked

ALL = ["kimi", "codex", "gemini"]
URL = "https://example.org/release"
PAGE = flow.web.page("The version is stable. Unrelated page text.")
REVIEW = dict(assessment="Check scope", conflicts=[])
ANSWER = dict(findings=[dict(claim="stable", ids=["E2"])], limitations="one release")


class PlanTests(unittest.TestCase):
    def test_three_seats_distinct_roles(self):
        p = flow.plan("release", ALL, ALL, [URL, URL, URL+"/2"])
        self.assertEqual([j["worker"] for j in p["jobs"]], ["kimi", "gemini", "codex", "gemini", "codex"])
        self.assertEqual(p["limits"], dict(search_seats=1, pages=2, model_calls=5))
        self.assertEqual(p, flow.plan("release", ALL[::-1], ALL, [URL, URL+"/2"]))

    def test_separate_permissions(self):
        p = flow.plan("release", ["codex"], ["gemini"])
        self.assertFalse(p["host_gemini"])
        self.assertEqual({j["worker"] for j in p["jobs"]}, {"codex"})
        p = flow.plan("release", ["codex"], ["gemini"], [URL])
        self.assertTrue(p["host_gemini"])
        self.assertEqual([j["worker"] for j in p["jobs"][:2]], ["codex", "gemini"])

    def test_reject_bad_scope(self):
        for urls in [["https://localhost/"], ["http://example.org"], [URL+str(n) for n in range(4)]]:
            with self.assertRaises(Blocked):
                flow.plan("test", ALL, ALL, urls)
        with self.assertRaises(Blocked):
            flow.plan("test", ["kimi"], [], [URL])

    @patch.object(flow, "process")
    def test_preflight_before_calls(self, process):
        p = flow.plan("test", ALL, ALL, [URL])
        with self.assertRaises(Blocked):
            flow.execute(p, p["sha256"])
        with self.assertRaises(Blocked):
            flow.execute(p, "wrong", True)
        p["jobs"][0]["worker"] = "codex"
        with self.assertRaises(Blocked):
            flow.execute(p, p["sha256"], True)
        process.assert_not_called()


class EvidenceTests(unittest.TestCase):
    def test_reject_invented_ids_and_urls(self):
        for ids in ([], ["E9"], ["E2", "E2"], "E2"):
            with self.assertRaises(Blocked):
                flow.parse(json.dumps(dict(ANSWER, findings=[dict(claim="fact", ids=ids)])), {"E2"}, False)
        with self.assertRaises(Blocked):
            flow.parse(json.dumps(dict(ANSWER, limitations=URL)), {"E2"}, False)
        with self.assertRaises(Blocked):
            flow.parse(json.dumps(dict(REVIEW, conflicts=[dict(ids=["E2"], issue="test")])), {"E2"}, True)

    def test_digest_redacts_links(self):
        e = flow.evidence_table([dict(role="search", worker="codex", evidence_id="E1",
                                     sources=[URL], status="ok", answer="see "+URL+"?ref=x")])
        data = json.dumps(flow.digest(e))
        self.assertNotIn("ref=x", data)
        self.assertNotIn("/release", data)
        self.assertIn("example.org", data)

    def test_conflict_and_mixed_basis(self):
        p = flow.plan("test", ALL, ALL, [URL])
        evidence = dict(E1=dict(kind="search_lead", sources=[URL]), E2=dict(kind="quote_matched", sources=[URL]))
        reports = [dict(status="ok", worker=w) for w in ALL]
        for flagged in (False, True):
            review = dict(REVIEW, conflicts=[dict(ids=["E1", "E2"], issue="dates")] if flagged else [])
            summary = dict(ANSWER, findings=[dict(ids=["E1", "E2"], claim="year")])
            out = flow.result(p, reports, evidence, review, summary)
            self.assertEqual(out["sources"], {URL: ["E1", "E2"]})
            self.assertEqual(out["findings"][0]["basis"], "disputed" if flagged else "mixed")
            self.assertTrue(out["needs_review"])


class ExecutionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)/".local"/"activity"
        self.stage = activity.Stage("research", "public", folder=self.folder)
        self.addCleanup(self.stage.finish, 0)
        self.enterContext(patch.object(activity, "Stage", return_value=self.stage))

    @patch.object(flow.web, "fetch", return_value=PAGE)
    @patch.object(flow.web, "kimi_search", return_value=[dict(title="Result", snippet="ok", url=URL)])
    def test_real_pipeline_with_stub_clients(self, search, fetch):
        p = flow.plan("version question", ALL, ALL, [URL, URL])
        prompts = []
        def analyze(worker, prompt, tools):
            self.assertFalse(tools)
            prompts.append(prompt)
            if prompt.startswith(flow.r.READ):
                return json.dumps(dict(answer="stable", quote="version is stable")), 0
            if prompt.startswith("Only summarize"):
                return "stable [1]", 0
            if flow.CHALLENGE in prompt:
                return json.dumps(REVIEW), 0
            return json.dumps(ANSWER), 0
        with patch.object(flow.r, "analyze", side_effect=analyze):
            out = flow.execute(p, p["sha256"], True)
        self.assertEqual(out["exit_code"], 0)
        self.assertEqual(out["findings"][0]["basis"], "quote_matched")
        self.assertEqual(len(prompts), 4)
        self.assertIn("Check scope", prompts[-1])
        self.assertNotIn("Unrelated", prompts[-1])
        self.assertNotIn(URL, prompts[-1])
        search.assert_called_once()
        fetch.assert_called_once_with(URL)
        row, = activity.recent(self.folder)
        self.assertEqual([j[0] for j in row["jobs"]], ["search", "read", "challenge", "synthesis"])
        for private in ("question", "example.org", "stable", "Check scope"):
            self.assertNotIn(private, self.stage.path.read_text())

    def test_missing_review_retains_successes(self):
        p = flow.plan("version", ["codex"], ["codex"])
        answer = dict(ANSWER, findings=[dict(claim="lead", ids=["E1"])])
        with patch.object(flow.r, "analyze", side_effect=[("see "+URL, 1), TimeoutError, (json.dumps(answer), 0)]):
            out = flow.execute(p, p["sha256"])
        self.assertEqual(out["exit_code"], 3)
        self.assertEqual(out["conflict_check"], "unavailable")
        self.assertEqual(out["findings"][0]["basis"], "search_only")
        self.assertTrue(out["single_model"])
        self.assertTrue(out["needs_review"])

    def test_no_evidence_stops_model_calls(self):
        p = flow.plan("version", ["codex"], [])
        with patch.object(flow.r, "analyze", side_effect=RuntimeError("private detail")) as model:
            out = flow.execute(p, p["sha256"])
        model.assert_called_once()
        self.assertEqual(out["exit_code"], 3)
        self.assertNotIn("private detail", json.dumps(out))
        self.assertEqual(out["reports"][0]["error"], "RuntimeError")
        self.assertEqual(out["reports"][1]["error"], "no usable evidence")
        self.assertFalse(out["findings"])
