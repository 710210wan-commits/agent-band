import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from scripts import develop as dev, model_choices as mc
from scripts.dashboard import Dashboard

PAIR = {"kimi", "gemini"}
SPLIT = mc.BUILTINS["双席并行"]
DEEP = mc.BUILTINS["深度协作"]


class PresetTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "prefs.json"
        self.app = Dashboard(self.path)
        self.addCleanup(self.app.server_close)
        self.app.catalogs.read = lambda: {"kimi": [mc.FAST], "gemini": []}

    def change(self, action, name, **values):
        rev = self.app.model_info()["revision"]
        return self.app.model_info(dict(revision=rev, action=action, name=name, **values), preset=True)

    def test_legacy_is_preserved_and_builtins_immutable(self):
        previous = dict(mc.MODELS, kimi=mc.FAST)
        self.path.write_text(json.dumps(previous))
        self.assertEqual(mc.load(self.path), previous)
        before = self.path.read_bytes()
        for op in ("update", "create", "delete"):
            with self.assertRaises(ValueError):
                self.change(op, "自动均衡", **({} if op == "delete" else dict(team=mc.legacy(previous)["custom"]["本机偏好"])))
        self.assertEqual(self.path.read_bytes(), before)
        self.change("activate", "双席并行")
        self.assertEqual(mc.select(mc.read_book(self.path), "本机偏好")["models"], previous)
        self.assertEqual(mc.load(self.path), mc.MODELS)

    def test_crud_stale_tab_and_d5_compatibility(self):
        init = self.app.model_info()
        team = dict(roles=DEEP, models=dict(mc.MODELS, kimi=mc.FAST))
        created = self.change("create", "前端 01", team=team)
        self.assertEqual(created["active"], "前端 01")
        with self.assertRaises(FileExistsError):
            self.app.model_info(dict(revision=init["revision"], action="delete", name="前端 01"), preset=True)
        with self.assertRaises(ValueError):
            self.app.model_info(mc.MODELS)
        self.change("update", "前端 01", team=dict(team, roles=SPLIT))
        self.assertEqual(mc.select(mc.read_book(self.path))["roles"], SPLIT)
        self.change("activate", "Kimi 单席")
        self.assertEqual(self.change("delete", "前端 01")["active"], "Kimi 单席")
        self.change("create", "后端", team=team)
        self.assertEqual(self.change("delete", "后端")["active"], "自动均衡")

    def test_no_extra_fields_invalid_roles_or_undiscovered_models(self):
        team = dict(roles=SPLIT, models=mc.MODELS)
        for bad in [dict(team, allow=["gemini"]), dict(team, roles=dict(SPLIT, impl="codex")),
                    dict(team, models=dict(mc.MODELS, gemini="gemini-4-carbon-high")),
                    dict(team, roles=dict(SPLIT, panel="single")), dict(team, roles=dict(SPLIT, mode="live"))]:
            with self.assertRaises(ValueError):
                self.change("create", "bad", team=bad)
        for name in ["a/b", "", "x"*33, "name\n", "KIMI 单席"]:
            with self.assertRaises(ValueError):
                self.change("create", name, team=team)
        self.assertFalse(self.path.exists())


class AssignmentTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        for path, data in {".gitignore": ".local/\n", "scripts/a.py": "number = 1\n",
                           "tests/test_a.py": "expected = 1\n", "scripts/helper.py": "private_context = 7\n"}.items():
            target = self.repo / path
            target.parent.mkdir(exist_ok=True)
            target.write_bytes(data.encode())
        self.plan = dict(edits=[dict(path="scripts/a.py", goal="return two", context=["scripts/helper.py"]),
                                dict(path="tests/test_a.py", goal="expect two")])
        (self.repo / "plan.json").write_text(json.dumps(self.plan))
        for cmd in (["init", "-qb", "main"], ["add", "."], ["commit", "-qm", "baseline"]):
            subprocess.check_call(["git", "-c", "core.hooksPath=NUL", "-c", "core.autocrlf=false",
                                   "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                                   "-c", "commit.gpgsign=false", *cmd], cwd=self.repo,
                                  env={k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")})

    def preview(self, roles=None, allowed=PAIR):
        return dev.preview(self.repo, "plan.json", allowed, roles=roles)

    @staticmethod
    def send(worker, job, stop):
        return '{"edits":[{"old":"1","new":"2"}]}'

    def test_smart_plan_freezes_preferences_and_fails_before_sending(self):
        key = "kimi:" + mc.MODELS["kimi"]
        base = mc.profile_catalog(mc.legacy(mc.MODELS))[key]["defaults"]
        def plan(**prefs):
            return dev.preview(self.repo, "plan.json", PAIR, profiles={key: dict(base, **prefs)}, kind="fix")
        p = plan(avoid=["impl"], strengths=["test"])
        self.assertEqual([d["worker"] for d in p["recommendations"]], ["gemini", "kimi"])
        self.assertEqual(p["jobs"][0]["workers"], ["gemini"])
        send = Mock(side_effect=self.send)
        with self.assertRaisesRegex(ValueError, "preview changed"):
            dev.run(self.repo, plan(avoid=["impl"]), p["sha256"], send, {})
        with self.assertRaisesRegex(ValueError, "未发出任务"):
            dev.run(self.repo, p, p["sha256"], send, {"gemini": 0})
        send.assert_not_called()
        r = dev.run(self.repo, p, p["sha256"], send, {"kimi": 0})
        self.assertEqual([d["worker"] for d in r["decisions"]], ["gemini", "gemini"])
        with self.assertRaisesRegex(ValueError, "assigned role"):
            dev.run(self.repo, p, p["sha256"], send, {}, retry="a.impl", to="kimi")

    def test_split_overrides_tiny_task_and_retry_cannot_escape(self):
        self.assertEqual(self.preview(), self.preview(mc.ROLES))
        self.assertEqual(self.preview()["strategy"], "single")
        p = self.preview(SPLIT)
        self.assertEqual(p["strategy"], "parallel")
        self.assertEqual([j["workers"] for j in p["jobs"]], [["kimi"], ["gemini"]])
        self.assertNotEqual(p["sha256"], self.preview(DEEP)["sha256"])
        first = dev.run(self.repo, p, p["sha256"], self.send, {"gemini": 0})
        self.assertEqual(first["status"], "incomplete")
        self.assertEqual(set(first["tasks"]), {"a.impl"})
        with self.assertRaisesRegex(ValueError, "assigned role"):
            dev.retry_request(p, first["tasks"], "a.impl", "gemini", "change")
        with self.assertRaisesRegex(ValueError, "assigned role"):
            dev.run(self.repo, p, p["sha256"], self.fail, {}, retry="a.impl", to="gemini")
        done = dev.run(self.repo, p, p["sha256"], self.send, {})
        self.assertEqual(done["tasks"]["test_a.test"]["worker"], "gemini")
        self.assertEqual(done["tasks"]["a.impl"]["attempt"], 1)

    def test_missing_authorization_and_reversed_assignment(self):
        with self.assertRaisesRegex(ValueError, "--allow gemini"):
            self.preview(SPLIT, {"kimi"})
        p = self.preview(DEEP)
        r = dev.run(self.repo, p, p["sha256"], self.send, {})
        self.assertEqual(r["tasks"]["a.impl"]["worker"], "gemini")
        self.assertEqual(r["tasks"]["test_a.test"]["worker"], "kimi")
        dev.verify(self.repo, p, r["bundle"], lambda _: True)
        with patch("scripts.review.run_review") as api, patch("scripts.report.summarize", return_value="ok"):
            with self.assertRaisesRegex(ValueError, "host-gemini"):
                dev.review_candidate(self.repo, p, r["bundle"], True)
            api.assert_not_called()
            dev.review_candidate(self.repo, p, r["bundle"], False)
            self.assertEqual(api.call_args.args[1:], ("deep", "mock-trio"))
            dev.review_candidate(self.repo, p, r["bundle"], True, True)
            self.assertEqual(api.call_args.args[1:], ("deep", "trio"))

    def test_advice_uses_only_goals_and_does_not_authorize_followup(self):
        roles = dict(mc.ROLES, architect="gemini")
        with self.assertRaisesRegex(ValueError, "architect"):
            self.preview(roles, {"kimi"})
        p = self.preview(roles)
        self.assertIn("return two", p["design"]["prompt"])
        self.assertNotIn("private_context", p["design"]["prompt"])
        self.assertNotIn("number = 1", p["design"]["prompt"])
        with patch.object(dev, "live_client", return_value="review the boundary") as send, \
                patch.object(dev, "live_capacity", return_value={"gemini": None}):
            for fingerprint, enabled in [("other", True), (p["sha256"], False)]:
                with self.assertRaises(ValueError):
                    dev.consult(self.repo, p, fingerprint, enabled)
            send.assert_not_called()
            answer = dev.consult(self.repo, p, p["sha256"], True)
            self.assertEqual(answer["worker"], "gemini")
            self.assertNotIn(answer["advice"], str(p))
            self.assertEqual(dev.inspect(self.repo, p)["tasks"], {})

    def test_addition_plan_and_single_worker(self):
        payload = dict(jobs=dev.split({"features": [dict(name="demo", contract="Create demo")]}, PAIR))
        dev.assign_roles(payload, {}, mc.BUILTINS["Kimi 单席"], PAIR)
        self.assertEqual(payload["strategy"], "single")
        used = Mock(return_value={"kimi": 80})
        p = self.preview(mc.BUILTINS["Kimi 单席"])
        r = dev.run(self.repo, p, p["sha256"], self.send, used)
        used.assert_called_once_with({"kimi"})
        self.assertEqual(r["dispatch"]["peak"], 1)
