import http.client
import io
import json
from pathlib import Path
import tempfile
from threading import Thread
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from scripts import agy, dashboard as gui, develop as dev, model_choices as mc, pilot, quota

ALT = "gemini-4-neon-medium"
SELECTION = {"kimi": mc.FAST, "gemini": ALT}


class DashboardTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.prefs = Path(tmp.name) / "prefs.json"
        self.app = gui.Dashboard(self.prefs)
        self.addCleanup(self.app.server_close)
        self.app.catalogs.read = Mock(return_value=dict(codex=["demo"], kimi=[mc.FAST, "legacy"],
                                                       gemini=[ALT, "gemini-pro-orchestrator"]))
        self.app.quota.read = Mock(return_value={"codex": {"status": "unknown"}})
        thread = Thread(target=self.app.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(self.app.shutdown)

    def request(self, path, data=None, method="POST", **headers):
        conn = http.client.HTTPConnection(*self.app.server_address, timeout=3)
        try:
            defaults = {"Origin": self.app.origin, "X-Band-Key": self.app.key, "Content-Type": "application/json"}
            body = None if method == "GET" else json.dumps({} if data is None else data)
            conn.request(method, path, body, defaults | headers)
            response = conn.getresponse()
            self.assertEqual(response.getheader("cache-control"), "no-store")
            self.assertIsNone(response.getheader("Access-Control-Allow-Origin"))
            return response.status, response.read()
        finally:
            conn.close()

    def test_loopback_origin_host_token_and_fixed_paths(self):
        self.assertEqual(self.app.server_address[0], "127.0.0.1")
        for invalid in [{"Origin": "null"}, {"Origin": "https://example.invalid"},
                        {"Host": "rebind.invalid"}, {"X-Band-Key": "bad"}]:
            self.assertEqual(self.request("/api/quota", **invalid)[0], 403)
        for target in ("/../scripts/dashboard.py", "/api/quota", "/.local/gui-models.json"):
            self.assertEqual(self.request(target, method="GET")[0], 404)
        self.assertEqual(self.request("/api/run")[0], 404)
        self.assertEqual(self.request("/api/quota", {"url": "other"})[0], 400)
        self.app.quota.read.assert_not_called()
        for target in ("/", "/app.js", "/style.css"):
            code, raw = self.request(target, method="GET")
            self.assertEqual(code, 200)
            self.assertNotIn(self.app.key.encode(), raw)

    def test_trial_is_explicit_fixed_and_serialized(self):
        req = dict(action="trial", seat="gemini", model=agy.MODEL, host_gemini=True, confirm=True)
        route = "/api/probe"
        self.app.discovery.read = Mock(return_value={})
        with patch.object(gui.trial, "execute", return_value={"code": "ok"}) as execute:
            self.assertIsNone(json.loads(self.request("/api/discover")[1])["trials"]["kimi"]["last"])
            self.assertEqual(self.request(route, req, **{"X-Band-Key": ""})[0], 403)
            for change in [dict(prompt="other"), dict(confirm=1), dict(host_gemini=False),
                           dict(model=ALT), dict(seat="external"), dict(host_gemini=1)]:
                self.assertEqual(self.request(route, req | change)[0], 400)
            with self.app.testing:
                self.assertEqual(self.request(route, req)[0], 409)
            execute.assert_not_called()
            self.assertEqual(self.request(route, req)[0], 200)
            execute.assert_called_once_with("gemini", self.prefs.parent, host_gemini=True)

    def test_research_preview_is_offline(self):
        route = "/api/research-preview"
        body = dict(research=dict(search=["kimi"], read=["gemini", "codex"]), pages=2)
        self.assertEqual(self.request(route, body, **{"X-Band-Key": ""})[0], 403)
        for bad in [dict(pages=True), dict(pages=-1), dict(pages=4), dict(url="https://example.org")]:
            self.assertEqual(self.request(route, body | bad)[0], 400)
        steps = json.loads(self.request(route, body)[1])["steps"]
        self.assertEqual([j["worker"] for j in steps], ["kimi", "gemini", "codex", "gemini", "codex"])
        self.assertFalse(self.prefs.exists())
        self.app.quota.read.assert_not_called()

    def test_research_settings_are_independent(self):
        route = "/api/research-settings"
        info = json.loads(self.request("/api/models")[1])
        self.assertEqual(info["research"], {"search": ["codex"], "read": ["codex"]})
        seats = dict(search=["gemini", "kimi"], read=["codex"])
        body = dict(research=seats, revision=info["revision"])
        self.assertEqual(self.request(route, body, **{"X-Band-Key": ""})[0], 403)
        self.assertEqual(self.request(route, dict(body, question="test"))[0], 400)
        for invalid in ([], ["other"], ["kimi", "kimi"]):
            self.assertEqual(self.request(route, dict(body, research=dict(seats, read=invalid)))[0], 400)
        self.assertEqual(self.request(route, body)[0], 200)
        self.assertEqual(self.request(route, body)[0], 409)
        saved = json.loads(self.request("/api/models")[1])
        self.assertEqual(saved["research"], seats)
        self.assertEqual(saved["saved"], info["saved"])
        self.assertEqual(self.request("/api/research")[0], 404)
        self.app.quota.read.assert_not_called()

    def test_profiles_and_offline_simulation(self):
        for route in ("/api/profile", "/api/recommend"):
            self.assertEqual(self.request(route, **{"X-Band-Key": ""})[0], 403)
        info = json.loads(self.request("/api/models")[1])
        key = "kimi:" + mc.MODELS["kimi"]
        profile = dict(info["profileCatalog"][key]["defaults"], avoid=["fix"])
        body = dict(key=key, profile=profile, revision=info["revision"])
        saved = json.loads(self.request("/api/profile", body)[1])
        self.assertEqual(saved["profiles"], {key: profile})
        self.assertEqual(self.request("/api/profile", body)[0], 409)
        sample = dict(kind="fix", size="normal", revision=saved["revision"],
                      capacity=dict(kimi=70, gemini=30), wizard=False)
        result = json.loads(self.request("/api/recommend", sample)[1])
        self.assertEqual([d["worker"] for d in result["decisions"]], ["gemini", "gemini"])
        self.assertEqual(self.request("/api/recommend", dict(sample, language="typescript"))[0], 200)
        for bad in [dict(language="shell"), dict(capacity={"kimi": True}), dict(capacity={"bad": 10}), dict(prompt="secret")]:
            self.assertEqual(self.request("/api/recommend", sample | bad)[0], 400)
        self.app.quota.read.assert_not_called()
        body.update(profile=None, revision=saved["revision"])
        self.assertEqual(json.loads(self.request("/api/profile", body)[1])["profiles"], {})

    def test_setup_routes_require_local_token_and_preserve_team(self):
        self.app.discovery.read = Mock(return_value={"git": True})
        for route in ["/api/discover", "/api/setup"]:
            self.assertEqual(self.request(route, **{"X-Band-Key": ""})[0], 403)
        self.assertEqual(self.request("/api/discover", {"run": "x"})[0], 400)
        self.assertEqual(self.request("/api/discover")[0], 200)
        self.assertEqual(self.request("/api/discover")[0], 200)
        self.app.discovery.read.assert_called_once()
        state = json.loads(self.request("/api/setup")[1])
        self.assertFalse(state["complete"])
        rev = state["revision"]
        for port in (True, 0, 65536, "7897", 8.0):
            self.assertEqual(self.request("/api/setup", dict(revision=rev, port=port))[0], 400)
        result = self.request("/api/setup", dict(revision=rev, port=8899))
        self.assertEqual(json.loads(result[1])["port"], 8899)
        self.assertEqual(self.request("/api/setup", dict(revision=rev, complete=True))[0], 409)
        self.assertEqual(self.request("/api/setup", dict(action="install_skills", path="bad"))[0], 400)
        self.assertFalse(self.prefs.exists())
        self.assertEqual(self.request("/api/discover")[0], 200)
        self.assertEqual(self.app.discovery.read.call_count, 2)
        self.assertEqual(self.request("/setup.js", method="GET")[0], 200)

    def test_shared_cache_failure_and_no_provider_diagnostics(self):
        for _ in range(2):
            self.assertEqual(self.request("/api/quota")[0], 200)
        self.app.quota.read.assert_called_once()
        self.app.quota.expires = 0
        self.app.quota.read.side_effect = RuntimeError("private body")
        code, raw = self.request("/api/quota")
        self.assertEqual(code, 503)
        self.assertNotIn(b"private", raw)

    def test_save_only_discovered_development_ids_never_execution_scope(self):
        info = json.loads(self.request("/api/models")[1])
        self.assertEqual(info["saved"], mc.MODELS)
        self.assertNotIn("codex", info["options"])
        self.assertNotIn("legacy", info["options"]["kimi"])
        for bad in [dict(SELECTION, codex="demo"), dict(SELECTION, gemini="gemini-pro-orchestrator"),
                    dict(SELECTION, gemini="gemini-4-carbon-high"), {"kimi": "--model"}, []]:
            self.assertEqual(self.request("/api/save", bad)[0], 400)
        self.assertFalse(self.prefs.exists())
        self.assertEqual(self.request("/api/save", SELECTION)[0], 200)
        self.assertEqual(mc.load(self.prefs), SELECTION)
        self.assertEqual(self.request("/api/save", mc.MODELS)[0], 200)
        self.assertEqual(mc.load(self.prefs), mc.MODELS)

    def test_bad_or_linked_preferences_never_applied(self):
        self.prefs.write_text('{"gemini":"--agent"}')
        with self.assertRaises(ValueError):
            mc.load(self.prefs)
        self.prefs.with_suffix(".link").hardlink_to(self.prefs)
        with self.assertRaises(ValueError):
            mc.save(mc.MODELS, {}, self.prefs)


class ModelsTests(unittest.TestCase):
    def test_gui_entry_and_development_are_separate(self):
        guide = (gui.ROOT / "skills/agent-band/SKILL.md").read_text("utf8")
        self.assertIn("$agent-band gui", guide)
        self.assertIn("Start-Agent-Band.cmd", guide)
        self.assertIn("--gui-models", guide)
        self.assertTrue((gui.ROOT / "Start-Agent-Band.cmd").is_file())

    def test_catalog_retains_only_visible_identifiers(self):
        rows = [{"id": "a"}, {"id": "b", "hidden": True}, {"model": "x", "id": "a"},
                {"id": "--flag"}, {"model": "any/path"}]
        with patch.object(quota, "read_codex", return_value={"data": rows}):
            self.assertEqual(mc.catalog("codex"), ["a", "x"])
        wire = io.StringIO()
        quota.rpc(['{"id":1}', '{"id":2,"result":{}}'], wire, models=True)
        self.assertEqual(json.loads(wire.getvalue().splitlines()[-1])["method"], "model/list")

    def test_only_development_can_use_alternate_gemini_with_exact_identity(self):
        events = [dict(event="init", init=dict(agent="team-review", permission_mode="request-review",
                                               tools=list(agy.HOST_TOOLS), model=ALT)),
                  dict(event="result", result=dict(status="SUCCESS", num_turns=1, response="ok"))]
        proc = SimpleNamespace(returncode=0, stderr="", stdout="\n".join(map(json.dumps, events)))
        self.assertEqual(agy.parse(proc, ALT, host=True, development=True), "ok")
        with self.assertRaises(agy.Blocked):
            agy.parse(proc, ALT, host=True)
        with self.assertRaises(agy.Blocked):
            agy.parse(proc, agy.MODEL, host=True, development=True)
        with self.assertRaises(ValueError):
            pilot.kimi_argv("--tools")
        cmd = pilot.kimi_argv(mc.FAST)
        self.assertEqual(cmd[cmd.index("--model")+1], mc.FAST)

    def test_choices_change_fingerprint_without_adding_a_seat(self):
        raw = b'{"features":[{"name":"x","contract":"test"}]}'
        with tempfile.TemporaryDirectory() as tmp, patch.object(dev, "clean_head", return_value="a"*40), \
                patch.object(dev, "tree_modes", return_value={}), patch.object(dev, "check_file"), \
                patch.object(dev, "_git", return_value=raw):
            args = (Path(tmp), "plan.json", {"kimi"})
            default = dev.preview(*args)
            alt = dev.preview(*args, SELECTION)
            self.assertNotEqual(default["sha256"], alt["sha256"])
            self.assertEqual(list(alt["clients"]), ["kimi"])
            self.assertEqual(alt["clients"]["kimi"][0], mc.FAST)
            self.assertEqual(dev.preview(*args, dict(mc.MODELS, gemini=ALT)), default)
            with self.assertRaisesRegex(ValueError, "preview changed"):
                dev.run(args[0], alt, default["sha256"], self.fail, {})
            with patch.object(pilot, "kimi_reply") as client:
                dev.live_client("kimi", dict(prompt="task", model=mc.FAST), None)
                client.assert_called_once_with("task", None, mc.FAST)
