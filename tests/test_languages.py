import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import check_candidate, develop as dev, edits, languages, language_tools as tools
from scripts import model_choices as mc, routing, typescript_tools as ts


class LanguageTests(unittest.TestCase):
    def test_client_prompts_preserve_language_and_no_tools(self):
        from scripts import agy, pilot
        for prompt in (agy.DEVELOPMENT_PROFILE, pilot.kimi_argv()[-1]):
            self.assertIn("requested language", prompt)
            self.assertNotIn("Python", prompt)
            self.assertIn("No tools", prompt)

    def test_paths_and_task_ids(self):
        for name in ["src/UI/MainForm.Export.cs", "tests/ModelTests.cs", "src/Contest.cs",
                     "packages/ui/src/fn.ts", "tests/check.mts", "api/src/a.test.cts",
                     "dashboard/profiles.js", "src/__tests__/helper.mjs", "lib/data.cjs"]:
            languages.language(name)
        for name in ["src/../a.cs", "src/node_modules/a.ts", "src/Secrets.cs", "src/@a.js",
                     "src/types.d.ts", "src/x.csproj", "src/bin/post.js", ".local/unsafe.ts", "src/app.tsx",
                     "src/CON.cs", "scripts/build.ps1", "tests/x.py", "scripts/entry.py.exe"]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                languages.language(name)
        self.assertEqual(languages.role("src/Contest.cs"), "impl")
        self.assertEqual(languages.role("src/x.spec.ts"), "test")
        self.assertEqual(languages.role("src/UI/ExportTests.cs"), "test")
        self.assertNotEqual(languages.task_id("src/a/value.ts", "impl"),
                            languages.task_id("src/b/value.ts", "impl"))

    def test_preserve_bom_reject_unsafe_text(self):
        job = dict(path="src/A.cs", before="\ufeffclass A {}\n")
        saved, after = edits.rebuild(job, [dict(old="A", new="B")])
        self.assertTrue(after.startswith("\ufeff"))
        for change in [dict(old="\ufeffclass", new="struct"), dict(old="A", new="A\u2028"),
                       dict(old="A", new='A\n#line 10 "other"')]:
            with self.assertRaises(ValueError):
                edits.rebuild(job, [change])

    def test_routing_capabilities_and_history_separate_languages(self):
        seats = routing.active({}, mc.MODELS, {})
        seats["gemini"].update(strengths=["typescript"], avoid=["csharp"])
        def suggest(lang):
            return routing.recommend(mc.ROLES, seats, "fix", "normal", "build", {}, lang)
        self.assertEqual(suggest("typescript")["decisions"][0]["worker"], "gemini")
        self.assertEqual(suggest("csharp")["mode"], "single")
        with self.assertRaises(ValueError):
            suggest("custom")
        with tempfile.TemporaryDirectory() as folder:
            key = "b" * 64
            row = dict(worker="kimi", model=mc.MODELS["kimi"], attempt=1, id="v.impl", elapsed_ms=5, status="ok")
            dev.persist(Path(folder) / (key + ".json"), dict(version=2, plan=key, language="typescript", history=[row]))
            self.assertFalse(list(dev.recent_attempts(Path(folder))))
            self.assertEqual(list(dev.recent_attempts(Path(folder), language="typescript")), [row])

    def test_no_dynamic_commands_or_unpinned_archives(self):
        with self.assertRaises(ValueError):
            tools.image_id("image:latest")
        with tempfile.TemporaryDirectory() as folder, patch.object(ts, "CACHE", Path(folder)):
            (Path(folder) / "typescript-5.9.3.tgz").write_bytes(b"tampered")
            with self.assertRaisesRegex(ValueError, "integrity"):
                list(ts.archives())
        with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as call:
            self.assertTrue(tools.mono_tests("sha256:" + "a" * 64, b"data"))
            args = call.call_args.args[0]
            for flag in ("--pull=never", "--read-only", "--network=none", "--cap-drop=ALL"):
                self.assertIn(flag, args)
            self.assertEqual(call.call_args.kwargs["input"], b"data")
            self.assertNotIn("data", args)
            self.assertNotIn("--mount", args)


LIVE = os.environ.get("TEAM_REVIEW_TEST_LANGUAGES") == "1"


class ProjectTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.git("init", "-qb", "main")
        self.git("config", "core.autocrlf", "false")
        (self.root / ".gitignore").write_bytes(b".local/\n")
        (self.root / ".local").mkdir()
        self.git("add", ".")
        self.git("commit", "-qm", "base")

    def git(self, *args):
        return subprocess.check_output(["git", "-c", "core.autocrlf=false", "-c", "core.hooksPath=NUL",
                                        "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                                        "-c", "commit.gpgsign=false", *args], cwd=self.root,
                                       env={k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")})

    def plan(self, entries, **fields):
        (self.root / dev.REQUEST).write_text(json.dumps(dict(edits=entries, **fields)), encoding="utf8")
        return dev.preview(self.root, dev.REQUEST, {"kimi", "gemini"}, roles=mc.ROLES, smart=True)

    def test_disallow_mixed_stack_implicit_additions_and_command_fields(self):
        item = dict(path="tests/A.ts", create=True, goal="test")
        for entries in [[dict(item, create=False)], [item, dict(item, path="src/B.js")],
                        [dict(item, command="node")], [dict(item, create=1)],
                        [item, dict(item, path="tests/a.ts")], [dict(item, path="src/B.ts")]]:
            with self.assertRaises(ValueError):
                self.plan(entries)
        with self.assertRaises(ValueError):
            self.plan([item], scripts=["npm", "test"])

    def exercise(self, src, test, code, suite):
        (self.root / src).parent.mkdir(parents=True)
        (self.root / src).write_bytes(code.encode())
        self.git("add", ".")
        self.git("commit", "-qm", "source")
        p = self.plan([dict(path=src, goal="return 2"), dict(path=test, goal="expect 2", create=True)])
        self.assertEqual(p["language"], languages.language(src))
        self.assertNotIn("Python 3.13", str(p))
        self.assertEqual([j["id"].split(".")[-1] for j in p["jobs"]], ["impl", "test"])
        def send(w, j, stop):
            if j["path"] == src:
                return '{"edits":[{"old":"1","new":"2"}]}'
            return f"diff --git a/{test} b/{test}\n--- /dev/null\n+++ b/{test}\n@@ -0,0 +1,1 @@\n+{suite}\n"
        r = dev.run(self.root, p, p["sha256"], send, {})
        self.assertEqual(r["status"], "complete")
        self.assertEqual(dev.inspect(self.root, p)["bundle"], r["bundle"])
        with self.assertRaises(ValueError):
            dev.apply(self.root, p, r["bundle"])
        r = dev.run(self.root, p, p["sha256"], send, {}, retry=p["jobs"][1]["id"], to="gemini")
        result = dev.verify(self.root, p, r["bundle"], check_candidate.isolated)
        self.assertEqual(result["language"], p["language"])
        self.assertEqual(self.git("status", "--porcelain"), b"")
        dev.apply(self.root, p, r["bundle"])
        self.assertEqual((self.root / src).read_bytes(), code.replace("1", "2").encode())
        self.assertEqual((self.root / test).read_bytes(), (suite + "\n").encode())

    @unittest.skipUnless(LIVE, "requires isolated Node")
    def test_js_end_to_end(self):
        self.exercise("src/nested/demo.mjs", "tests/test.mjs", "export const n = 1;\n",
                      "import {test} from 'node:test';import {equal} from 'node:assert/strict';"
                      "import {n} from '../src/nested/demo.mjs';test('value',()=>equal(n,2));")

    @unittest.skipUnless(LIVE, "requires isolated TypeScript")
    def test_ts_end_to_end(self):
        self.exercise("src/nested/demo.ts", "src/nested/demo.spec.ts", "export const n: number = 1;\n",
                      "import {test} from 'node:test';import {equal} from 'node:assert/strict';"
                      "import {n} from './demo';test('value',()=>equal(n,2));")

    @unittest.skipUnless(LIVE, "requires isolated C#")
    def test_csharp_end_to_end(self):
        self.exercise("src/UI/Value.Part.cs", "tests/ValueTests.cs",
                      "using System.Windows.Forms; partial class Value { public const int N = 1; }\n",
                      "class ValueTests { static int Main() { return Value.N == 2 ? 0 : 1; } }")

    @unittest.skipUnless(LIVE, "requires all isolated tools")
    def test_reject_bad_syntax_types_empty_skipped_and_failing_tests(self):
        for name, source in [("A.js", "const x = ;"), ("empty.cjs", "const x = 1;"),
                             ("skip.js", "require('node:test').skip('skip',()=>{});"),
                             ("fail.js", "require('node:test')('fail',()=>{throw Error('private')});"),
                             ("Bad.ts", "const x: number = 'bad';"),
                             ("Bad.cs", "class Test { static int Main(){ return missing; } }"),
                             ("Fail.cs", "class Test { static int Main(){return 1;} }")]:
            with self.subTest(name=name), self.assertRaises(ValueError) as failure:
                if not check_candidate.isolated({"tests/" + name: source}):
                    raise ValueError("failed")
            self.assertNotIn("private", str(failure.exception))
