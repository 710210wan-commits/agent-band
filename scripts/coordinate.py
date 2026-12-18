"""Common host entry for recommendations, bound previews and explicit dispatch."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path
import re
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import activity, develop, investigate, model_choices as mc, quota, research, review, routing
from scripts import research_policy as rp
from scripts.snapshot import Blocked, capture

INTENTS = ("self", "build", "opinion", "research", "review")
PATTERNS = {
    "review": r"代码审查|审查|审代码|审阅|双审|三审|\breview\b|\bgit diff\b",
    "research": r"调研|查资料|搜索|检索|核对原文|查证|联网|\b(research|search)\b",
    "opinion": r"征求|第二意见|只给方案|架构建议|\b(opinion|consult)\b",
    "build": r"实现|重构|开发|修复|新增|添加|写代码|补测试|\b(build|fix|implement|refactor)\b",
}


def classify(task, intent="auto", size="auto", kind="auto"):
    if intent == "auto":
        matches = [name for name, pattern in PATTERNS.items() if re.search(pattern, task, re.I)]
        if len(matches) > 1:
            raise Blocked("多种意图，请按阶段指定 --intent，分别预览")
        intent = matches[0] if matches else "self"
    if size == "auto":
        size = ("large" if re.search("跨模块|全量|大规模|多模块|深度", task) else
                "tiny" if re.search("错别字|拼写|单行|微调|typo", task, re.I) else "normal")
    if kind == "auto":
        cases = [("fix", "修复|缺陷|bug|fix"), ("refactor", "重构|refactor"),
                 ("ui", "界面|布局|前端|\\bui\\b"), ("feature", "实现|新增|添加|feature")]
        kind = next((name for name, pattern in cases if re.search(pattern, task, re.I)), "general")
    return intent, size, kind


def capacity(workers):
    result = develop.live_capacity(set(workers) - {"codex"})
    if "codex" in workers:
        from scripts.clients import codex
        try:
            codex()
            windows = quota.sample(quota.read_codex, quota.codex_windows)["windows"]
            result["codex"] = min((w["remaining_pct"] for w in windows if w["remaining_pct"] is not None),
                                  default=None)
        except (RuntimeError, ValueError, OSError):
            result["codex"] = "unavailable"
    return result


def history(repo, models, language):
    if not language:
        return []
    folder = repo / ".local" / "band"
    try:
        for d in (folder.parent, folder):
            develop._plain(d, True)
        return list(develop.recent_attempts(folder, models, language))
    except (OSError, ValueError):
        return []


def research_plan(book, pools, question, urls, size, levels, samples):
    picker = rp.Picker(book, levels, samples)
    if size == "tiny" and len(urls) <= 1:
        role = "read" if urls else "search"
        order = ["gemini", "codex", "kimi"] if urls else ["kimi", "codex", "gemini"]
        worker, _ = picker(role, pools[role], order, None, dict.fromkeys(pools[role], 0))
        plan = research.plan(question, [worker], urls[0] if urls else None)
    else:
        plan = investigate.plan(question, pools["search"], pools["read"], urls, picker=picker)
    return plan, list(picker.decisions), picker


def prepare(args, book, *, inline=None):
    intent, size, kind = classify(args.task, args.intent, args.size, args.kind)
    if (args.question or args.url or args.gui_research) and intent != "research":
        raise Blocked("公开问题和网址仅用于明确的调研任务")
    if args.plan and intent not in ("build", "opinion"):
        raise Blocked("任务书只能用于开发或架构咨询")
    if intent != "review" and (args.trio or args.base or args.scope != "staged" or args.mock):
        raise Blocked("审查选项仅用于 Git 审查")
    if args.mock and args.check_quota:
        raise Blocked("模拟审查无需查询账户")
    if args.preset and intent not in ("build", "opinion"):
        raise Blocked("开发预设只适用于开发和咨询")
    info = dict(intent=intent, size=size, kind=kind, mode="self", quota={}, workers=[], decisions=[],
                reason="宿主直接处理", host_gemini=False)
    if intent == "self":
        return info, None
    allowed = set(args.allow or [])
    preview = args.action != "recommend"
    picker = None

    def sample(workers):
        info["quota"] = capacity(workers) if args.check_quota else {}
        return info["quota"]

    if intent == "research":
        if not allowed <= research.MODELS.keys():
            raise Blocked("调研仅支持已验证的内置席位")
        pools = book.get("research", mc.RESEARCH)
        if allowed:
            pools = ({k: sorted(allowed.intersection(v)) for k, v in pools.items()} if args.gui_research
                     else dict(search=sorted(allowed), read=sorted(allowed)))
        if preview and not args.question:
            raise Blocked("公开问题须另填 --question，不自动发送本地任务说明")
        q = args.question or "offline sample"
        pool = set(pools["read"] if args.url else pools["search"])
        if args.url and (size != "tiny" or len(args.url) > 1):
            pool.update(pools["search"])
        p, decisions, picker = research_plan(book, pools, q, args.url, size, sample(pool), rp.samples())
        info.update(mode=p["mode"], reason="按调研角色、档案、额度、负载和历史分配",
                    decisions=decisions, workers=sorted({j["worker"] for j in p["jobs"]}),
                    calls=len(p["jobs"]), host_gemini=p["host_gemini"])
        if preview:
            info["plan"] = p
    elif intent == "review":
        seats = ["codex", "kimi"] + (["gemini"] if args.trio else [])
        if allowed and not set(seats) <= allowed:
            raise Blocked("指定名单不满足完整审查组合")
        levels = sample(seats)
        for w in seats:
            if levels.get(w) in (0, "unavailable"):
                raise Blocked(w+" 审查席不可用，未缩减组合")
        info.update(mode="review", panel="trio" if args.trio else "dual", depth="deep" if size == "large" else "normal",
                    workers=seats, host_gemini=args.trio and not args.mock, mock=args.mock,
                    models={w: research.MODELS[w] for w in seats}, reason="独立 Git 差异审查，固定组合")
        if preview:
            snap = capture(args.repo, args.scope, args.base)
            info["plan"] = snap.summary()
            if not snap.diff:
                info.update(mode="empty", workers=[], host_gemini=False, reason="所选差异为空")
    else:
        if args.preset and args.preset not in mc.teams(book):
            raise Blocked("未知预设")
        team = mc.select(book, args.preset)
        roles = team["roles"]
        info.update(preset=args.preset or book["active"], roles=roles, language=args.language)
        records = book.get("providers", {})
        allowed = allowed or {"kimi"}
        if not allowed <= mc.MODELS.keys() | records.keys():
            raise Blocked("开发席仅支持 Kimi、Gemini 或已配置的外接模型")
        models = {w: team["models"][w] if w in mc.MODELS else records[w]["model"] for w in sorted(allowed)}
        policy = routing.active(book.get("profiles", {}), models, records)
        info.update(models=models)
        if intent == "opinion":
            owner = roles["architect"]
            if owner in ("codex", "manual"):
                info["reason"] = "沿用预设，由宿主提供架构意见"
                return info, None
            if owner not in allowed or sample([owner]).get(owner) in (0, "unavailable"):
                raise Blocked("架构席未获授权或不可用")
            info.update(mode="consult", reason="仅发送架构问题", workers=[owner], host_gemini=owner == "gemini")
        else:
            if size == "tiny" and all(roles[k] == "auto" for k in routing.ROLES):
                info["reason"] = "微小改动，宿主直接处理"
                return info, None
            levels = sample(allowed)
            rows = history(args.repo, models, args.language)
            info.update(routing.recommend(roles, policy, kind, size, "build", levels, args.language, rows))
            info["workers"] = sorted({d["worker"] for d in info["decisions"] if d["worker"]})
            info["independence"] = routing.independence(info["decisions"], policy, roles["panel"])
        if preview:
            p = develop.preview(args.repo, args.plan or develop.REQUEST, allowed, **team, connections=records,
                                profiles=book.get("profiles", {}), smart=True, kind=kind, inline=inline)
            if args.language and args.language != p.get("language", "python"):
                raise Blocked("任务书与指定语言不符")
            info["plan"] = p
            if intent == "build":
                lang = p.get("language", "python")
                rows = history(args.repo, models, lang) if p["version"] == 2 else []
                decisions = routing.decide(p["jobs"], p.get("strategy"), roles, p["routing"], levels, rows)
                workers = sorted({w for j in p["jobs"] for w in j["workers"]})
                selected = {d["worker"] for d in decisions}
                mode = "blocked" if None in selected else "single" if len(selected) == 1 else "parallel"
                info.update(decisions=decisions, mode=mode, workers=workers, language=lang,
                            reason="按实际文件与获准候选推演，执行时复核通道及额度",
                            independence=routing.independence(decisions, policy, roles["panel"]),
                            host_gemini="gemini" in workers)
    if preview and info["mode"] not in ("self", "empty", "blocked"):
        info["sha256"] = develop.digest(dict(intent=intent, size=size, kind=kind, plan=info["plan"]["sha256"],
                                             workers=info["workers"], mock=args.mock, checked=args.check_quota,
                                             scope=args.scope, base=args.base, head=info["plan"].get("head"),
                                             baseline=info["plan"].get("baseline"), trio=args.trio,
                                             repo=str(args.repo.resolve()) if intent != "research" else None))
    return info, picker


def run(args, info, picker):
    if not info.get("sha256") or args.sha256 != info["sha256"]:
        raise Blocked("计划已变或不可执行，请重新预览")
    if not args.mock and (not args.check_quota or not set(info["workers"]) <= set(args.allow or [])):
        raise Blocked("正式执行须显式指定 --allow，并用 --check-quota 预览和执行")
    if info["host_gemini"] and not args.host_gemini:
        raise Blocked("需要显式 --host-gemini")
    p, intent = info["plan"], info["intent"]
    if intent == "research":
        if p["mode"] == "investigate":
            report = investigate.execute(p, p["sha256"], args.host_gemini, picker=picker)
        else:
            try:
                report = research.execute(p, p["sha256"], args.host_gemini)
            except (OSError, TimeoutError) as exc:
                raise Blocked("本机读取公开原文失败，未切换读取服务 "+type(exc).__name__) from None
            for row in report["reports"]:
                row["role"] = p["mode"]
        rp.remember(report["reports"])
        return report
    stage = {"review": "diff", "opinion": "design", "build": "run"}[intent]
    observer = activity.Stage(stage, args.repo, mock=args.mock, panel=info.get("panel", ""))
    code = 2
    try:
        if intent == "review":
            snap = capture(args.repo, args.scope, args.base)
            if snap.summary() != p:
                raise Blocked("审查快照已变")
            panel = ("mock-trio" if args.trio else "mock") if args.mock else info["panel"]
            result = review.run_review(snap, info["depth"], panel)
            if capture(args.repo, args.scope, args.base).summary() != p:
                result.fail("snapshot_changed")
            report = asdict(result)
        elif intent == "opinion":
            report = develop.consult(args.repo, p, p["sha256"], args.host_gemini)
        else:
            observer.bind(p)
            report = develop.run(args.repo, p, p["sha256"], develop.live_client, develop.live_capacity,
                                 observer=observer)
        code = report.get("exit_code", 3 if report.get("status") == "incomplete" else 0)
        return report
    finally:
        observer.finish(code)


def parse(argv=None):
    cli = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    cli.add_argument("--repo", type=Path, default=Path.cwd())
    cli.add_argument("--task", default="", help="Local classification hint only. Never used as a prompt")
    cli.add_argument("--intent", choices=("auto", *INTENTS), default="auto")
    cli.add_argument("--size", choices=("auto", "tiny", "normal", "large"), default="auto")
    cli.add_argument("--kind", choices=("auto", *routing.KINDS), default="auto")
    cli.add_argument("--language", choices=routing.STACKS)
    cli.add_argument("--allow", action="append")
    cli.add_argument("--check-quota", action="store_true")
    cli.add_argument("--preset")
    cli.add_argument("--plan")
    cli.add_argument("--question")
    cli.add_argument("--gui-research", action="store_true", help="Intersect saved research pools with --allow")
    cli.add_argument("--url", action="append", default=[])
    cli.add_argument("--scope", choices=("staged", "working", "branch"), default="staged")
    cli.add_argument("--base")
    cli.add_argument("--trio", action="store_true")
    cli.add_argument("--mock", action="store_true")
    sub = cli.add_subparsers(dest="action", required=True)
    sub.add_parser("recommend")
    sub.add_parser("preview")
    live = sub.add_parser("run", allow_abbrev=False)
    live.add_argument("--sha256", required=True)
    live.add_argument("--host-gemini", action="store_true")
    args = cli.parse_args(argv)
    args.repo = args.repo.resolve()
    return args


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["project"]:
        from scripts import planner
        return planner.main(argv[1:])
    if argv[:1] == ["workflow"]:
        from scripts import workflow
        return workflow.main(argv[1:])
    args = parse(argv)
    try:
        info, picker = prepare(args, mc.read_book())
        if args.action == "run":
            report = run(args, info, picker)
            info = dict(intent=info["intent"], mode=info["mode"], sha256=info["sha256"], result=report,
                        exit_code=report.get("exit_code", 3 if report.get("status") == "incomplete" else 0))
    except Exception as exc:
        info = dict(mode="blocked", reason=str(exc) if isinstance(exc, Blocked) else type(exc).__name__, exit_code=2)
    print(json.dumps(info, ensure_ascii=False, indent=2, allow_nan=False))
    return info.get("exit_code", 2 if info["mode"] == "blocked" else 0)


if __name__ == "__main__":
    sys.exit(main())
