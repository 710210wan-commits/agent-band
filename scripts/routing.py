"""D5.4: declarative, per-model preferences. Never infer authorization from a preference."""
from statistics import median

KINDS = ("general", "feature", "fix", "refactor", "ui")
STACKS = ("python", "typescript", "javascript", "csharp")
RESEARCH = ("search", "read", "challenge", "synthesis")
TAGS = ("impl", "test", *KINDS[1:], *STACKS, *RESEARCH)
TITLES = dict(impl="代码实现", test="编写测试", feature="新功能", fix="修复缺陷", refactor="重构", ui="界面开发")
TITLES.update(python="Python", typescript="TypeScript", javascript="JavaScript", csharp="C#")
ORIGINS = ("unknown", "openai", "kimi", "google", "anthropic", "deepseek", "qwen", "other")
BILLING = ("unknown", "subscription", "metered", "local")
SOURCES = {"kimi": "kimi", "gemini": "google", "codex": "openai",
           "deepseek": "deepseek", "qwen": "qwen"}
ROLES = ("impl", "test")


def key(worker, model):
    return worker + ":" + model


def default(worker, providers):
    kind = providers.get(worker, {}).get("kind", worker)
    origin = SOURCES.get(kind, "unknown")
    return dict(origin=origin, billing="unknown", reserve=0, strengths=[], avoid=[],
                auto=list(ROLES) if worker in ("kimi", "gemini") else [])


def validate(profile, base):
    if (not isinstance(profile, dict) or profile.keys() != base.keys()
            or profile["origin"] not in ORIGINS or profile["billing"] not in BILLING
            or (base["origin"] != "unknown" and profile["origin"] != base["origin"])
            or type(profile["reserve"]) is not int or not 0 <= profile["reserve"] <= 100):
        raise ValueError("invalid profile")
    for field in ("strengths", "avoid", "auto"):
        items = profile[field]
        if (not isinstance(items, list) or any(v not in (ROLES if field == "auto" else TAGS) for v in items)
                or len(items) != len(set(items))):
            raise ValueError("invalid profile tags")
    if set(profile["strengths"]) & set(profile["avoid"]):
        raise ValueError("conflicting profile")
    return profile


def active(profiles, models, providers):
    return {w: profiles.get(key(w, m), default(w, providers)) for w, m in models.items()}


def independence(choices, profiles, panel):
    reviewers = {"codex": "openai", "kimi": "kimi"}
    if panel == "trio":
        reviewers["gemini"] = "google"
    result = {}
    for item in choices:
        worker = item["worker"]
        if worker:
            source = profiles[worker]["origin"]
            result[worker] = dict(origin=source, same_origin=[r for r, origin in reviewers.items() if source == origin],
                                  known=source not in ("other", "unknown"))
    return result


def exclude(profile, role, kind, language=None):
    if role not in profile["auto"]:
        return "未启用该角色的自动分配"
    if language in profile["avoid"]:
        return "档案设置回避 " + TITLES[language]
    if role in profile["avoid"] or kind in profile["avoid"]:
        return "档案设置回避此类任务"
    return ""


def prepare(payload, roles, profiles, kind):
    """Freeze every eligible recipient before hashing, including those allowed on retry."""
    if kind not in KINDS:
        raise ValueError("unknown task kind")
    rules = dict(kind=kind, profiles=profiles, excluded={})
    language = payload.get("language", "python")
    if language and any(language in p["strengths"] or language in p["avoid"] for p in profiles.values()):
        rules["language"] = language
    for job in payload["jobs"]:
        role = job["id"].rsplit(".", 1)[-1]
        owner = roles[role]
        if owner != "auto":
            job["workers"] = [owner] if owner in profiles else []
            continue
        order = ["kimi", "gemini"] if role == "impl" else ["gemini", "kimi"]
        pool = []
        rejected = {}
        for w in order + sorted(set(profiles) - set(order)):
            if w not in profiles:
                continue
            reason = exclude(profiles[w], role, kind, language)
            if reason:
                rejected[w] = reason
            else:
                pool.append(w)
        rules["excluded"][role] = rejected
        job["workers"] = pool
    payload["routing"] = rules
    return rules


def history_costs(history, pool, role):
    # Candidate generation only, not test quality. Avoid comparing a mature seat with a cold one.
    samples = {w: [r for r in history if r["worker"] == w and r["attempt"] == 1
                   and r["id"].endswith("." + role)] for w in pool}
    if len(pool) < 2 or any(len(rows) < 3 for rows in samples.values()):
        return {}
    result = {}
    for w, rows in samples.items():
        good = [r["elapsed_ms"] for r in rows if r["status"] == "ok"]
        result[w] = int(max(1, median(good)) * len(rows) / len(good)) if good else 10**9
    return result


