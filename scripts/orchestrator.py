"""D1: simulate dispatch from a clean, trusted Git checkout. No live mode."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import stat
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.dispatch import MODELS, check_path, simulate, validate
from scripts.snapshot import (Blocked, MAX_DIFF, SECRET, _disable_worktree_filters, _git,
                              _resolve, redact)

SECTIONS = {"Objective", "Why", "Scope", "Files to inspect", "Implementation guidance",
            "Constraints", "Acceptance criteria", "Validation", "Final report"}


def unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise Blocked("duplicate plan field")
    return result


def check_packet(text):
    parts = re.split(r"(?m)^#{1,6}[ \t]+([^\n]+)$", text)
    headings = [name.strip() for name in parts[1::2]]
    if (not SECTIONS <= set(headings) or len(headings) != len(set(headings))
            or any(not body.strip() for body in parts[2::2])):
        raise Blocked("missing, ambiguous or empty task section")


def tree_modes(repo, head):
    modes = {}
    for record in _git(repo, "ls-tree", "-rtz", "--full-tree", head).split(b"\0"):
        if record:
            info, path = record.split(b"\t", 1)
            key = path.decode("utf8").casefold()
            if key in modes:
                raise Blocked("ambiguous tree paths")
            modes[key] = info.split()[0]
    return modes


def check_file(repo, path, modes, *, reading=False):
    check_path(path)
    pieces = path.split("/")
    for i in range(1, len(pieces) + 1):
        part = "/".join(pieces[:i])
        mode = modes.get(part.casefold())
        leaf = part == path
        expected = (b"100644", b"100755") if leaf else (b"040000",)
        if mode and mode not in expected:
            raise Blocked("not a regular repository path")
        try:
            meta = (repo / part).lstat()
        except FileNotFoundError:
            if reading or mode:
                raise Blocked("missing file")
            continue
        valid_type = stat.S_ISREG(meta.st_mode) if leaf else stat.S_ISDIR(meta.st_mode)
        if (not valid_type or getattr(meta, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or (leaf and (not mode or meta.st_nlink > 1))):
            raise Blocked("link, ignored file or invalid path")


def clean_head(repo):
    if _git(repo, "rev-parse", "--show-prefix") != b"\n":
        raise Blocked("select the repository root")
    head = _resolve(repo, "HEAD")
    if _git(repo, "status", "--porcelain=v1", "-z", "--untracked-files=normal",
            "--ignore-submodules=none", overrides=_disable_worktree_filters(repo)):
        raise Blocked("dirty repository")
    return head


def prepare(repo, plan, allowed):
    head = clean_head(repo)
    modes = tree_modes(repo, head)

    def read(path):
        check_file(repo, path, modes, reading=True)
        raw = _git(repo, "cat-file", "blob", head + ":" + path)
        if len(raw) > MAX_DIFF or b"\0" in raw:
            raise Blocked("oversized or binary input")
        text = raw.decode("utf8")
        if SECRET.search(text) or redact(text)[1]:
            raise Blocked("possible secret in input")
        return raw

    raw = read(plan)
    data = json.loads(raw.decode("utf8"), object_pairs_hook=unique_object)
    if not isinstance(data, dict) or not {"jobs"} <= data.keys() <= {"jobs", "quota"}:
        raise Blocked("invalid plan")
    jobs, quota = data["jobs"], data.get("quota", {})
    validate(jobs, allowed, quota)
    if not jobs:
        raise Blocked("empty plan")
    packets = {}
    for j in jobs:
        for output in j["writes"]:
            check_file(repo, output, modes)
        path = j["packet"]
        if path not in packets:
            body = read(path)
            check_packet(body.decode("utf8"))
            packets[path] = sha256(body).hexdigest()
    manifest = dict(mode="offline", head=head, plan=plan, plan_sha256=sha256(raw).hexdigest(),
                    routes={worker: "mock-" + worker for worker in MODELS},
                    allowed=sorted(allowed), models=MODELS, packets=packets, jobs=jobs, quota=quota)
    manifest["sha256"] = sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
    return manifest


def execute(repo, plan, allowed, *, preview=False, benchmark=False, expected=None):
    report = prepare(repo, plan, allowed)
    if expected is not None and expected != report["sha256"]:
        raise Blocked("fingerprint mismatch")
    if preview:
        return dict(report, status="preview")
    runs = ("serial", "parallel") if benchmark else ("parallel",)
    for name in runs:
        report[name] = simulate(report["jobs"], allowed, quota=report["quota"],
                                limit=1 if name == "serial" else 2)
        if clean_head(repo) != report["head"]:
            raise Blocked("stale baseline")
    ok = all(report[k]["status"] == "complete" for k in runs)
    if ok and benchmark:
        report["speedup"] = round(report["serial"]["elapsed_ms"] / report["parallel"]["elapsed_ms"], 3)
    return dict(report, status="complete" if ok else "incomplete")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--plan", default="config/d1.json")
    parser.add_argument("--allow", nargs="+", choices=sorted(MODELS), default=[])
    parser.add_argument("--sha256")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--preview", action="store_true")
    mode.add_argument("--benchmark", action="store_true")
    args = parser.parse_args()
    try:
        result = execute(args.repo, args.plan, set(args.allow), preview=args.preview,
                         benchmark=args.benchmark, expected=args.sha256)
        code = 3 if result["status"] == "incomplete" else 0
    except Blocked as exc:
        code, result = 2, dict(mode="offline", status="blocked", reason=str(exc))
    except KeyboardInterrupt:
        code, result = 130, dict(mode="offline", status="cancelled")
    except (ValueError, OSError, RecursionError):
        code, result = 2, dict(mode="offline", status="blocked", reason="invalid plan or repository")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
