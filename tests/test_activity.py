import http.client
import json
from pathlib import Path
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch

from scripts import activity, install_skills, monitor


class ActivityTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.folder = self.home / ".local/activity"

    def test_sanitized_parallel_updates_do_not_export_prompts_or_paths(self):
        stage = activity.Stage("run", self.home / "private-source", folder=self.folder)
        self.addCleanup(stage.finish, 0)
        stage.bind({"sha256": "1" * 64, "jobs": [{"id": "private.impl", "prompt": "private"},
                                                {"id": "private.test", "before": "private"}]})
        threads = [Thread(target=stage.update, args=({tid: row},)) for tid, row in [
            ("private.impl", dict(worker="kimi", status="ok", diff="private")),
            ("private.test", dict(worker="ext-1234567890abcdef", status="private failure"))]]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        stage.finish(3)
        rows = activity.recent(self.folder)
        self.assertEqual(rows[0]["state"], "incomplete")
        self.assertEqual(rows[0]["jobs"], [["impl", "kimi", "ok"], ["test", "ext-123456", "failed"]])
        self.assertNotIn("private", stage.path.read_text("utf8"))
        self.assertNotIn("7890abcdef", json.dumps(rows))

    def test_stale_heartbeat_retention_and_bad_files(self):
        stage = activity.Stage("verify", self.home, folder=self.folder)
        self.addCleanup(stage.finish, 0)
        stage.stop.set()
        with patch.object(activity, "time", return_value=stage.row["updated"] + 48):
            self.assertEqual(activity.recent(self.folder)[0]["state"], "stale")
        unrelated = self.folder / "mine.json"
        unrelated.write_text("mine")
        extra = self.folder / ("stage-" + "d"*24 + ".json")
        extra.write_text(json.dumps(dict(stage.row, note="never export")))
        self.assertEqual(len(activity.recent(self.folder)), 1)
        with patch.object(activity, "time", return_value=stage.row["updated"] + 8 * 86400):
            self.assertEqual(activity.recent(self.folder, prune=True), [])
        self.assertFalse(stage.path.exists())
        self.assertTrue(extra.exists())
        self.assertTrue(unrelated.exists())

    def test_missing_or_unsafe_store_never_prevents_operation(self):
        self.folder.parent.write_text("not a directory")
        stage = activity.Stage("run", self.home, folder=self.folder)
        stage.finish(0)
        self.assertFalse(stage.enabled)
        self.assertEqual(activity.recent(self.folder), [])
        self.assertFalse(activity.Stage("status", self.home, folder=self.folder).enabled)

    def test_alerts_ignore_backlog_mock_and_duplicate_polls(self):
        row = dict(id="abc", stage="review", state="done", mock=False)
        alerts = monitor.Alerts([row])
        self.assertIsNone(alerts.next([row]))
        self.assertIsNone(alerts.next([dict(row, id="mock", mock=True), row]))
        self.assertIsNone(alerts.next([dict(row, id="next", state="busy")]))
        live = dict(row, id="next")
        self.assertIn("原 Agent", alerts.next([live]))
        self.assertIsNone(alerts.next([live]))
        self.assertIn("关注", alerts.next([dict(row, id="other", state="blocked")]))

    def test_read_only_server_has_no_control_or_config_surface(self):
        app = monitor.Viewer(self.folder)
        self.addCleanup(app.server_close)
        th = Thread(target=app.serve_forever, args=(0.02,), daemon=True)
        th.start()
        self.addCleanup(app.shutdown)
        def send(method, path, **headers):
            conn = http.client.HTTPConnection(*app.server_address, timeout=3)
            try:
                conn.request(method, path, headers=headers)
                r = conn.getresponse()
                self.assertIsNone(r.getheader("Access-Control-Allow-Origin"))
                return r.status, r.read()
            finally:
                conn.close()
        self.assertEqual(app.server_address[0], "127.0.0.1")
        token = {"X-Band-Key": app.key}
        self.assertEqual(send("GET", "/api/activity")[0], 403)
        self.assertEqual(send("GET", "/api/activity", **token, Origin="null")[0], 403)
        self.assertEqual(send("GET", "/api/activity", **token, Host="evil.test")[0], 403)
        self.assertEqual(send("GET", "/api/activity", **token), (200, b"[]"))
        for name in ("stop", "setup", "team", "apply", "run", "provider", "quota"):
            self.assertEqual(send("POST", "/api/"+name, **token)[0], 405)
            self.assertEqual(send("GET", "/api/"+name, **token)[0], 404)
        code, page = send("GET", "/")
        self.assertEqual(code, 200)
        for marker in (app.key.encode(), b"<button", b"<input", b"<form", b"<a "):
            self.assertNotIn(marker, page)

    def test_hosts_install_idempotently_and_preserve_customizations(self):
        for host, path in install_skills.HOSTS.items():
            def install():
                return install_skills.skills(True, home=self.home, host=host, update=True)
            self.assertEqual(install()["agent-band"], "installed")
            self.assertEqual(install()["agent-band"], "current")
            guide = self.home / path / "agent-band/SKILL.md"
            self.assertNotIn("<AGENT_BAND_HOME>", guide.read_text("utf8"))
            guide.write_text("mine")
            self.assertEqual(install()["agent-band"], "preserved")
            self.assertEqual(guide.read_text(), "mine")
            if host != "codex":
                self.assertFalse((guide.parent.parent / "team-review").exists())
