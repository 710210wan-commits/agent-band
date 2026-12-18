import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import coordinate as c, model_choices as mc, research_policy as rp, research, routing
from scripts.snapshot import Blocked, Snapshot


def book_with(**changes):
    profiles = {}
    for w, attrs in changes.items():
        profiles[routing.key(w, research.MODELS[w])] = dict(routing.default(w, {}), **attrs)
    return dict(mc.legacy(mc.MODELS), profiles=profiles)


class HostTests(unittest.TestCase):
    def setUp(self):
        self.book = mc.legacy(mc.MODELS)
        self.enterContext(patch.object(rp, "samples", return_value=[]))

    def route(self, *args):
        return c.prepare(c.parse(args), self.book)[0]

    def test_local_scope_does_not_load_project_or_contact_client(self):
        with patch.object(c, "capacity") as sample, patch.object(c.develop, "preview") as read:
            for task in ("解释这段代码", "修复单行拼写"):
                out = self.route("--task", task, "--check-quota", "preview")
                self.assertEqual(out["mode"], "self")
                self.assertNotIn("sha256", out)
            self.assertEqual(self.route("--task", "征求架构建议", "recommend")["mode"], "self")
            sample.assert_not_called()
            read.assert_not_called()

    def test_mixed_or_wrong_scope_blocks(self):
        for args in (["--task", "先调研再实现"], ["--task", "调研某项私密内容"],
                     ["--intent", "build", "--question", "private"],
                     ["--intent", "research", "--scope", "working"], ["--intent", "review", "--allow", "kimi"]):
            with self.subTest(args=args), self.assertRaises(Blocked):
                self.route(*args, "preview")
        self.assertEqual(c.classify("跨模块实现", "build"), ("build", "large", "feature"))

    def test_development_profiles_and_reserve(self):
        self.book = book_with(kimi={"reserve": 30}, gemini={"strengths": ["impl"]})
        args = ["--task", "修复缺陷", "--allow", "kimi", "--allow", "gemini"]
        out = self.route(*args, "recommend")
        self.assertEqual(out["workers"], ["gemini"])
        with patch.object(c, "capacity", return_value=dict(kimi=65, gemini=41)):
            out = self.route(*args, "--check-quota", "recommend")
        self.assertEqual([d["worker"] for d in out["decisions"]], ["gemini", "kimi"])
        self.assertTrue(out["independence"]["kimi"]["same_origin"])
        self.assertEqual(out["kind"], "fix")

    def test_manual_role_without_permission(self):
        out = self.route("--intent", "build", "--preset", "双席并行", "--allow", "kimi", "recommend")
        self.assertEqual(out["mode"], "blocked")

    def test_no_implicit_third_reviewer(self):
        with patch.object(c, "capture", return_value=Snapshot("staged", "a", "a", (), 0, b"")):
            p = self.route("--task", "代码审查", "preview")
            self.assertEqual(p["mode"], "empty")
            self.assertNotIn("sha256", p)
        p = self.route("--task", "三审", "recommend")
        self.assertEqual(p["panel"], "dual")
        self.assertNotIn("gemini", p["workers"])
        with patch.object(c, "capacity", return_value={"kimi": 0}), self.assertRaises(Blocked):
            self.route("--intent", "review", "--check-quota", "recommend")

    def test_review_recaptures_and_binds_mock(self):
        args = ["--intent", "review", "--mock"]
        snap = Snapshot("staged", "a", "a", ("a",), 0, b"diff")
        changed = Snapshot("staged", "a", "a", ("a",), 0, b"next")
        with patch.object(c, "capture", return_value=snap):
            p = self.route(*args, "preview")
            self.assertNotEqual(p["sha256"], self.route("--intent", "review", "preview")["sha256"])
        with patch.object(c, "capture", return_value=changed), patch.object(c.review, "run_review") as send, \
                patch.object(c.activity, "Stage"), self.assertRaises(Blocked):
            c.run(c.parse([*args, "run", "--sha256", p["sha256"]]), p, None)
        send.assert_not_called()

    def test_research_boundaries_and_hash(self):
        args = ["--task", "调研 internal phrase", "--question", "public", "--size", "tiny",
                "--allow", "codex", "--allow", "kimi", "--check-quota"]
        with patch.object(c, "capacity", return_value={"codex": 50, "kimi": 0}):
            p = self.route(*args, "preview")
        self.assertNotIn("internal phrase", json.dumps(p))
        self.assertEqual(p["workers"], ["codex"])
        self.assertEqual(p["calls"], 1)
        with patch.object(c, "capacity", return_value={"codex": 0, "kimi": 60}):
            other = self.route(*args, "preview")
        self.assertNotEqual(other["sha256"], p["sha256"])
        with patch.object(c.research, "execute") as send, self.assertRaises(Blocked):
            c.run(c.parse([*args, "run", "--sha256", p["sha256"]]), other, None)
        send.assert_not_called()

    def test_saved_seats_are_an_upper_bound_when_requested(self):
        self.book["research"] = dict(search=["kimi", "codex"], read=["codex"])
        p = self.route("--intent", "research", "--gui-research", "--allow", "codex", "--allow", "gemini",
                       "--question", "q", "--url", "https://example.org/", "preview")
        self.assertEqual(p["workers"], ["codex"])
        self.assertEqual(p["calls"], 4)
        self.assertEqual(p["plan"]["pools"]["read"], ["codex"])

    def test_no_send_without_explicit_scope_and_host_gate(self):
        for opts in ([], ["--allow", "gemini"], ["--check-quota"],
                     ["--check-quota", "--allow", "gemini"]):
            args = ["--intent", "research", "--question", "q", *opts]
            with patch.object(c, "capacity", return_value={"gemini": 60}):
                p = self.route(*args, "preview")
            with self.subTest(opts=opts), self.assertRaises(Blocked):
                c.run(c.parse([*args, "run", "--sha256", p["sha256"]]), p, None)


