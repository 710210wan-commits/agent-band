"""Local impact analysis and dependency planning. Never import code from the target."""
import argparse
import ast
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path, PurePosixPath
import posixpath
import re

from scripts import edits, languages
from scripts.develop import digest
from scripts.orchestrator import check_file, clean_head, tree_modes
from scripts.snapshot import Blocked, _git


def python_refs(text):
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level <= 1:
            base = ("scripts." if node.level else "") + (node.module or "")
            names = [base, *(base.rstrip(".") + "." + a.name for a in node.names)]
        else:
            continue
        for name in names:
            if name.startswith("scripts."):
                yield name.replace(".", "/") + ".py"


JS_IMPORT = re.compile(
    r"""(?:\bfrom\s*|\bimport\s*(?:\(\s*)?|\brequire\s*\(\s*)["'](\.\.?/[^"'\r\n]+)["']""")


def js_refs(path, text, files):
    for spec in JS_IMPORT.findall(text):
        base = posixpath.normpath(posixpath.join(posixpath.dirname(path), spec))
        candidates = [base]
        if base.endswith((".js", ".mjs", ".cjs")):
            candidates.append(base[:-2] + "ts")
        for stem in (base, base + "/index"):
            candidates.extend(stem + "." + ext for ext in ("ts", "js", "mts", "mjs", "cts", "cjs"))
        for name in candidates:
            if name in files:
                yield name
                break


CS_TYPE = re.compile(r"\b(?:class|interface|struct|enum|record)\s+([A-Za-z_]\w*)")


def references(files):
    types = defaultdict(set)
    for path, text in files.items():
        if path.endswith(".cs"):
            for name in CS_TYPE.findall(text):
                types[name].add(path)
    graph, errors = {}, []
    for path, text in files.items():
        try:
            if path.endswith(".py"):
                refs = set(python_refs(text))
            elif path.endswith(".cs"):
                refs = {p for token in set(re.findall(r"\b\w+\b", text))
                        for p in types.get(token, ()) if len(types[token]) == 1}
            else:
                refs = set(js_refs(path, text, files))
            graph[path] = (refs & files.keys()) - {path}
        except (SyntaxError, RecursionError, ValueError):
            errors.append(path)
    return graph, errors


def scan(repo, head):
    modes = tree_modes(repo, head)
    files, skipped = {}, Counter()
    total = 0
    for line in _git(repo, "ls-tree", "-rlz", head).split(b"\0"):
        if not line:
            continue
        meta, raw = line.split(b"\t", 1)
        mode, _, oid, size = meta.split()
        path = raw.decode("utf8")
        if path.rsplit(".", 1)[-1] not in languages.EXT:
            continue
        try:
            languages.language(path)
            if mode not in (b"100644", b"100755") or int(size) > 131072:
                skipped["unsupported"] += 1
                continue
            if len(files) >= 800 or total + int(size) > 12 * 1024 * 1024:
                skipped["budget"] += 1
                continue
            check_file(repo, path, modes, reading=True)
            # Bound reads and compare with Git, including Windows CRLF checkouts.
            with (repo / path).open("rb") as f:
                data = f.read(int(size)*2 + 1)
            if len(data) != int(size):
                data = data.replace(b"\r\n", b"\n")
            obj = b"blob " + size + b"\0" + data
            h = hashlib.sha1 if len(oid) == 40 else hashlib.sha256
            if h(obj).hexdigest().encode() != oid:
                skipped["checkout"] += 1
                continue
            text = data.decode("utf-8-sig")
            if "\0" in text:
                raise ValueError
            total += int(size)
            files[path] = text
        except (OSError, ValueError):
            skipped["unsupported"] += 1
    graph, errors = references(files)
    if errors:
        skipped["parse"] += len(errors)
    return files, graph, dict(skipped)


TOPICS = {
    "额度": "quota", "调度": "dispatch coordinate", "派单": "routing dispatch", "路由": "routing",
    "看板": "dashboard", "监视": "monitor activity", "进度": "activity", "审查": "review",
    "调研": "research investigate", "检索": "research", "代理": "proxy", "验证": "verify",
    "重派": "retry", "闭环": "workflow", "模型": "model", "接入": "providers onboarding",
    "规划": "planner", "隔离": "isolation isolated", "快照": "snapshot", "语言": "languages",
}


