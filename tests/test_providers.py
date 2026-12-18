import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import secrets
import subprocess
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch

from scripts import develop as dev, model_choices as mc, providers as api
from scripts.dashboard import Dashboard


def spec(kind="openai", **changes):
    return dict(dict(name="Test", kind=kind, base=api.DEFAULTS[kind], model="local/demo:1",
                     auth="none" if kind == "ollama" else "env", response=""), **changes)


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, data, code=200):
        b = json.dumps(data).encode()
        self.send_response(code)
        if code == 302:
            self.send_header("Location", "/wrong")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        self.server.calls.append((self.path, self.headers.get("Authorization"), None))
        if self.path == "/api/tags":
            self.reply({"models": [{"name": "local/demo:1"}]})
        elif self.path == "/v1/models":
            self.reply({"data": [{"id": "code"}, {"id": "--flag"}, {"id": "<html>"}]})
        else:
            self.reply({"error": "private details"}, 302)

    def do_POST(self):
        doc = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append((self.path, self.headers.get("Authorization"), doc))
        prompt = doc["messages"][0]["content"]
        if "Original scripts/" in prompt or "Original tests/" in prompt:
            content = '{"edits":[{"old":"1","new":"2"}]}'
        elif "new file mode 100644" in prompt:
            path = "tests/test_new.py" if "tests/test_new.py" in prompt else "scripts/new.py"
            content = (f"diff --git a/{path} b/{path}\nnew file mode 100644\n"
                       f"--- /dev/null\n+++ b/{path}\n@@ -0,0 +1,1 @@\n+value = 2\n")
        else:
            content = "BAND_OK"
        msg = dict(role="assistant", content=content)
        if self.path == "/api/chat":
            self.reply(dict(model=doc["model"], message=msg, done=True, done_reason="stop"))
        elif self.path == "/v1/chat/completions":
            self.reply(dict(model=doc["model"], choices=[dict(message=msg, finish_reason="stop")]))
        else:
            self.reply({}, 404)


class ProviderTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.path = self.repo / ".local" / "gui-band.json"
        srv = ThreadingHTTPServer(("127.0.0.1", 0), Fixture)
        self.addCleanup(srv.server_close)
        srv.calls = self.calls = []
        Thread(target=srv.serve_forever, args=(.02,), daemon=True).start()
        self.addCleanup(srv.shutdown)
        self.base = "http://127.0.0.1:" + str(srv.server_port)
        self.oa = spec(auth="none", base=self.base+"/v1", model="code")
        self.ol = spec("ollama", base=self.base, name="Local")

    def test_endpoints_no_plaintext_remote_or_arbitrary_environment(self):
        for kind, base in api.DEFAULTS.items():
            self.assertEqual(api.validate(spec(kind))["base"], base)
        self.assertTrue(api.validate(spec("qwen", base="https://ws-abc.cn-beijing.maas.aliyuncs.com/compatible-mode/v1")))
        for item in (spec(base="https://example.org/v1"), spec("deepseek", base="https://example.org"),
                     spec("qwen", base="https://dashscope.aliyuncs.com.example.org/compatible-mode/v1"),
                     spec("ollama", base="https://another.example"), spec("ollama", auth="env"),
                     spec(model="bad\nname"), spec(response="--model"), spec(name="sk-not-a-label")):
            with self.assertRaises(api.Failure):
                api.validate(item)
        for url in ("http://example.org/v1", "https://127.0.0.1:99999", "https://user:key@example.org",
                    "https://example.org/v1?key=x", "https://example.org/../admin", "https://10.0.0.1",
                    "https://example.org#test", "https://example.org/\n", "file:///tmp"):
            with self.subTest(url=url), self.assertRaises(api.Failure):
                api.endpoint("openai", url)

    def test_metadata_ping_redirect_and_no_secret_echo(self):
        for spec_data in (self.oa, self.ol):
            _, record = api.create(spec_data, "")
            self.assertEqual(api.catalog(record), [record["model"]])
            self.assertEqual(api.chat(record, "ping"), "BAND_OK")
        self.assertEqual([r[0] for r in self.calls],
                         ["/v1/models", "/v1/chat/completions", "/api/tags", "/api/chat"])
        for _, key, payload in self.calls:
            self.assertIsNone(key)
            if payload:
                self.assertEqual(set(payload), {"model", "messages", "stream"})
                self.assertFalse(payload["stream"])
        _, bad = api.create(dict(self.oa, base=self.base+"/unknown"), "")
        with self.assertRaisesRegex(api.Failure, "^http_302$"):
            api.catalog(bad)
        self.assertEqual(len(self.calls), 5)

    def test_cloud_protocol_and_strict_identity(self):
        msg = dict(role="assistant", content="result")
        for kind in ("deepseek", "qwen"):
            _, rec = api.create(spec(kind, response="fixed"), "")
            with patch.object(api, "call") as call:
                call.return_value = dict(model="fixed", choices=[dict(message=msg, finish_reason="stop")])
                self.assertEqual(api.chat(rec, "task"), "result")
                self.assertEqual(call.call_args.args[1], "/chat/completions")
                for model, finish, message in (("fallback", "stop", msg), ("fixed", "length", msg),
                                               ("fixed", "stop", dict(msg, tool_calls=[{}]))):
                    call.return_value = dict(model=model, choices=[dict(message=message, finish_reason=finish)])
                    with self.assertRaises(api.Failure):
                        api.chat(rec, "task")
        with patch.dict(os.environ, {"DASHSCOPE_API_KEY": "demo-token"}):
            self.assertEqual(api.credential(rec), "demo-token")

    def test_dpapi_credential_is_scoped_and_cannot_appear_in_public_state(self):
        marker = secrets.token_hex(24)
        app = Dashboard(self.path)
        self.addCleanup(app.server_close)
        app.catalogs.read = lambda: {k: [v] for k, v in mc.MODELS.items()}
        body = dict(action="create", revision=app.model_info()["revision"], spec=dict(self.oa, auth="saved"), key=marker)
        info = app.model_info(body, provider=True)
        self.assertNotIn(marker, self.path.read_text("utf8"))
        self.assertNotIn(marker, str(info))
        self.assertNotIn("sealed", str(info))
        worker, rec = next(iter(mc.read_book(self.path)["providers"].items()))
        self.assertEqual(api.credential(rec), marker)
        with self.assertRaises(api.Failure):
            api.credential(dict(rec, base="https://other.example"))
        reply = app.probe(dict(action="ping", id=worker, revision=info["revision"]))
        self.assertTrue(reply["exact"])
        self.assertEqual(self.calls[-1][1], "Bearer "+marker)
        with self.assertRaises(FileExistsError):
            app.model_info(body, provider=True)
        with self.assertRaises(api.Failure):
            app.model_info(dict(body, id=worker, action="update", revision=info["revision"],
                                spec=dict(body["spec"], model="other")), provider=True)

    def test_connections_presets_and_delete_guard(self):
        book = mc.legacy(mc.MODELS)
        def mutate(book, action, **kwargs):
            return mc.change_provider(book, dict(action=action, revision=mc.revision(book), **kwargs), self.path)
        book = mutate(book, "create", spec=self.ol)
        worker = next(iter(book["providers"]))
        with self.assertRaises(api.Failure):
            mutate(book, "create", spec=self.ol)
        with self.assertRaises(ValueError):
            mc.check_roles(dict(mc.ROLES, panel=worker), book["providers"])
        team = dict(roles=dict(mc.ROLES, test=worker), models=mc.MODELS)
        book = mc.change(book, dict(action="create", name="dev", team=team, revision=mc.revision(book)), {}, self.path)
        with self.assertRaisesRegex(api.Failure, "in_use"):
            mutate(book, "delete", id=worker)
        book = mc.change(book, dict(action="delete", name="dev", revision=mc.revision(book)), {}, self.path)
        key = worker + ":" + book["providers"][worker]["model"]
        profile = dict(mc.profile_catalog(book)[key]["defaults"], auto=["impl"])
        book = mc.change_profile(book, dict(key=key, profile=profile, revision=mc.revision(book)), self.path)
        removed = mutate(book, "delete", id=worker)
        self.assertEqual(removed["providers"], {})
        self.assertNotIn("profiles", removed)

    def test_bound_roles_dispatch_resume_and_no_automatic_sharing(self):
        for file, text in ((".gitignore", ".local/"), ("scripts/a.py", "value = 1"),
                           ("tests/test_a.py", "expected = 1")):
            dest = self.repo / file
            dest.parent.mkdir(exist_ok=True)
            dest.write_bytes((text+"\n").encode())
        for cmd in (["init", "-qb", "main"], ["add", "."], ["commit", "-qm", "demo"]):
            subprocess.check_call(["git", "-c", "core.hooksPath=NUL", "-c", "core.autocrlf=false",
                                   "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                                   "-c", "commit.gpgsign=false", *cmd], cwd=self.repo,
                                  env={k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")})
        self.path.parent.mkdir()
        plan = self.repo / dev.REQUEST
        records = dict(api.create(s, "") for s in (self.oa, self.ol))
        impl, test = records
        roles = dict(mc.ROLES, architect=test, impl=impl, test=test)
        for spec_data in (dict(features=[dict(name="new", contract="new constant")]),
                          dict(edits=[dict(path=p, goal="use two") for p in ["scripts/a.py","tests/test_a.py"]])):
            plan.write_text(json.dumps(spec_data))
            with self.assertRaises(ValueError):
                dev.preview(self.repo, dev.REQUEST, set(records), roles=mc.ROLES, connections=records)
            with self.assertRaises(ValueError):
                dev.preview(self.repo, dev.REQUEST, {impl}, roles=roles, connections=records)
            catalog = mc.profile_catalog(dict(providers=records))
            profiles = {k: dict(v["defaults"], auto=["impl" if v["worker"] == impl else "test"])
                        for k, v in catalog.items() if v["worker"] in records}
            args = dict(roles=mc.ROLES, connections=records, smart=True)
            with self.assertRaises(ValueError):
                dev.preview(self.repo, dev.REQUEST, set(records), **args)
            auto = dev.preview(self.repo, dev.REQUEST, set(records), profiles=profiles, **args)
            self.assertEqual([j["workers"] for j in auto["jobs"]], [[impl], [test]])
            limited = dev.preview(self.repo, dev.REQUEST, {"kimi"}, profiles=profiles, **args)
            self.assertEqual([j["workers"] for j in limited["jobs"]], [["kimi"], ["kimi"]])
            p = dev.preview(self.repo, dev.REQUEST, set(records), roles=roles, connections=records)
            self.assertEqual([j["workers"] for j in p["jobs"]], [[impl], [test]])
            self.assertNotIn("sealed", str(p))
            with patch.object(mc, "read_book", return_value={"providers": records}):
                self.assertEqual(dev.consult(self.repo,p,p["sha256"],False)["advice"],"BAND_OK")
                result = dev.run(self.repo, p, p["sha256"], dev.live_client, dev.live_capacity)
                self.assertEqual(result["status"], "complete", result["history"])
                self.assertEqual(dev.inspect(self.repo, p)["bundle"], result["bundle"])
                self.assertEqual(result["quota"], {impl: None, test: None})
                self.assertEqual(dev.run(self.repo,p,p["sha256"],self.fail,{})["bundle"],result["bundle"])
            with patch.object(mc,"read_book",return_value={}):
                with self.assertRaisesRegex(ValueError,"connection changed"):
                    dev.live_client(impl, dict(model="code",prompt="not sent"),None)
        self.assertEqual(len(self.calls), 6)
