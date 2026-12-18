import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import develop as dev, edits

BOTH = {"kimi", "gemini"}
IMPL = "scripts/demo.py"
TEST = "tests/test_demo.py"


def reply(old, new):
    return json.dumps({"edits": [{"old": old, "new": new}]})


class BandSkillTests(unittest.TestCase):
    def test_skill_is_discoverable_and_bound_to_trusted_tools(self):
        folder = Path(__file__).resolve().parents[1] / "skills/agent-band"
        guide = (folder / "SKILL.md").read_text("utf8")
        for term in ("<AGENT_BAND_HOME>", "develop.py", "--host-gemini", "review --live",
                     "verify --bundle", "apply --approve", ".local/band-request.json"):
            self.assertIn(term, guide)
        policy = (folder / "agents/openai.yaml").read_text("utf8")
        self.assertIn("allow_implicit_invocation: true", policy)
        self.assertIn("Watch-Agent-Band.cmd", guide)
        self.assertIn("不得递归", guide)
        self.assertIn("$agent-band", policy)


class EditTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.git("init", "-q", "-b", "main")
        self.git("config", "core.autocrlf", "false")
        for path, text in {IMPL: "def f(): return 1\n", TEST: "import unittest\n# expected 1\n",
                           "scripts/ref.py": "reference_only = 3\n",
                           "scripts/helper.py": "local_only = 4\n", ".gitignore": ".local/\n"}.items():
            dest = self.repo / path
            dest.parent.mkdir(exist_ok=True)
            dest.write_bytes(text.encode())
        self.git("add", ".")
        self.git("commit", "-qm", "baseline")
        self.request = self.repo / dev.REQUEST
        self.request.parent.mkdir()
        self.spec = dict(edits=[dict(path=IMPL, goal="return 2", context=["scripts/ref.py"]),
                                dict(path=TEST, goal="expect 2")], support=["scripts/helper.py"])

    def git(self, *args):
        return subprocess.check_output(["git", "-c", "core.hooksPath=NUL", "-c", "user.name=Test",
                                        "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false",
                                        *args], cwd=self.repo,
                                       env={k: v for k, v in os.environ.items()
                                            if not k.upper().startswith("GIT_")})

    def preview(self, allowed=BOTH):
        self.request.write_bytes(json.dumps(self.spec).encode())
        return dev.preview(self.repo, dev.REQUEST, allowed)

    def test_reject_invalid_scope_before_calls(self):
        for item in [dict(path="../demo.py"), dict(path="scripts/secret.py"), dict(path=TEST),
                     dict(context=[IMPL]), dict(context=["scripts/missing.py"]),
                     dict(goal="password='canary-value'"), dict(worker="other")]:
            with self.subTest(item=item), self.assertRaises(ValueError):
                self.spec["edits"][0] = dict(path=IMPL, goal="something") | item
                self.preview()
        self.spec = dict(edits=[dict(path=IMPL, goal="target")])
        with self.assertRaisesRegex(ValueError, "include a test"):
            self.preview()

    def test_scoped_context_and_stale_plan(self):
        p = self.preview()
        self.assertEqual(p["strategy"], "single")
        self.assertIn("reference_only", p["jobs"][0]["prompt"])
        self.assertNotIn("reference_only", p["jobs"][1]["prompt"])
        self.assertNotIn("local_only", json.dumps(p))
        self.assertNotEqual(self.preview({"kimi"})["sha256"], p["sha256"])
        self.request.write_text("{}")
        with self.assertRaisesRegex(ValueError, "request changed"):
            dev.run(self.repo, p, p["sha256"], self.fail, {})

    def test_reject_untrusted_edits(self):
        job = dict(path=IMPL, before="x = 111\ny = 2\n")
        for value in [reply("11", "3"), reply("x", "!"), reply("2", "2"), reply("missing", "3"),
                      reply("111", "1\npassword='test-secret'"), reply("111", "3\r"),
                      reply("111", "3 #\u2028"), reply("x", "# coding: latin-1\nx"),
                      '{"edits":[],"edits":[]}', '{"edits":[],"path":"unplanned"}',
                      '{"edits":[{"old":"x = 111","new":"x = 3"},{"old":"111","new":"4"}]}']:
            with self.subTest(value=value), self.assertRaises(ValueError):
                edits.parse(value, job)
        patch_data = edits.parse('{"edits":[{"old":"2","new":"4"},{"old":"111","new":"2"}]}', job)
        self.assertEqual(edits.rebuild(job, patch_data["edits"])[1], "x = 2\ny = 4\n")

    def test_controlled_review_retry_and_apply(self):
        p = self.preview()
        sent = []

        def client(worker, job, stop):
            sent.append(worker)
            return reply("1", "2")

        r = dev.run(self.repo, p, p["sha256"], client, {})
        self.assertEqual(sent, ["kimi", "kimi"])
        self.assertNotIn("edits", str(r["history"]))
        self.assertEqual(dev.run(self.repo, p, p["sha256"], self.fail, {})["bundle"], r["bundle"])
        with self.assertRaisesRegex(ValueError, "not verified"):
            dev.review_candidate(self.repo, p, r["bundle"], False)
        with self.assertRaisesRegex(ValueError, "tests failed"):
            dev.verify(self.repo, p, r["bundle"], lambda files: False)
        checked = {}
        dev.verify(self.repo, p, r["bundle"], lambda files: checked.update(files) is None)
        self.assertEqual(set(checked), {IMPL, TEST, "scripts/helper.py"})
        self.assertEqual(checked[IMPL], "def f(): return 2\n")
        with patch("scripts.review.run_review") as review, patch("scripts.report.summarize", return_value="ok"):
            result = dev.review_candidate(self.repo, p, r["bundle"], True)
            snap, mode, panel = review.call_args.args
            self.assertEqual((mode, panel, snap.diff), ("normal", "dual", r["patch"].encode()))
            self.assertEqual(result["authors"]["demo.impl"], "kimi")
        self.assertFalse(self.git("status", "--porcelain"))
        changed = dev.run(self.repo, p, p["sha256"], client, {}, "demo.impl", "gemini")
        self.assertEqual(sent[-1], "gemini")
        for bundle in [r["bundle"], changed["bundle"]]:
            with self.assertRaises(ValueError):
                dev.apply(self.repo, p, bundle)
        dev.verify(self.repo, p, changed["bundle"], lambda _: True)
        dev.apply(self.repo, p, changed["bundle"])
        self.assertEqual((self.repo / IMPL).read_bytes(), checked[IMPL].encode())
        self.assertEqual(set(self.git("diff", "--name-only").decode().splitlines()), {IMPL, TEST})

    def test_windows_checkout_uses_git_line_endings(self):
        self.git("config", "core.autocrlf", "true")
        dest = self.repo / IMPL
        dest.write_bytes(b"def f(): return 1\r\n")
        self.git("add", "--", IMPL)  # Refresh index stat data after changing checkout policy.
        self.assertEqual(dest.read_bytes(), b"def f(): return 1\r\n")
        self.assertEqual(self.git("status", "--porcelain"), b"")
        p = self.preview({"kimi"})
        r = dev.run(self.repo, p, p["sha256"], lambda *args: reply("1", "2"), {})
        dev.verify(self.repo, p, r["bundle"], lambda _: True)
        dev.apply(self.repo, p, r["bundle"])
        self.assertEqual(dest.read_bytes(), b"def f(): return 2\r\n")

    def test_balanced_history_and_quota(self):
        self.spec["edits"][0]["goal"] = "a" * 3500
        p = self.preview()
        self.assertEqual(p["strategy"], "parallel")
        rows = [dict(worker=w, id="a.impl", status=s, elapsed_ms=ms, attempt=1, model=dev.MODELS[w])
                for w, s, ms in [("kimi", "timeout", 1), ("gemini", "ok", 50)] for _ in range(3)]
        def assigned(history, quota=None):
            return [j["worker"] for j in edits.assign(p["jobs"], p["strategy"], quota or {}, history)]
        self.assertEqual(assigned(rows[:-1]), ["kimi", "gemini"])
        self.assertEqual(assigned(rows), ["gemini", "kimi"])
        self.assertEqual(assigned(rows, {"gemini": 0}), ["kimi", "kimi"])
        folder = self.request.parent
        key = "a" * 64
        dev.persist(folder / (key + ".json"), dict(version=2, plan=key, history=rows))
        self.assertEqual(list(dev.recent_attempts(folder)), rows)
        (folder / (key + ".json")).write_text("[]")
        self.assertFalse(list(dev.recent_attempts(folder)))