def decide(jobs, strategy, roles, rules, capacity, history=()):
    """Return decisions, without sending requests or mutating the approved plan."""
    load = dict.fromkeys(rules["profiles"], 0)
    decisions = []
    for job in jobs:
        role = job["id"].rsplit(".", 1)[-1]
        manual = roles[role] != "auto"
        reasons = dict(rules["excluded"].get(role, {}))
        if manual and not job["workers"]:
            reasons[roles[role]] = "手动指定席未获授权"
        pool = []
        for w in job["workers"]:
            pct = capacity.get(w)
            profile = rules["profiles"][w]
            if pct == "unavailable":
                reasons[w] = "通道不可用"
            elif pct == 0:
                reasons[w] = "额度已用尽"
            elif not manual and profile["reserve"] and (pct is None or pct <= profile["reserve"]):
                reasons[w] = "额度未知，无法确认保留量" if pct is None else "已达到保留量"
            else:
                pool.append(w)
        costs = history_costs(history, pool, role)
        ranked = {}
        notes = {}
        for w in pool:
            p = rules["profiles"][w]
            pct = capacity.get(w)
            matched = [t for t in (role, rules["kind"], rules.get("language")) if t in p["strengths"]]
            low = pct is not None and pct < 20
            # A paid seat competes on capability first, not on a guessed price per token.
            ranked[w] = (low, -len(matched), p["billing"] == "metered", load[w],
                         costs.get(w, 0), pct is None)
            notes[w] = (["手动指定"] if manual else []) + [
                "额度未知" if pct is None else ("额度偏低" if low else "额度充足")]
            if matched:
                notes[w].append("擅长 " + " / ".join(TITLES[t] for t in matched))
            if p["billing"] == "metered":
                notes[w].append("按量付费")
            if w in costs:
                notes[w].append("参考同角色首试生成耗时与成功比例")
        prior = decisions[0]["worker"] if decisions else None
        best = min(pool, key=ranked.get, default=None)
        reuse = strategy == "single" and prior in pool and ranked[prior][:3] == ranked[best][:3]
        choice = prior if reuse else best
        if choice:
            load[choice] += 1
            if reuse:
                notes[choice].append("小任务复用同席")
            for w in pool:
                if w == choice:
                    continue
                labels = ("额度偏低", "匹配特长较少", "按量付费优先级较低", "已分配更多任务",
                          "同角色历史生成成本较高", "额度未知")
                reasons[w] = "小任务复用同席" if reuse and ranked[w][:3] == ranked[choice][:3] else next(
                    (labels[i] for i, (a, b) in enumerate(zip(ranked[choice], ranked[w])) if a != b),
                    "同分，按角色默认顺序")
        decisions.append(dict(id=job["id"], worker=choice, reasons=notes.get(choice, []), excluded=reasons))
    return decisions


def recommend(roles, profiles, kind, size, purpose, capacity, language=None, history=()):
    """Advice for the host. No repository, prompt, model inference or approval required."""
    if (size not in ("tiny", "normal", "large") or purpose not in ("build", "opinion", "review")
            or kind not in KINDS or language not in (None, *STACKS)):
        raise ValueError("invalid recommendation")
    if purpose == "review":
        return dict(mode="review", reason="沿用已配置的独立审查流程", panel=roles["panel"], decisions=[])
    if purpose == "opinion":
        return dict(mode="consult", reason="只征求独立意见，不派发写入任务",
                    architect=roles["architect"], decisions=[])
    if size == "tiny" and all(roles[k] == "auto" for k in ROLES):
        return dict(mode="self", reason="改动很小，建议宿主直接完成", decisions=[])
    payload = dict(language=language, jobs=[{"id": "sample." + role} for role in ROLES])
    rules = prepare(payload, roles, profiles, kind)
    decisions = decide(payload["jobs"], "single" if size == "tiny" else "parallel", roles, rules, capacity, history)
    seats = {r["worker"] for r in decisions}
    if None in seats:
        return dict(mode="blocked", reason="缺少符合档案、额度及授权的席位，请在原会话确认", decisions=decisions)
    if len(seats) == 1:
        return dict(mode="single", reason="实现与测试由同一席串行完成", decisions=decisions)
    reason = "先按模块拆分，分批并行实现与测试" if size == "large" else "实现与测试分别派单，文件独立时可并行"
    return dict(mode="parallel", reason=reason, decisions=decisions)
