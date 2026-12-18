import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from scripts import activity, research as r, research_web as web
from scripts.snapshot import Blocked

URL = "https://www.python.org/downloads/"


class PublicReaderTests(unittest.TestCase):
    def test_public_url(self):
        self.assertEqual(web.public_url(URL), "www.python.org")
        for bad in ["http://example.org", "https://127.0.0.1", "https://[::1]", "https://a.local",
                    "https://usr@example.org", "https://example.org:443", URL+"?", URL+"#",
                    URL+"%0a", URL+"\\escape"]:
            with self.subTest(bad=bad), self.assertRaises(Blocked):
                web.public_url(bad)
        self.assertEqual(web.public_url(URL+"?lang=en", citation=True), "www.python.org")

    @patch.object(web.socket, "getaddrinfo")
    def test_reject_mixed_dns(self, resolve):
        for ip in ("127.0.0.1", "10.0.0.1", "169.254.169.254", "198.18.0.1", "224.0.0.1"):
            resolve.return_value = [(0, 0, 0, "", (x, 443)) for x in ("1.1.1.1", ip)]
            with self.assertRaises(Blocked):
                web.addresses("example.org")
        resolve.return_value = resolve.return_value[:1]
        self.assertEqual(web.addresses("example.org"), ["1.1.1.1"])

    def test_text_and_limits(self):
        parser = web.Text()
        parser.feed("<script>hidden</script><style>hidden</style><p>hello</p>123<wbr>456")
        parser.close()
        self.assertEqual(web.page("".join(parser.parts))["text"], "hello 123456")
        self.assertTrue(web.page("x"*(web.MAX_TEXT+1))["truncated"])
        with self.assertRaises(Blocked):
            web.read_limited(io.BytesIO(b"x"*(web.MAX_BYTES+1)))

    @patch.object(web, "build_opener")
    @patch.object(web.clients, "kimi_token", return_value="dummy")
    def test_kimi_fixed_endpoint(self, token, opener):
        response = opener.return_value.open.return_value.__enter__.return_value
        response.status = 200
        response.read1.side_effect = [b"page", b""]
        self.assertEqual(web.kimi_api("fetch", {"url": URL}), "page")
        opener.assert_called_once_with(web.quota.NoRedirect)
        req = opener.return_value.open.call_args.args[0]
        self.assertEqual(req.full_url, "https://api.kimi.com/coding/v1/fetch")
        self.assertNotIn("Authorization", req.headers)
        self.assertEqual(req.unredirected_hdrs["Authorization"], "Bearer dummy")
        with self.assertRaises(Blocked):
            web.kimi_api("../other", {})

    @patch.object(web, "kimi_api")
    def test_kimi_links(self, api):
        row = dict(title="Release", url=URL, snippet="Python release notes")
        api.return_value = json.dumps(dict(search_results=[row, row, dict(row, url="file:///a")]))
        self.assertEqual(web.kimi_search("Python"), [row])
        self.assertFalse(api.call_args.args[1]["enable_page_crawling"])
        api.return_value = '{"search_results":[]}'
        with self.assertRaises(Blocked):
            web.kimi_search("Python")


