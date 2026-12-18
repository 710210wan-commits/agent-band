import copy
import unittest

from scripts.dispatch import simulate


BOTH = {"kimi", "gemini"}


def job(name, worker="kimi", *paths, **kw):
    return dict(id=name, worker=worker, writes=list(paths) or [name + ".py"],
                packet="task.md", delay_ms=6, timeout_ms=500) | kw


class DispatchTests(unittest.TestCase):
    def test_malformed_requests_rejected_before_start(self):
        for field, value in (("id", ""), ("worker", "other"), ("argv", ["cmd"]),
                             ("timeout_ms", 0), ("delay_ms", True), ("depends", "a"),
                             ("writes", []), ("writes", ["x", "X"]), ("outcome", "ok-ish")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                simulate([job("x") | {field: value}], BOTH)
        for options in ({"limit": 0}, {"limit": 3}, {"quota": {"kimi": True}},
                        {"quota": {"kimi": -1}}, {"quota": {"g": None}}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                simulate([], BOTH, **options)

    def test_windows_unsafe_names_and_file_directory_conflict(self):
        for name in ("C:/file", "../t", "/a", "a//b", "a/./b", ".gIT/config",
                     "bad. /file", "a:b", r"a\b", "a/NUL.py", "LINK~1/a", "tmp/*",
                     ".env", "secrets/api", "a.pem", ".local/job.json", "a/"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                simulate([job("x", "kimi", name)], BOTH)
        a, b = simulate([job("a", "kimi", "thing"), job("b", "gemini", "THING/x")],
                        BOTH)["tasks"].values()
        self.assertGreaterEqual(b["start_ms"], a["end_ms"])

    def test_scope_quota_and_blocked_dependencies(self):
        jobs = [job("a", depends=["b"]), job("b", depends=["g"]),
                job("g", "gemini"), job("k")]
        r = simulate(jobs, {"kimi"}, quota={"kimi": None, "gemini": 80})
        self.assertEqual(r["status"], "incomplete")
        self.assertEqual([row["status"] for row in r["tasks"].values()],
                         ["blocked", "blocked", "unauthorized", "ok"])
        self.assertEqual(r["warnings"], ["kimi:unknown_quota"])
        self.assertEqual(simulate(jobs, set())["peak"], 0)
        r = simulate(jobs, BOTH, quota={"kimi": 19, "gemini": 0})
        self.assertEqual(r["tasks"]["g"]["status"], "exhausted")
        self.assertNotIn("start_ms", r["tasks"]["g"])
        self.assertIn("kimi:low_quota", r["warnings"])
        self.assertEqual(simulate([], BOTH)["peak"], 0)
        self.assertEqual(simulate([job("k")], {"kimi"}, quota={"kimi": 20})["warnings"], [])

    def test_timeout_and_failure_keep_other_results(self):
        jobs = [job("slow", delay_ms=5000, timeout_ms=25),
                job("err", outcome="failed"), job("ok", "gemini"),
                job("child", depends=["slow"]), job("last", depends=["err"])]
        r = simulate(jobs, BOTH)
        self.assertEqual(r["status"], "incomplete")
        self.assertEqual([t["status"] for t in r["tasks"].values()],
                         ["timeout", "failed", "ok", "blocked", "blocked"])
        self.assertLess(r["elapsed_ms"], 2500)
        self.assertEqual(r["tasks"]["ok"]["model"], "gemini-4-neon-high")
        self.assertEqual(r["tasks"]["slow"]["model"], "k3.1-pro[1m]")

    def test_worker_and_casefolded_writes_lock_only_while_busy(self):
        jobs = [job("a", "kimi", "doc", "Src/算法.py", delay_ms=180),
                job("b", "kimi"), job("c", "gemini", "x", "src/算法.py"),
                job("d", "gemini"), job("e", "gemini", depends=["d"])]
        a, b, c, d, e = simulate(jobs, BOTH)["tasks"].values()
        self.assertGreaterEqual(min(b["start_ms"], c["start_ms"]), a["end_ms"])
        self.assertGreaterEqual(e["start_ms"], d["end_ms"])
        self.assertLess(e["start_ms"], a["end_ms"])

    def test_dependencies_out_of_order_and_invalid_graph(self):
        a = job("a", "gemini", depends=["b"])
        b = job("b")
        result = simulate([a, b], BOTH)["tasks"]
        self.assertGreaterEqual(result["a"]["start_ms"], result["b"]["end_ms"])
        for jobs in ([a], [a, b, b], [a, b | {"depends": ["a"]}], [b | {"depends": ["b"]}]):
            with self.subTest(jobs=jobs), self.assertRaises(ValueError):
                simulate(jobs, BOTH)

    def test_parallel_vs_serial_same_plan(self):
        jobs = [job("impl", delay_ms=80), job("test", "gemini", delay_ms=80)]
        before = copy.deepcopy(jobs)
        parallel = simulate(jobs, BOTH)
        serial = simulate(jobs, BOTH, limit=1)
        self.assertEqual(jobs, before)
        self.assertEqual([parallel["peak"], serial["peak"]], [2, 1])
        for report in parallel, serial:
            self.assertEqual(report["status"], "complete")
            self.assertEqual(list(report["tasks"]), ["impl", "test"])
            self.assertTrue(all(t["status"] == "ok" for t in report["tasks"].values()))
        a, b = parallel["tasks"].values()
        self.assertLess(b["start_ms"], a["end_ms"])
        a, b = serial["tasks"].values()
        self.assertGreaterEqual(b["start_ms"], a["end_ms"])