class ResearchWeightsTests(unittest.TestCase):
    def choose(self, book, capacity, rows=()):
        chooser = rp.Picker(book, capacity, rows)
        return chooser("search", ["kimi", "codex"], ["kimi", "codex"], None, dict(kimi=0, codex=0))[0]

    def test_capabilities_and_billing(self):
        book = book_with(codex={"strengths": ["search"]})
        mc.validate_book(book)
        self.assertEqual(self.choose(book, {}), "codex")
        self.assertEqual(self.choose(book, {"codex": 8, "kimi": 50}), "kimi")
        self.assertEqual(self.choose(book_with(kimi={"billing": "metered"}), {}), "codex")
        with self.assertRaises(Blocked):
            self.choose(book_with(codex={"reserve": 30}, kimi={"avoid": ["search"]}), {"codex": 30})

    def test_history_requires_three_per_model(self):
        rows = [dict(worker=w, role="search", status="ok", elapsed_ms=ms)
                for w, ms in [("kimi", 800), ("codex", 300)]] * 3
        self.assertEqual(self.choose(book_with(), {}, rows[:-1]), "kimi")
        self.assertEqual(self.choose(book_with(), {}, rows), "codex")

    def test_measurements_are_bounded_and_private(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/".local"/"activity"/"stats.json"
            job = dict(worker="kimi", model=research.MODELS["kimi"], role="search",
                       status="ok", seconds=1.5, answer="private", sources=["https://example.org/"])
            rp.remember([job]*130, path)
            self.assertEqual(len(rp.samples(path)), 120)
            self.assertEqual(rp.samples(path)[0]["elapsed_ms"], 1500)
            self.assertNotIn("private", path.read_text())
            self.assertNotIn("https", path.read_text())
            path.write_text("corrupt")
            self.assertEqual(rp.samples(path), [])
