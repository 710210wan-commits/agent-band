"""Shared dispatch loop and offline simulator. No commands or provider SDKs."""
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from graphlib import TopologicalSorter
import ntpath
import re
from threading import Event
from time import monotonic

from scripts.path_policy import SENSITIVE

MODELS = {"kimi": "k3.1-pro[1m]", "gemini": "gemini-4-neon-high"}
REQUIRED = {"id", "worker", "writes", "packet", "delay_ms", "timeout_ms"}
OPTIONAL = {"depends", "outcome"}
ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}")


def check_path(path):
    if (not isinstance(path, str) or len(path) > 240 or not path.isprintable()
            or "\\" in path or ":" in path or "~" in path or SENSITIVE.search(path)
            or any(not p or p.casefold() in (".git", ".local", ".venv")
                   or p.endswith((" ", ".")) or ntpath.isreserved(p) for p in path.split("/"))):
        raise ValueError("unsafe repository path")


def _overlap(a, b):
    return any(x == y or x.startswith(y + "/") or y.startswith(x + "/") for x in a for y in b)


def _check_job(j):
    if not isinstance(j, dict) or not REQUIRED <= j.keys() <= REQUIRED | OPTIONAL:
        raise ValueError("unexpected task fields")
    if (not isinstance(j["worker"], str) or j["worker"] not in MODELS
            or j.get("outcome", "ok") not in ("ok", "failed")):
        raise ValueError("invalid mock client")
    deps = j.get("depends", [])
    if (not isinstance(deps, list) or len(deps) > 64
            or any(not isinstance(v, str) or not ID.fullmatch(v) for v in [j["id"], *deps])
            or len(set(deps)) != len(deps)):
        raise ValueError("invalid id or dependencies")
    if any(type(j[k]) is not int or not 1 <= j[k] <= 10000 for k in ("delay_ms", "timeout_ms")):
        raise ValueError("invalid timing")
    if not isinstance(j["writes"], list) or not 1 <= len(j["writes"]) <= 32:
        raise ValueError("invalid writes")
    check_path(j["packet"])
    paths = []
    for path in j["writes"]:
        check_path(path)
        if _overlap(paths, [path.casefold()]):
            raise ValueError("overlapping files in task")
        paths.append(path.casefold())


def validate(jobs, allowed, quota):
    if (not isinstance(jobs, list) or len(jobs) > 64
            or not isinstance(allowed, (set, frozenset)) or not allowed <= MODELS.keys()
            or not isinstance(quota, dict) or not quota.keys() <= MODELS.keys()
            or any(v is not None and (type(v) not in (int, float) or not 0 <= v <= 100)
                   for v in quota.values())):
        raise ValueError("invalid job list, worker scope or quota")
    for j in jobs:
        _check_job(j)
    graph = {j["id"]: j.get("depends", []) for j in jobs}
    if len(graph) != len(jobs) or set(TopologicalSorter(graph).static_order()) != graph.keys():
        raise ValueError("duplicate id or unknown dependency")


def simulate(jobs, allowed, *, limit=2, quota=None):
    if type(limit) is not int or limit not in (1, 2):
        raise ValueError("invalid concurrency")
    quota = {} if quota is None else quota
    validate(jobs, allowed, quota)
    stop = Event()

    def client(job):
        begin = monotonic()
        timeout = job["timeout_ms"]
        cancelled = stop.wait(min(timeout, job["delay_ms"]) / 1000)
        status = job.get("outcome", "ok")
        if cancelled:
            status = "cancelled"
        elif job["delay_ms"] >= timeout or (monotonic() - begin) * 1000 >= timeout:
            status = "timeout"
        return dict(status=status)

    return schedule_validated(jobs, allowed, limit, quota, client, stop)


def schedule_validated(jobs, allowed, limit, quota, client, stop):
    """Only callers choose the client. Task data never supplies executable arguments."""
    with ThreadPoolExecutor(max_workers=limit, thread_name_prefix="dispatch") as pool:
        try:
            return _schedule(jobs, allowed, limit, quota, pool, client)
        finally:
            stop.set()


def _schedule(jobs, allowed, limit, quota, pool, client):
    start = monotonic()

    def elapsed():
        return round((monotonic() - start) * 1000, 3)

    def timed(job):
        begin = elapsed()
        result = client(job)
        end = elapsed()
        return dict(result, start_ms=begin, end_ms=end, duration_ms=round(end - begin, 3))

    warnings = []
    for name in sorted(allowed & {j["worker"] for j in jobs}):
        pct = quota.get(name)
        if pct is None:
            warnings.append(name + ":unknown_quota")
        elif 0 < pct < 20:
            warnings.append(name + ":low_quota")

    results = {j["id"]: dict(worker=j["worker"], model=j["model"] if "model" in j else MODELS[j["worker"]])
               for j in jobs}
    writes = {j["id"]: {p.casefold() for p in j["writes"]} for j in jobs}
    pending = []
    for job in jobs:
        worker = job["worker"]
        if worker not in allowed:
            results[job["id"]]["status"] = "unauthorized"
        elif quota.get(worker) == 0:
            results[job["id"]]["status"] = "exhausted"
        else:
            pending.append(job)
    active = {}
    peak = 0
    while pending or active:
        for job in pending.copy():
            if len(active) == limit:
                break
            deps = [results[d].get("status") for d in job.get("depends", [])]
            if any(s and s != "ok" for s in deps):
                results[job["id"]]["status"] = "blocked"
                pending.remove(job)
                continue
            if None in deps:
                continue
            if any(job["worker"] == other["worker"] or _overlap(writes[job["id"]], writes[other["id"]])
                   for other in active.values()):
                continue
            active[pool.submit(timed, job)] = job
            pending.remove(job)
            peak = max(peak, len(active))
        if not active:  # Propagate blocked ancestors in reverse input order.
            continue
        done, _ = wait(active, return_when=FIRST_COMPLETED)
        for task in done:
            job = active.pop(task)
            results[job["id"]].update(task.result())

    ok = all(row["status"] == "ok" for row in results.values())
    return dict(status="complete" if ok else "incomplete", tasks=results, peak=peak,
                elapsed_ms=elapsed(), warnings=warnings)
