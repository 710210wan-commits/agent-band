"""Lossy, local observation of CLI stages. Never read or alter the candidate checkpoint."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets
import stat
import tempfile
from threading import Event, Lock, Thread
from time import time

ROOT = Path(__file__).resolve().parents[1] / ".local/activity"
STAGES = {"preview", "design", "run", "retry", "verify", "review", "apply", "diff", "research"}
STATES = {"busy", "done", "blocked", "cancelled", "incomplete", "empty"}
JOB_STATES = {"queued", "running", "ok", "timeout", "exhausted", "unavailable", "failed"}
FILENAME = re.compile(r"stage-[a-f0-9]{24}\.json")
MAX_AGE = 7 * 86400


def directory(folder, create=False):
    for path in (folder.parent, folder):
        if create:
            path.mkdir(exist_ok=True)
        meta = path.lstat()
        if not stat.S_ISDIR(meta.st_mode) or meta.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("unsafe directory")


def safe_row(path, now):
    """Treat files as untrusted even when in the tool's own ignored directory."""
    meta = path.lstat()
    if (not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1 or meta.st_size > 8192
            or meta.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        return None
    row = json.loads(path.read_bytes())
    if (not isinstance(row, dict) or set(row) != {"project", "plan", "stage", "state", "mock",
                                                 "started", "updated", "jobs", "panel"}
            or row["stage"] not in STAGES or row["state"] not in STATES or type(row["mock"]) is not bool
            or row["panel"] not in ("", "dual", "trio")
            or not re.fullmatch("[a-f0-9]{8}", row["project"])
            or not re.fullmatch("(?:[a-f0-9]{10})?", row["plan"])
            or any(type(row[k]) not in (int, float) for k in ("started", "updated"))
            or not 0 < row["started"] <= row["updated"] <= now + 60
            or not isinstance(row["jobs"], list) or len(row["jobs"]) > 16):
        return None
    for job in row["jobs"]:
        research = row["stage"] == "research"
        if (not isinstance(job, list) or len(job) != 3
                or job[0] not in (("search", "read", "challenge", "synthesis") if research else ("impl", "test"))
                or not re.fullmatch(r"(?:codex|kimi|gemini)?" if research else
                                    r"(?:kimi|gemini|(?:ext|openai|ollama|qwen|deepseek)-[a-f0-9]{6})?", job[1])
                or job[2] not in JOB_STATES):
            return None
    if row["state"] == "busy" and now - row["updated"] > 45:
        row["state"] = "stale"
    return dict(row, id=path.stem[6:])


def recent(folder=ROOT, *, prune=False):
    now = int(time())
    rows = []
    try:
        directory(folder)
        for path in folder.iterdir():
            if not FILENAME.fullmatch(path.name):
                continue
            try:
                row = safe_row(path, now)
                if row and now - row["updated"] <= MAX_AGE:
                    rows.append(row)
                elif row and prune:
                    path.unlink()
            except (ValueError, OSError, TypeError, RecursionError):
                continue
    except (ValueError, OSError):
        return []
    rows.sort(key=lambda r: (r["updated"], r["started"], r["id"]), reverse=True)
    active = [r for r in rows if r["state"] == "busy"]
    return (active + [r for r in rows if r["state"] != "busy"])[:40]


def seat(worker, kinds):
    if worker in ("kimi", "gemini", "codex"):
        return worker
    if worker and re.fullmatch("ext-[0-9a-f]{16}", worker):
        return kinds.get(worker, "ext") + worker[3:10]
    return ""


class Stage:
    def __init__(self, stage, repo, *, mock=False, panel="", folder=ROOT):
        self.lock, self.stop = Lock(), Event()
        self.path = folder / ("stage-" + secrets.token_hex(12) + ".json")
        self.slots = {}
        self.kinds = {}
        project = sha256(os.fsencode(os.path.normcase(str(repo)))).hexdigest()[:8]
        self.row = dict(project=project, plan="", stage=stage, state="busy", mock=mock,
                        started=time(), updated=time(), jobs=[], panel=panel)
        self.enabled = stage in STAGES
        if self.enabled:
            try:
                directory(folder, True)
                recent(folder, prune=True)
                self.publish()
                Thread(target=self.heartbeat, daemon=True).start()
            except (OSError, RuntimeError, ValueError):
                self.enabled = False

    def heartbeat(self):
        while not self.stop.wait(10):
            with self.lock:
                if self.stop.is_set():
                    return
                self.publish()

    def publish(self):
        if not self.enabled:
            return
        try:
            directory(self.path.parent)
            self.row["updated"] = time()
            with tempfile.NamedTemporaryFile("w", dir=self.path.parent, delete=False) as stream:
                json.dump(self.row, stream)
            temp = Path(stream.name)
            try:
                os.replace(temp, self.path)
            finally:
                temp.unlink(missing_ok=True)
        except (OSError, ValueError):
            pass

    def bind(self, plan):
        with self.lock:
            self.row["plan"] = plan["sha256"][:10]
            if self.row["stage"] == "review":
                self.row["panel"] = plan.get("roles", {}).get("panel", "dual")
            if self.row["stage"] in ("run", "retry", "research"):
                for worker, (_, route) in plan.get("clients", {}).items():
                    if isinstance(route, dict) and route.get("kind") in ("openai", "ollama", "deepseek", "qwen"):
                        self.kinds[worker] = route["kind"]
                for job in plan["jobs"]:
                    tid = job["id"]
                    self.slots[tid] = len(self.row["jobs"])
                    self.row["jobs"].append([tid.rsplit(".", 1)[-1], "", "queued"])
            self.publish()

    def update(self, tasks):
        with self.lock:
            for tid, row in tasks.items():
                if tid in self.slots:
                    state = row.get("status")
                    self.row["jobs"][self.slots[tid]][1:] = [
                        seat(row.get("worker"), self.kinds), state if state in JOB_STATES else "failed"]
            self.publish()

    def finish(self, code, status=""):
        with self.lock:
            self.stop.set()
            self.row["state"] = ({2: "blocked", 130: "cancelled"}.get(code, "incomplete") if code
                                 else "empty" if status == "empty" else "done")
            self.publish()