class ResearchTests(unittest.TestCase):
    def test_scope(self):
        for q in ("", "read C:\\data", "open ../files", "open "+URL):
            with self.assertRaises(Blocked):
                r.plan(q, ["codex"])
        for seats in ([], ["other"], ["kimi", "kimi"], ["codex", "kimi"]):
            with self.assertRaises(Blocked):
                r.plan("question", seats, URL, "kimi")
        self.assertNotEqual(r.plan("q", ["kimi"], URL)["sha256"],
                            r.plan("q", ["kimi"], URL, "kimi")["sha256"])

    @patch.object(web, "fetch")
    def test_no_fetch_without_matching_plan_and_permission(self, fetch):
        p = r.plan("query", ["gemini"], URL)
        with self.assertRaises(Blocked):
            r.execute(p, p["sha256"])
        with self.assertRaises(Blocked):
            r.execute(p, "wrong", True)
        with self.assertRaises(Blocked):
            r.execute(dict(p, question="other"), p["sha256"], True)
        fetch.assert_not_called()

    def test_codex_needs_real_event(self):
        def stream(*items):
            return "\n".join([json.dumps(dict(type="item.completed", item=i)) for i in items]
                             + ['{"type":"turn.completed"}'])
        msg = dict(type="agent_message", text=URL)
        search = dict(type="web_search", action=dict(type="search"))
        self.assertEqual(r.codex_events(stream(search, msg), True), (URL, 1))
        for items in [[msg], [search]*3, [dict(type="command_execution"), search],
                      [dict(type="web_search", action=dict(type="open_page"))]]:
            with self.assertRaises(Blocked):
                r.codex_events(stream(*items), True)
        with self.assertRaises(Blocked):
            r.codex_events(stream(search), False)

    def test_gemini_needs_finished_search(self):
        def proc(state="DONE", tool="search_web"):
            events = [dict(event="init", init=dict(agent="band-research", model=r.MODELS["gemini"],
                          permission_mode="request-review", tools=list(r.agy.HOST_TOOLS))),
                      dict(event="step_update", step_update=dict(state=state, step_index=0,
                           step_type="tool", tool_name=tool)),
                      dict(event="result", result=dict(response=URL, status="SUCCESS"))]
            return SimpleNamespace(returncode=0, stderr="", stdout="\n".join(map(json.dumps, events)))
        self.assertEqual(r.gemini_events(proc(), True), (URL, 1))
        for sample, search in [(proc("ACTIVE"), True), (proc(tool="view_file"), True), (proc(), False)]:
            with self.assertRaises(Blocked):
                r.gemini_events(sample, search)

    def test_evidence(self):
        page = web.page("release notes    dated 2026")
        self.assertEqual(r.sources(URL+" "+URL), [URL])
        with self.assertRaises(Blocked):
            r.sources("no citation")
        for quote in ("dated", "release notes dated 2024"):
            with self.assertRaises(Blocked):
                r.reading(json.dumps(dict(answer="2024", quote=quote)), page, URL)

    @patch.object(r, "analyze", return_value=('{"answer":"2026","quote":"notes dated 2026"}', 0))
    @patch.object(web, "fetch", return_value=web.page("release notes dated 2026"))
    def test_shared_page_and_private_monitor(self, fetch, analyze):
        p = r.plan("What year?", ["codex", "kimi"], URL)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)/".local"/"activity"
            stage = activity.Stage("research", "public-research", folder=folder)
            with patch.object(activity, "Stage", return_value=stage):
                report = r.execute(p, p["sha256"])
            row, = activity.recent(folder)
            self.assertEqual(row["jobs"], [["read", w, "ok"] for w in ("codex", "kimi")])
            for content in ("What year?", URL, "notes dated"):
                self.assertNotIn(content, stage.path.read_text())
        self.assertEqual(report["sources"], {URL: ["codex", "kimi"]})
        self.assertEqual(report["exit_code"], 0)
        fetch.assert_called_once_with(URL)
        self.assertTrue(all(not call.args[2] for call in analyze.call_args_list))

    @patch.object(activity, "Stage")
    def test_partial_failure(self, stage):
        p = r.plan("release", ["codex", "kimi", "gemini"])
        def ask(worker, *args):
            if worker == "kimi":
                raise RuntimeError("private detail")
            if worker == "gemini":
                raise TimeoutError
            return dict(sources=[URL])
        with patch.object(r, "ask", side_effect=ask):
            report = r.execute(p, p["sha256"], True)
        self.assertEqual(report["exit_code"], 3)
        self.assertEqual(report["sources"], {URL: ["codex"]})
        self.assertNotIn("private detail", json.dumps(report))
        stage.return_value.finish.assert_called_once_with(3)
