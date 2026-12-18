"""Break down one scoped goal and drive a resumable build, test and review cycle."""
import argparse
from contextlib import contextmanager
import json
from pathlib import Path
import re
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import activity, coordinate, develop as dev, edits, integration, languages, model_choices as mc
from scripts import research, routing
from scripts.snapshot import Blocked

FEEDBACK = {
    "generate": "Produce a fresh answer. Check the contract, paths, syntax and required output format carefully.",
    "verify": "The isolated tests failed. Reimplement the original contract, checking edge cases. Do not edit tests.",
}


def decompose(goal, targets=None, tests=None, create=False, support=(), new_test=False, batched=False):
    edits.safe(goal, 3000)
    if not targets:
        paths = re.findall(r'(?<![a-zA-Z0-9_./\\-])(?:scripts|src|lib|dashboard)/[a-zA-Z0-9_./-]+\.(?:py|[cm]?[jt]s|cs)(?![a-zA-Z0-9_/-])', goal)
        targets = list(dict.fromkeys(p for p in paths if languages.role(p) == "impl"))
    if not 1 <= len(targets) <= (8 if batched else 4) or tests and len(tests) != len(targets):
        raise Blocked("provide up to 4 targets (8 batched) and one corresponding test each")
    if len(targets) > 1 and languages.family(targets) == "csharp":
        raise Blocked("use --plan with one C# console test entry point")
    pairs = [pair(goal, target, tests[i] if tests else None, create, new_test) for i, target in enumerate(targets)]
    return dict(edits=[item for pair_items in pairs for item in pair_items], support=list(support))


def pair(goal, target, test, create, new_test):
    kind = languages.language(target)
    test = test or languages.test_path(target)
    if (languages.language(test) != kind or languages.role(test) != "test"
            or languages.role(target) != "impl" or target.casefold() == test.casefold()):
        raise Blocked("expected distinct implementation and test of the same language")
    contract = (f"Implement the acceptance criteria in {target}. Keep changes minimal. "
                f"A separate seat owns tests. Do not add self-tests, demos or test runners here.\n{goal}")
    checks = (f"Write independent executable tests for {target}. Cover ordinary, boundary and invalid inputs "
              f"specified in the contract. Preserve existing assertions. Do not duplicate the implementation.\n{goal}")
    return [dict(path=target, create=create, goal=contract),
            dict(path=test, create=create or new_test, goal=checks, context=[] if create else [target])]


def plan(args, book):
    if (args.after and not args.project) or (args.project and args.plan):
        raise Blocked("use --after with --project and --goal")
    if args.plan and (args.target or args.test or args.new or args.new_test or args.support):
        raise Blocked("use either a goal or a plan")
    if (args.batch_size and not args.project) or (args.share_interfaces and not args.batch_size):
        raise Blocked("use --share-interfaces with --project --batch-size")
    if (args.verify_package or args.fixture or args.container_temp) and not args.batch_size:
        raise Blocked("verification packages require batched integration")
    spec = (decompose(args.goal, args.target, args.test, args.new, args.support, args.new_test, args.batch_size)
            if args.goal is not None else None)
    if args.batch_size:
        spec["_batched"] = True
    kind = coordinate.classify(args.goal or "", "build", "normal", args.kind)[2]
    params = ["--repo", str(args.repo), "--intent", "build", "--size", "normal", "--kind", kind,
              "--plan", args.plan or "@workflow"]
    if args.preset:
        params.extend(["--preset", args.preset])
    for worker in args.allow:
        params.extend(["--allow", worker])
    info, _ = coordinate.prepare(coordinate.parse(params + ["preview"]), book, inline=spec)
    p = info["plan"]
    if p.get("design"):
        raise Blocked("external architect selected: complete the opinion phase separately before using workflow")
    roles = info["roles"]
    if (roles["panel"] == "trio") != args.trio:
        raise Blocked("review panel differs from preset, check --trio")
    if len(p["jobs"]) < 2 or {j["id"].split(".")[-1] for j in p["jobs"]} != {"impl", "test"}:
        raise Blocked("workflow requires both implementation and tests")
    if spec and len(info["workers"]) > 1 and all(roles[r] == "auto" for r in routing.ROLES):
        p["strategy"] = "parallel"
    if args.project:
        from scripts import planner
        planner.bind(args.repo, p, args.after)
        if args.batch_size:
            integration.bind(p, args.batch_size, args.share_interfaces)
            if args.container_temp:
                if p.get("language", "python") != "python":
                    raise Blocked("container temp requires Python")
                p["integration"]["container_temp"] = True
            if args.fixture:
                if p.get("language", "python") != "python":
                    raise Blocked("fixtures require Python")
                data = integration.fixtures(args.repo, p["head"], args.fixture)
                p["integration"]["fixtures"] = {name: dev.digest(text) for name, text in data.items()}
            if args.verify_package:
                if p.get("language", "python") != "python":
                    raise Blocked("ai_jury requires Python")
                integration.jury_sources()
                p["integration"]["verify_package"] = {"ai_jury": integration.JURY_SOURCES}
    study = None
    if args.question:
        if not args.research_seat:
            raise Blocked("name the research seats separately")
        study = research.plan(args.question, args.research_seat, args.url)
    elif args.url or args.research_seat:
        raise Blocked("research options require --question")
    reviewers = ["codex", "kimi"] + (["gemini"] if args.trio else [])
    steps = (["research"] if study else []) + (["build", "verify", "review", "decision"])
    scope = dict(version=1, repo=str(args.repo), retries=args.retries, feedback=FEEDBACK,
                 reviewers={w: research.MODELS[w] for w in reviewers}, mode=roles["mode"],
                 research=study["sha256"] if study else None, steps=steps)
    if args.batch_size:
        scope["feedback"] = dict(FEEDBACK, context="Regenerate using the updated verified upstream interface.")
    p["workflow"] = scope
    p["recommendations"] = routing.decide(p["jobs"], p.get("strategy"), roles, p["routing"], {})
    p["independence"] = routing.independence(p["recommendations"], p["routing"]["profiles"], roles["panel"])
    p.pop("sha256")
    p["sha256"] = dev.digest(p)
    return dict(sha256=p["sha256"], plan=p, steps=steps, research=study,
                max_generation_calls=len(p["jobs"])*(1+args.retries), workers=info["workers"],
                host_gemini=bool(info["host_gemini"] or args.trio or (study and study["host_gemini"])))