def rank(goal, files):
    words = set(re.findall(r"[a-z][a-z0-9_]{2,}", goal.lower())) - {
        "add", "for", "the", "and", "with", "from", "test", "tests", "scripts", "src", "fix"}
    for topic, keywords in TOPICS.items():
        if topic in goal:
            words.update(keywords.split())
    scores = []
    for path, text in files.items():
        if languages.role(path) == "test":
            continue
        stem = PurePosixPath(path).stem.lower()
        symbols = set(re.findall(r"\b(?:def|function|class|interface|const|enum)\s+(\w+)", text.lower()))
        matched = words & ({stem, *stem.split("_")} | symbols)
        if matched:
            score = sum(10 if w == stem else 5 if w in stem.split("_") else 1 for w in matched)
            scores.append(dict(path=path, score=score, matches=sorted(matched)))
    return sorted(scores, key=lambda row: (-row["score"], row["path"]))


def closure(graph, starts, stop=()):
    found, pending = set(), list(starts)
    while pending:
        node = pending.pop()
        if node not in found:
            found.add(node)
            if node not in stop:
                pending.extend(graph.get(node, ()))
    return found


def layers(edges):
    remaining = set(edges)
    batches = []
    while remaining:
        ready = sorted(p for p in remaining if not remaining.intersection(edges[p]))
        if not ready:
            break
        batches.append(ready)
        remaining.difference_update(ready)
    cycles = []
    while remaining:
        node = min(remaining)
        group = sorted(n for n in closure(edges, [node]) if node in closure(edges, edges[n]))
        if group:
            cycles.append(group)
        remaining -= {node, *group}
    return batches, cycles


def dependencies(graph, targets, after):
    scope = set(targets)
    if len(scope) != len(targets) or len(scope) > 32:
        raise Blocked("select at most 32 distinct project modules")
    edges = {p: (closure(graph, graph.get(p, ()), scope) & scope) - {p} for p in targets}
    for value in after:
        child, _, parent = value.partition("=")
        if child not in scope or parent not in scope or child == parent:
            raise Blocked("--after expects two selected modules: dependent=prerequisite")
        edges[child].add(parent)
    batches, cycles = layers(edges)
    return dict(depends={p: sorted(v) for p, v in edges.items()}, batches=batches, cycles=cycles)


def analyze(repo, goal, targets, after):
    edits.safe(goal, 3000)
    head = clean_head(repo)
    files, graph, skipped = scan(repo, head)
    matches = rank(goal, files)
    named = list(dict.fromkeys(re.findall(
        r"(?<![a-zA-Z0-9_./\\-])(?:[a-zA-Z0-9_.-]+/)+[a-zA-Z0-9_.-]+\.(?:py|[cm]?[jt]s|cs)(?![a-zA-Z0-9_/-])",
        goal)))
    selected = targets or named or [m["path"] for m in matches[:4] if m["score"] >= 5]
    if not selected and matches and not targets:
        selected = [matches[0]["path"]]
    if any(p not in graph or languages.role(p) != "impl" for p in selected):
        raise Blocked("target is not an indexed implementation")
    dag = dependencies(graph, selected, after)
    reverse = defaultdict(set)
    for path, refs in graph.items():
        for ref in refs:
            reverse[ref].add(path)
    impacts = closure(reverse, selected) - set(selected)
    checks = sorted(p for p in impacts if languages.role(p) == "test")
    tasks = []
    for path in selected:
        conventional = languages.test_path(path)
        direct = sorted(p for p in reverse[path] if p in checks)
        test = conventional if conventional in files or len(direct) != 1 else direct[0]
        tasks.append(dict(target=path, language=languages.language(path), test=test,
                          new_test=test not in files, imports=sorted(graph[path]), direct_tests=direct))
    assessment = assess(tasks, graph, files, skipped, dag["cycles"], after)
    first = []
    if assessment["blockers"] and len(tasks) > 1 and not dag["cycles"]:
        for task in tasks:
            if not dag["depends"][task["target"]]:
                first.append(dict(target=task["target"], **assess([task], graph, files, skipped, [], [])))
    info = dict(head=head, goal_hash=digest(goal), indexed=len(graph), skipped=skipped,
                candidates=matches[:12], tasks=tasks, **dag, affected_tests=checks,
                affected_modules=sorted(impacts - set(checks)), first_steps=first, **assessment)
    return dict(info, sha256=digest(info), status="needs_scope" if assessment["blockers"] else "suggested")


