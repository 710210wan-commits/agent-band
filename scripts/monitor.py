"""Passive localhost viewer. Independent of the settings dashboard and all execution APIs."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import threading
from time import monotonic
import webbrowser

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from scripts import activity

FILES = {"/": ("monitor.html", "text/html"), "/monitor.js": ("monitor.js", "text/javascript"),
         "/monitor.css": ("monitor.css", "text/css")}
NOTIFY = """
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$n=New-Object System.Windows.Forms.NotifyIcon
try {
  $n.Icon=[System.Drawing.SystemIcons]::Information
  $n.Visible=$true
  $n.ShowBalloonTip(5000,'Agent Band',$env:BAND_NOTICE,[System.Windows.Forms.ToolTipIcon]::Info)
  Start-Sleep -Seconds 7
} finally { $n.Dispose() }
"""


def notice(row):
    if row["mock"]:
        return None
    state = row["state"]
    if state in ("blocked", "cancelled", "incomplete", "stale"):
        return "协作需要关注，请回原 Agent 查看详情。"
    if state == "done":
        return {"run": "候选补丁已生成，等待隔离验证。", "verify": "隔离验证通过，尚未审查。",
                "review": "审查已返回，请回原 Agent 查看结论。", "diff": "差异审查已返回，请回原 Agent 查看。",
                "research": "调研席已返回，请回原 Agent 核对来源。",
                "retry": "重派已返回，请回原 Agent 查看验证进度。",
                "apply": "已写回获准的候选补丁。"}.get(row["stage"])


def desktop(message):
    # Only fixed text goes to the OS, never a path, provider response or command from the log.
    binary = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    env = {k: v for k, v in os.environ.items() if k.upper() in
           {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "PROGRAMFILES"}}
    try:
        subprocess.run([str(binary), "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", NOTIFY],
                       cwd=binary.parent, env=dict(env, BAND_NOTICE=message), timeout=15,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        pass


class Alerts:
    def __init__(self, rows):
        self.seen = {r["id"]: r["state"] for r in rows}

    def next(self, rows):
        messages = [notice(r) for r in rows if self.seen.get(r["id"]) != r["state"]]
        self.seen = {r["id"]: r["state"] for r in rows}
        return next((m for m in messages if m), None)


class ReadOnly(BaseHTTPRequestHandler):
    timeout = 4

    def log_message(self, *args):
        pass

    def reply(self, code, content=b"", mime="text/plain"):
        self.send_response(code)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; "
                         "object-src 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self):
        app = self.server
        if self.headers.get_all("Host") != [app.address]:
            return self.reply(403)
        if self.path in FILES:
            name, mime = FILES[self.path]
            return self.reply(200, (ROOT / "dashboard" / name).read_bytes(), mime)
        if self.path != "/api/activity":
            return self.reply(404)
        token = self.headers.get("X-Band-Key", "")
        if (not token.isascii() or not secrets.compare_digest(token, app.key)
                or self.headers.get("Origin", app.origin) != app.origin):
            return self.reply(403)
        app.last = monotonic()
        return self.reply(200, json.dumps(app.rows).encode(), "application/json")

    def do_POST(self):
        self.reply(405)


class Viewer(ThreadingHTTPServer):
    allow_reuse_address = False

    def __init__(self, folder=activity.ROOT):
        super().__init__(("127.0.0.1", 0), ReadOnly)
        self.folder = folder
        self.address = "127.0.0.1:" + str(self.server_port)
        self.origin = "http://" + self.address
        self.key = secrets.token_urlsafe(32)
        self.last = monotonic()
        self.rows = activity.recent(folder)

    def handle_error(self, *args):
        pass

    def watch(self, silent):
        alerts = Alerts(self.rows)
        pending, after = None, 0
        while monotonic() - self.last < 240:
            self.rows = activity.recent(self.folder)
            if not silent:
                pending = alerts.next(self.rows) or pending
                if pending and monotonic() >= after and monotonic() - self.last < 90:
                    threading.Thread(target=desktop, args=(pending,), daemon=True).start()
                    pending, after = None, monotonic() + 10
            threading.Event().wait(2)
        self.shutdown()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-open", action="store_true")
    parser.add_argument("--silent", action="store_true")
    args = parser.parse_args()
    with Viewer() as app:
        url = app.origin + "/#" + app.key
        if args.no_open or not webbrowser.open(url):
            print(url, flush=True)
        threading.Thread(target=app.watch, args=(args.silent,), daemon=True).start()
        try:
            app.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