@contextmanager
def exclusive(repo, p):
    import msvcrt
    with dev.session(repo, p) as (path, _):
        lock = path.with_suffix(".flow.lock")
        dev._plain(lock)
    with lock.open("a+b") as handle:
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise Blocked("workflow already running") from None
        yield


def record(repo, p, **entries):
    with dev.session(repo, p) as (path, state):
        receipts = state.setdefault("receipts", {})
        if entries:
            receipts.update(entries)
            dev.persist(path, state)
        return receipts


def status(repo, p):
    with dev.session(repo, p) as (_, state):
        result = dev.summary(p, state)
        proof = state.get("receipts", {})
        review = proof.get("review", {})
        if not result.get("verified") or review.get("bundle") != result.get("bundle"):
            review = {}
        if "integration" in p:
            info = result["integration"]
            passed = {tid for group in p["integration"]["batches"][:len(info["passed"])] for tid in group}
            shared = {tid for job in p["jobs"] for tid in job["interfaces_from"]}
            info["interfaces"] = {j["id"]: integration.api(j, state["tasks"][j["id"]])
                                  for j in p["jobs"] if j["id"] in passed & shared}
        result.update(research=proof.get("research"), review=review, ready=bool(review.get("clear")))
        return result


@contextmanager
def phase(repo, p, stage):
    observer = activity.Stage(stage, repo)
    observer.bind(p)
    try:
        yield observer
    except BaseException:
        observer.finish(3)
        raise
    else:
        observer.finish(0)


def retry(repo, p, tid, row, reason, tasks=None):
    job = next(j for j in p["jobs"] if j["id"] == tid)
    levels = dev.live_capacity(set(job["workers"]))
    fresh = [w for w in job["workers"] if w != row["worker"]]
    roles = p.get("roles", mc.ROLES)
    for pool in (fresh, job["workers"]):
        decision = routing.decide([dict(job, workers=pool)], "single", roles, p["routing"], levels)[0]
        if decision["worker"]:
            break
    target = decision["worker"]
    if not target:
        raise Blocked("retry has no eligible worker")
    feedback = p["workflow"]["feedback"][reason]
    request = dev.retry_request(p, tasks or {tid: row}, tid, target, feedback)
    with phase(repo, p, "retry") as observer:
        return dev.run(repo, p, request["sha256"], dev.live_client, levels, tid, target, feedback, observer=observer)


def repair_request(p, saved, args):
    # Never interpret reviewer text as executable instructions or retry authorization.
    if (not saved.get("review") or saved.get("ready") or saved["bundle"] != args.bundle
            or args.job not in saved["tasks"]):
        raise Blocked("repair requires a current reviewed candidate with unresolved findings")
    if saved["tasks"][args.job]["attempt"] > p["workflow"]["retries"]:
        raise Blocked("retry limit reached")
    proposal = dev.retry_request(p, saved["tasks"], args.job, args.to, args.note)
    return dict(request=proposal, bundle=args.bundle, correction=dev.digest([args.bundle, proposal]))


