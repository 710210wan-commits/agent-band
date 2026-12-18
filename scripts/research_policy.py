"""Assignment of research roles. Only fixed, known adapters can participate."""
import json
import os
import stat
import tempfile
from pathlib import Path

from scripts import activity, research, routing
from scripts.snapshot import Blocked

STATS = activity.ROOT / "research-history.json"


def samples(path=STATS):
    try:
        activity.directory(path.parent)
        meta = path.lstat()
        if (not path.is_file() or path.is_symlink() or meta.st_nlink != 1 or meta.st_size > 65536
                or meta.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            return []
        rows = json.loads(path.read_bytes())
        return [r for r in rows[-120:] if isinstance(r, dict)
                and set(r) == {"worker", "model", "role", "status", "elapsed_ms"}
                and r["worker"] in research.MODELS and research.MODELS[r["worker"]] == r["model"]
                and r["role"] in routing.RESEARCH and r["status"] in ("ok", "failed", "timeout")
                and type(r["elapsed_ms"]) is int and 0 <= r["elapsed_ms"] <= 600000]
    except (OSError, ValueError, TypeError, RecursionError):
        return []


def remember(reports, path=STATS):
    """Best-effort measurements, no question, provider response, URL or project identifier."""
    rows = [dict(worker=r["worker"], model=r["model"], role=r["role"], status=r["status"],
                 elapsed_ms=round(1000*r["seconds"])) for r in reports if r.get("error") != "no usable evidence"]
    try:
        activity.directory(path.parent, True)
        with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
            tmp = Path(f.name)
            json.dump((samples(path) + rows)[-120:], f)
        try:
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
    except OSError:
        pass


def unavailable(profile, pct):
    if pct == "unavailable":
        return "通道不可用"
    if pct == 0:
        return "额度已用尽"
    if profile["reserve"] and (pct is None or pct <= profile["reserve"]):
        return "无法满足保留额度"
    return ""


class Picker:
    def __init__(self, book, capacity, history=()):
        self.policy = routing.active(book.get("profiles", {}), research.MODELS, {})
        self.capacity = capacity
        self.history = [dict(r, attempt=1, id="sample."+r["role"]) for r in history]
        self.decisions = []

    def __call__(self, role, candidates, order, avoid, load):
        excluded = {}
        for w in candidates:
            p = self.policy[w]
            reason = unavailable(p, self.capacity.get(w))
            if role in p["avoid"]:
                reason = "档案回避此角色"
            if reason:
                excluded[w] = reason
        pool = [w for w in candidates if w not in excluded]
        if not pool:
            raise Blocked("调研角色 "+role+" 无可用席位 "+json.dumps(excluded, ensure_ascii=False))
        costs = routing.history_costs(self.history, pool, role)
        ranks = {}
        for w in pool:
            p, pct = self.policy[w], self.capacity.get(w)
            ranks[w] = (w == avoid, pct is not None and pct < 20, role not in p["strengths"],
                        p["billing"] == "metered", load[w], costs.get(w, 0), pct is None, order.index(w))
        worker = min(pool, key=ranks.get)
        labels = ("优先分开角色", "优先保留低额度席", "匹配角色特长", "优先非按量席", "均衡负载",
                  "参考历史耗时及成功率", "优先已知额度", "角色默认顺序")
        reasons = []
        for w in pool:
            if w != worker:
                n = next(i for i, v in enumerate(ranks[w]) if v != ranks[worker][i])
                excluded[w] = labels[n]
                if labels[n] not in reasons:
                    reasons.append(labels[n])
        if not reasons:
            reasons.append("唯一可用席")
        if worker == avoid:
            reasons.append("同席兼任")
        self.decisions.append(dict(role=role, worker=worker, reasons=reasons, excluded=excluded))
        return worker, " · ".join(reasons)
