import unittest

from scripts import model_choices as mc, routing as rt


class RoutingTests(unittest.TestCase):
    def setUp(self):
        self.seats = rt.active({}, mc.MODELS, {})
        self.k = self.seats["kimi"]
        self.g = self.seats["gemini"]

    def advice(self, roles=mc.ROLES, kind="fix", size="normal", purpose="build", **quota):
        return rt.recommend(roles, self.seats, kind, size, purpose, quota)

    def test_strict_profile_data(self):
        for bad in (dict(avoid=["ui"], strengths=["ui"]), dict(reserve=True), dict(auto=["review"]),
                    dict(reserve=-1), dict(reserve=101), dict(origin="openai"), dict(billing="free"),
                    dict(strengths=[{}]), dict(avoid=["ui", "ui"]), dict(key="private")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                rt.validate(dict(self.k, **bad), self.k)

    def test_host_triage(self):
        for inputs, mode in [({"size": "tiny"}, "self"), ({"purpose": "opinion"}, "consult"),
                             ({"purpose": "review"}, "review")]:
            result = self.advice(**inputs)
            self.assertEqual(result["mode"], mode)
            self.assertFalse(result["decisions"])
        self.assertEqual(self.advice(size="large")["mode"], "parallel")
        self.assertEqual(self.advice(kimi=0)["mode"], "single")

    def test_reserve_unknown_threshold_and_exhaustion(self):
        self.k.update(reserve=25)
        for pct in [None, 0, 25, "unavailable"]:
            self.assertEqual(self.advice(kimi=pct, gemini=0)["mode"], "blocked")
        self.assertEqual(self.advice(kimi=26, gemini=0)["mode"], "single")

    def test_manual_respects_availability_and_authorization(self):
        self.k.update(reserve=80, auto=[], avoid=["fix"])
        roles = mc.BUILTINS["Kimi 单席"]
        self.assertEqual(self.advice(roles, size="tiny", kimi=10)["mode"], "single")
        for pct in (0, "unavailable"):
            self.assertEqual(self.advice(roles, kimi=pct, gemini=90)["mode"], "blocked")
        del self.seats["kimi"]
        self.assertEqual(self.advice(roles)["mode"], "blocked")

    def test_ranking_priorities_and_explanations(self):
        def first(**capacity):
            return self.advice(**capacity)["decisions"][0]
        self.k.update(billing="metered")
        self.assertEqual(first()["worker"], "gemini")
        self.k.update(strengths=["fix"])
        self.assertEqual(first()["worker"], "kimi")
        self.assertIn("额度偏低", first(kimi=19, gemini=75)["excluded"]["kimi"])
        self.g.update(avoid=["impl"])
        self.assertEqual(first(kimi=19, gemini=75)["worker"], "kimi")

    def test_origins_and_external_opt_in(self):
        ext = rt.default("external", {"external": {"kind": "openai"}})
        self.assertEqual(ext["auto"], [])
        self.assertEqual(ext["origin"], "unknown")
        self.seats["external"] = ext
        decisions = [dict(worker=w) for w in self.seats]
        info = rt.independence(decisions, self.seats, "dual")
        self.assertEqual(info["kimi"]["same_origin"], ["kimi"])
        self.assertFalse(info["external"]["known"])
        self.assertFalse(info["gemini"]["same_origin"])
        ext.update(origin="openai")
        trio = rt.independence(decisions, self.seats, "trio")
        self.assertEqual(trio["external"]["same_origin"], ["codex"])
        self.assertEqual(trio["gemini"]["same_origin"], ["gemini"])

    def test_history_requires_comparable_first_attempts(self):
        history = [dict(id="a.impl", worker=w, elapsed_ms=ms, status="ok", attempt=1)
                   for w, ms in [("kimi", 60), ("gemini", 15)] for _ in range(3)]
        payload = dict(jobs=[dict(id="b.impl")])
        rules = rt.prepare(payload, mc.ROLES, self.seats, "general")
        def pick(rows):
            return rt.decide(payload["jobs"], "single", mc.ROLES, rules, {}, rows)[0]["worker"]
        self.assertEqual(pick(history), "gemini")
        for change in (dict(attempt=2), dict(id="a.test")):
            self.assertEqual(pick(history[:-1] + [dict(history[-1], **change)]), "kimi")
        for row in history[3:]:
            row["status"] = "timeout"
        self.assertEqual(pick(history), "kimi")