def outcome(flow, code, state, **details):
    return dict(sha256=flow["sha256"], status=state, exit_code=code, **details)


def run_batches(repo, flow, result, resume):
    from scripts.check_candidate import isolated
    p = flow["plan"]
    limit = 1 + p["workflow"]["retries"]
    while (active := result["integration"]["active"]):
        rows = result["tasks"]
        if any(t not in rows for t in active):
            with phase(repo, p, "run") as observer:
                result = dev.run(repo, p, p["sha256"], dev.live_client, dev.live_capacity, observer=observer)
            if any(t not in result["tasks"] for t in active):
                return outcome(flow, 3, "generation_incomplete", candidate=result)
            continue
        if not resume and any(rows[t]["status"] == "running" for t in active):
            return outcome(flow, 3, "interrupted", candidate=result)
        bad = next((t for t in active if rows[t]["status"] != "ok"), None)
        reason = "generate"
        if not bad:
            bad = next((j["id"] for j in p["jobs"] if j["id"] in active
                        and integration.stale(p, j, rows, dev.digest)), None)
            reason = "context"
        if not bad:
            try:
                with phase(repo, p, "verify"):
                    dev.verify(repo, p, result["integration"]["next_bundle"], isolated)
                result = status(repo, p)
                continue
            except Blocked as exc:
                failed = str(exc) == "isolated tests failed" or str(exc).startswith("isolated test failed: ")
                owners = [t for t in active if t.endswith(".impl")]
                if not failed or len(owners) != 1 or rows[owners[0]]["attempt"] >= limit:
                    return outcome(flow, 3, "verification_failed", reason=str(exc), candidate=result)
                bad, reason = owners[0], "verify"
        if rows[bad]["attempt"] >= limit:
            return outcome(flow, 3, "generation_incomplete", reason=reason, candidate=result)
        result = retry(repo, p, bad, rows[bad], reason, rows)
    return result


def cycle(repo, flow, host, accepted=None, resume=False):
    p = flow["plan"]
    limit = 1 + p["workflow"]["retries"]
    proof = record(repo, p)
    study = flow["research"]
    if study:
        data = proof.get("research")
        if not data or data.get("exit_code") != 0:
            levels = coordinate.capacity({j["worker"] for j in study["jobs"]})
            if any(v in (0, "unavailable") for v in levels.values()):
                raise Blocked("research seat unavailable")
            data = research.execute(study, study["sha256"], host)
            record(repo, p, research=data)
        digest = dev.digest(data)
        if data["exit_code"] or (accepted != digest and proof.get("accepted") != digest):
            return outcome(flow, 3, "research_incomplete" if data["exit_code"] else "check_evidence",
                           evidence=digest, research=data)
        record(repo, p, accepted=digest)
    result = status(repo, p)
    if result["review"]:
        return outcome(flow, 0 if result["ready"] else 3, "ready" if result["ready"] else "review_attention",
                       candidate=result)
    if "integration" in p:
        result = run_batches(repo, flow, result, resume)
        if "exit_code" in result:
            return result
    while True:
        if len(result["tasks"]) < len(p["jobs"]):
            with phase(repo, p, "run") as observer:
                result = dev.run(repo, p, p["sha256"], dev.live_client, dev.live_capacity, observer=observer)
        bad = [(tid, row) for tid, row in result["tasks"].items() if row["status"] != "ok"]
        if bad:
            if not resume and any(row["status"] == "running" for _, row in bad):
                return outcome(flow, 3, "interrupted", candidate=result)
            if any(row["attempt"] >= limit for _, row in bad):
                return outcome(flow, 3, "generation_incomplete", candidate=result)
            tid, row = bad[0]
            result = retry(repo, p, tid, row, "generate")
            continue
        if not result.get("bundle"):
            return outcome(flow, 3, "generation_incomplete", candidate=result)
        bundle = result["bundle"]
        try:
            if not result.get("verified"):
                from scripts.check_candidate import isolated
                with phase(repo, p, "verify"):
                    dev.verify(repo, p, bundle, isolated)
        except Blocked as exc:
            impl = [k for k in result["tasks"] if k.endswith(".impl")]
            failed = str(exc) == "isolated tests failed" or str(exc).startswith("isolated test failed: ")
            if failed and len(impl) == 1 and result["tasks"][impl[0]]["attempt"] < limit:
                tid = impl[0]
                result = retry(repo, p, tid, result["tasks"][tid], "verify")
                continue
            return outcome(flow, 3, "verification_failed", reason=str(exc), candidate=result)
        break
    levels = coordinate.capacity(set(p["workflow"]["reviewers"]))
    if any(v in (0, "unavailable") for v in levels.values()):
        return outcome(flow, 3, "review_unavailable", candidate=status(repo, p))
    with phase(repo, p, "review"):
        reviewed = dev.review_candidate(repo, p, bundle, True, host)
    if reviewed["status"] == "complete" and not reviewed["exit_code"]:
        record(repo, p, review=reviewed)
    result = status(repo, p)
    result["review"] = reviewed
    if not result["ready"]:
        return outcome(flow, 3, "review_attention", candidate=result)
    return outcome(flow, 0, "ready", candidate=result)


