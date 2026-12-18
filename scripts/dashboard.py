"""Loopback dashboard. Only an explicit connectivity probe can request a fixed test reply."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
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

from scripts import model_choices as choices
from scripts import discovery, install_skills, onboarding, providers, routing, trial
from scripts.dispatch import MODELS
from scripts.review import SEATS

ASSETS = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/setup.js": ("setup.js", "text/javascript"),
          "/profiles.js": ("profiles.js", "text/javascript"),
          "/style.css": ("style.css", "text/css")}
PROVIDERS = ("codex", "kimi", "gemini")


def sample():
    # Use a short-lived process so stalled provider threads cannot accumulate in the GUI.
    p = subprocess.run([sys.executable, "-I", "-X", "utf8", str(ROOT / "scripts/quota.py"), "--json"],
                       cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                       stderr=subprocess.DEVNULL, timeout=23, check=True)
    data = json.loads(p.stdout)
    data["gemini"] = data.pop("antigravity")
    return data


def read_catalogs():
    result = {}

    def read(name):
        try:
            result[name] = choices.catalog(name)
        except Exception:
            result[name] = []

    threads = [threading.Thread(target=read, args=(key,), daemon=True) for key in PROVIDERS]
    for thread in threads:
        thread.start()
    deadline = monotonic() + 24
    for thread in threads:
        thread.join(max(0, deadline - monotonic()))
    return {k: result.get(k, []) for k in PROVIDERS}


class Cache:
    """One in-flight read per resource, including when several tabs refresh together."""
    def __init__(self, seconds, read):
        self.lock = threading.Lock()
        self.ttl, self.read = seconds, read
        self.expires, self.value = 0, None

    def get(self):
        with self.lock:
            if monotonic() >= self.expires:
                self.value = self.read()
                self.expires = monotonic() + self.ttl
            return self.value


class Dashboard(ThreadingHTTPServer):
    allow_reuse_address = False

    def __init__(self, prefs=choices.PREFS):
        super().__init__(("127.0.0.1", 0), Handler)
        self.origin = "http://127.0.0.1:" + str(self.server_port)
        self.key = secrets.token_urlsafe(32)
        self.last = monotonic()
        self.quota = Cache(15, sample)
        self.catalogs = Cache(600, read_catalogs)
        self.discovery = Cache(15, discovery.scan)
        self.setup = prefs.with_name("onboarding.json")
        self.prefs = prefs
        self.changes = threading.Lock()
        self.testing = threading.Lock()

    def configure(self, body):
        if body == {"action": "install_agy"}:
            from scripts.install_agy import install
            return install()
        with self.changes:
            if not body:
                return onboarding.public(onboarding.read(self.setup))
            if body == {"action": "install_skills"}:
                self.discovery.expires = 0
                return install_skills.skills(True)
            if body == {"action": "rescan"}:
                self.discovery.expires = self.quota.expires = self.catalogs.expires = 0
                return onboarding.public(onboarding.read(self.setup))
            state = onboarding.change(body, self.setup)
            if "port" in body:
                self.discovery.expires = self.quota.expires = self.catalogs.expires = 0
            return onboarding.public(state)

    def handle_error(self, *args):
        # Never log HTTP input, API credentials or provider diagnostics.
        pass

    def probe(self, body):
        if body.get("action") == "trial":
            seat = body.get("seat")
            if (not isinstance(seat, str) or seat not in trial.MODELS
                    or set(body) != {"action", "seat", "model", "confirm", "host_gemini"}
                    or body["model"] != trial.MODELS[seat] or body["confirm"] is not True
                    or body["host_gemini"] is not (seat == "gemini")):
                raise ValueError("invalid trial")
            if not self.testing.acquire(blocking=False):
                raise FileExistsError("trial in progress")
            try:
                return trial.execute(seat, self.prefs.parent, host_gemini=body["host_gemini"])
            finally:
                self.testing.release()
                self.quota.expires = 0
        if body.get("action") == "list":
            spec = dict(body["spec"], name="catalog", model="catalog", response="")
            _, record = providers.create(spec, body.get("key"))
            return {"models": providers.catalog(record)}
        if body.get("action") != "ping":
            raise providers.Failure("invalid")
        book = choices.read_book(self.prefs)
        if body.get("revision") != choices.revision(book):
            raise FileExistsError("connections changed")
        record = book["providers"][body["id"]]
        answer = providers.chat(record, "Reply with exactly BAND_OK. No tools.", timeout=25)
        return {"connected": True, "exact": answer.strip() == "BAND_OK"}

    def recommend(self, body):
        # Account samples come from this tab, strictly for offline illustration.
        if set(body) - {"language"} != {"revision", "kind", "size", "capacity", "wizard"} or type(body["wizard"]) is not bool:
            raise ValueError("invalid simulation")
        book = choices.read_book(self.prefs)
        if choices.revision(book) != body["revision"]:
            raise FileExistsError("settings changed")
        records = book.get("providers", {})
        team = choices.select(book, "自动均衡" if body["wizard"] else book["active"])
        capacity = body["capacity"]
        if (not isinstance(capacity, dict) or not capacity.keys() <= MODELS.keys() | records.keys()
                or any(q is not None and (type(q) not in (int, float) or not 0 <= q <= 100)
                       for q in capacity.values())):
            raise ValueError("invalid seat capacity")
        models = {w: (team["models"][w] if w in MODELS else records[w]["model"]) for w in capacity}
        policy = routing.active(book.get("profiles", {}), models, records)
        roles = team["roles"]
        result = routing.recommend(roles, policy, body["kind"], body["size"], "build", capacity, body.get("language"))
        result["independence"] = routing.independence(result["decisions"], policy, roles["panel"])
        return result

    def model_info(self, changes=None, *, preset=False, provider=False, profile=False, research=False):
        catalogs = self.catalogs.get()
        with self.changes:
            if changes is not None and not preset and not provider and not profile and not research:
                choices.save(changes, catalogs, self.prefs)
            book = choices.read_book(self.prefs)
            if preset:
                book = choices.change(book, changes, catalogs, self.prefs)
            if provider:
                book = choices.change_provider(book, changes, self.prefs)
            if profile:
                book = choices.change_profile(book, changes, self.prefs)
            if research:
                book = choices.change_research(book, changes, self.prefs)
            saved = choices.select(book)["models"]
        active = dict(MODELS, codex=SEATS["codex"][1])
        options = {k: sorted(choices.ALLOWED[k].intersection(catalogs[k]) | {MODELS[k]}) for k in MODELS}
        return dict(catalogs=catalogs, saved=saved, defaults=active, options=options,
                    research=book.get("research", choices.RESEARCH), researchModels=active,
                    profiles=book.get("profiles", {}), profileCatalog=choices.profile_catalog(book),
                    providers={k: providers.public(r) for k, r in book.get("providers", {}).items()},
                    endpoints=providers.DEFAULTS, env=providers.ENV, maxProviders=providers.MAX_COUNT,
                    active=book["active"], teams=choices.teams(book), builtins=list(choices.BUILTINS),
                    revision=choices.revision(book), limit=choices.MAX_CUSTOM)


class Handler(BaseHTTPRequestHandler):
    timeout = 5

    def log_message(self, *args):
        pass

    def reply(self, code, data, mime="application/json"):
        raw = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; "
                         "object-src 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(raw)

    def local(self):
        return self.headers.get_all("Host") == [self.server.origin[7:]]

    def do_GET(self):
        if not self.local() or self.path not in ASSETS:
            return self.reply(404, {})
        name, mime = ASSETS[self.path]
        self.reply(200, (ROOT / "dashboard" / name).read_bytes(), mime)

    def do_POST(self):
        app = self.server
        token = self.headers.get("X-Band-Key", "")
        if (self.headers.get("Content-Type") != "application/json" or "Transfer-Encoding" in self.headers
                or len(self.headers.get_all("Content-Length", [])) != 1):
            return self.reply(400, {})
        try:
            size = int(self.headers["Content-Length"])
            if not 2 <= size <= 8192:
                return self.reply(400, {})
            # Consume bounded POST bodies before closing even on a denied request. Otherwise
            # Windows can reset the connection before the client receives the 403.
            raw = self.rfile.read(size)
            if (not self.local() or self.headers.get_all("Origin") != [app.origin]
                    or not token.isascii() or not secrets.compare_digest(token, app.key)):
                return self.reply(403, {})
            body = json.loads(raw)
            if not isinstance(body, dict) or (self.path not in (
                    "/api/save", "/api/team", "/api/provider", "/api/probe", "/api/setup",
                    "/api/profile", "/api/recommend", "/api/research-settings", "/api/research-preview") and body):
                return self.reply(400, {})
            app.last = monotonic()
            if self.path == "/api/setup":
                result = app.configure(body)
            elif self.path == "/api/discover":
                result = dict(app.discovery.get(), trials=trial.describe(app.prefs.parent))
            elif self.path == "/api/quota":
                result = app.quota.get()
            elif self.path == "/api/models":
                result = app.model_info()
            elif self.path == "/api/save":
                result = app.model_info(body)
            elif self.path == "/api/team":
                result = app.model_info(body, preset=True)
            elif self.path == "/api/provider":
                result = app.model_info(body, provider=True)
            elif self.path == "/api/profile":
                result = app.model_info(body, profile=True)
            elif self.path == "/api/research-settings":
                result = app.model_info(body, research=True)
            elif self.path == "/api/research-preview":
                from scripts import investigate, research_policy
                levels = body.get("capacity", {})
                if (set(body) - {"capacity"} != {"research", "pages"} or type(body["pages"]) is not int
                        or not isinstance(levels, dict) or not levels.keys() <= investigate.r.MODELS.keys()
                        or any(v is not None and (type(v) not in (float, int) or not 0 <= v <= 100)
                               for v in levels.values())
                        or not 0 <= body["pages"] <= 3):
                    raise ValueError("invalid preview")
                seats = choices.check_research(body["research"])
                picker = research_policy.Picker(choices.read_book(app.prefs), levels, research_policy.samples())
                try:
                    sample = investigate.plan("sample", seats["search"], seats["read"],
                                              [f"https://example.org/{i}" for i in range(body["pages"])],
                                              picker=picker)
                except investigate.Blocked as exc:
                    return self.reply(200, {"blocked": str(exc)})
                result = {"steps": [{k: row[k] for k in ("role", "worker", "reason")}
                                    for row in sample["jobs"]]}
            elif self.path == "/api/recommend":
                result = app.recommend(body)
            elif self.path == "/api/probe":
                result = app.probe(body)
            elif self.path == "/api/stop":
                self.reply(200, {})
                app.shutdown()
                return
            else:
                return self.reply(404, {})
        except providers.Failure as exc:
            return self.reply(400, {"error": str(exc)})
        except FileExistsError:
            return self.reply(409, {})
        except (ValueError, TypeError, RecursionError, KeyError):
            return self.reply(400, {})
        except Exception:
            return self.reply(503, {})
        self.reply(200, result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-open", action="store_true", help="Print a private launch link instead of opening it")
    args = parser.parse_args()
    with Dashboard() as app:
        url = app.origin + "/#" + app.key
        if args.no_open or not webbrowser.open(url):
            print(url, flush=True)
        print("Agent Band running on loopback. Ctrl+C to stop.", flush=True)

        def expire():
            while monotonic() - app.last < 1800:
                threading.Event().wait(30)
            app.shutdown()

        threading.Thread(target=expire, daemon=True).start()
        try:
            app.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