def assess(tasks, graph, files, skipped, cycles, after):
    scope = [p for task in tasks for p in (task["target"], task["test"])]
    support = sorted(closure(graph, scope) - set(scope))
    problems = []
    if not tasks:
        problems.append("no_match")
    if cycles:
        problems.append("cycle")
    if len(tasks) > 4 or len({t["language"] for t in tasks}) > 1:
        problems.append("split_batches")
    if len(tasks) > 1 and any(t["language"] == "csharp" for t in tasks):
        problems.append("single_csharp_entry")
    if len(set(scope)) != len(scope) or len({t["new_test"] for t in tasks}) > 1:
        problems.append("custom_test_plan")
    if any(p in files and p not in graph for p in scope + support):
        problems.append("unparsed_dependency")
    if "budget" in skipped:
        problems.append("incomplete_index")
    if sum(len(files.get(p, "").encode()) for p in scope + support) > edits.MAX_DIFF:
        problems.append("source_budget")
    if len(support) > 16:
        problems.append("support_limit")
    oversized = [p for p in scope + support
                 if len(files.get(p, "").encode()) > (32768 if p.endswith(".py") else 65536)]
    if oversized:
        problems.append("oversized_source")
    if tasks and any(languages.language(p) != tasks[0]["language"] for p in support):
        problems.append("mixed_support")

    def arguments():
        options = ["--project"]
        for task in tasks:
            options.extend(["--target", task["target"], "--test", task["test"]])
        if tasks[0]["new_test"]:
            options.append("--new-test")
        for value in after:
            options.extend(["--after", value])
        for path in support:
            options.extend(["--support", path])
        return options

    batch_blocks = [s for s in problems if s not in {"source_budget", "oversized_source", "support_limit",
                                                       "split_batches"}]
    if len(tasks) > 8 or len({t["language"] for t in tasks}) > 1:
        batch_blocks.append("split_batches")
    if any(path in scope for path in oversized):
        batch_blocks.append("oversized_target")
    if len(support) > 64 or sum(len(files.get(p, "").encode()) for p in scope + support) > 16 * edits.MAX_DIFF:
        batch_blocks.append("batch_budget")
    # The host must opt into forwarding generated interface metadata separately.
    batched = [] if batch_blocks else arguments() + ["--batch-size", "2"]
    if batched and any(p.endswith(".py") and re.search(r"(?m)^\s*(?:from|import)\s+ai_jury\b", files.get(p, ""))
                       for p in scope + support):
        batched.extend(["--verify-package", "ai_jury"])
    return dict(oversized=oversized, workflow_options=[] if problems else arguments(),
                batch_options=batched, batch_blockers=batch_blocks, suggested_support=support, blockers=problems)


def bind(repo, plan, after):
    """Turn module edges into dependencies of both jobs of each approved pair."""
    jobs = plan["jobs"]
    pairs = {job["path"]: jobs[i:i+2] for i, job in enumerate(jobs) if i % 2 == 0}
    _, graph, skipped = scan(repo, plan["head"])
    if "budget" in skipped:
        raise Blocked("project index exceeded scan budget")
    if any("before" in job and job["path"] not in graph for job in jobs):
        raise Blocked("cannot analyze a selected file")
    dag = dependencies(graph, list(pairs), after)
    if dag["cycles"]:
        raise Blocked("cyclic module dependencies: split or refactor before dispatch")
    for module, group in pairs.items():
        for job in group:
            job["depends"] = [parent["id"] for path in dag["depends"][module] for parent in pairs[path]]
    plan["project"] = dict(**dag, indexed=len(graph), skipped=skipped)


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--goal", required=True)
    parser.add_argument("--target", action="append")
    parser.add_argument("--after", action="append", default=[])
    args = parser.parse_args(argv)
    try:
        result = analyze(args.repo.resolve(), args.goal, args.target, args.after)
    except (ValueError, OSError) as exc:
        result = dict(status="blocked", reason=str(exc) if isinstance(exc, Blocked) else type(exc).__name__)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 2 if result["status"] == "blocked" else 0