def execute(args, flow):
    if args.action == "preview":
        return flow
    if args.sha256 != flow["sha256"]:
        raise Blocked("workflow changed, preview again")
    p = flow["plan"]
    repo = args.repo
    if args.action == "status":
        return status(repo, p)
    if args.action in ("run", "repair"):
        if not args.approve_review or (flow["host_gemini"] and not args.host_gemini):
            raise Blocked("confirm candidate review and any host Gemini access")
    with exclusive(repo, p):
        if args.action in ("repair-preview", "repair"):
            request = repair_request(p, status(repo, p), args)
            if args.action == "repair-preview":
                return request
            if args.correction != request["correction"]:
                raise Blocked("correction changed, preview again")
            with phase(repo, p, "retry") as observer:
                dev.run(repo, p, request["request"]["sha256"], dev.live_client, dev.live_capacity,
                        args.job, args.to, args.note, observer=observer)
        if args.action == "apply":
            saved = status(repo, p)
            if not saved["ready"] or args.approve != saved.get("bundle"):
                raise Blocked("require a verified, clear and explicitly approved bundle")
            with phase(repo, p, "apply"):
                return dev.apply(repo, p, args.approve)
        return cycle(repo, flow, args.host_gemini, args.accept_research, args.resume_interrupted)


def parse(argv=None):
    parser = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--goal")
    source.add_argument("--plan")
    parser.add_argument("--target", action="append")
    parser.add_argument("--project", action="store_true", help="Enforce project dependencies")
    parser.add_argument("--container-temp", action="store_true", help="Use inherited scratch ACL for tempfile in isolation")
    parser.add_argument("--fixture", action="append", default=[], help="Pinned local Python test data")
    parser.add_argument("--verify-package", choices=["ai_jury"], help="Include pinned ai-jury sources in isolation")
    parser.add_argument("--batch-size", type=int, choices=range(1, 5))
    parser.add_argument("--share-interfaces", action="store_true", help="Forward bounded verified interface metadata")
    parser.add_argument("--after", action="append", default=[], metavar="CHILD=PARENT")
    parser.add_argument("--test", action="append")
    parser.add_argument("--new-test", action="store_true", help="Add tests for existing implementation files")
    parser.add_argument("--support", action="append", default=[])
    parser.add_argument("--new", action="store_true", help="Create both implementation and test files")
    parser.add_argument("--kind", choices=("auto", *routing.KINDS), default="auto")
    parser.add_argument("--allow", action="append", required=True)
    parser.add_argument("--preset")
    parser.add_argument("--trio", action="store_true")
    parser.add_argument("--retries", choices=(0, 1, 2), type=int, default=1)
    parser.add_argument("--question")
    parser.add_argument("--url")
    parser.add_argument("--research-seat", choices=tuple(research.MODELS), action="append")
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("preview")
    for name in ("run", "status", "apply", "repair-preview", "repair"):
        action = actions.add_parser(name, allow_abbrev=False)
        action.add_argument("--sha256", required=True)
        if name in ("repair-preview", "repair"):
            for field in ("job", "to", "note", "bundle"):
                action.add_argument("--"+field, required=True)
        if name == "repair":
            action.add_argument("--correction", required=True)
        if name in ("run", "repair"):
            action.add_argument("--host-gemini", action="store_true")
            action.add_argument("--approve-review", action="store_true")
            action.add_argument("--accept-research")
            action.add_argument("--resume-interrupted", action="store_true")
        elif name == "apply":
            action.add_argument("--approve", required=True)
    args = parser.parse_args(argv)
    args.repo = args.repo.resolve()
    return args


def main(argv=None):
    args = parse(argv)
    try:
        flow = plan(args, mc.read_book())
        result = execute(args, flow)
    except Exception as exc:
        result = dict(status="blocked", reason=str(exc) if isinstance(exc, Blocked) else type(exc).__name__, exit_code=2)
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    return result.get("exit_code", 0)


if __name__ == "__main__":
    sys.exit(main())
