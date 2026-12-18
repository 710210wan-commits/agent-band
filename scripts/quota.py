"""Read current account quota windows without a model call or a persistent cache."""
import argparse
from concurrent.futures import Future
from datetime import datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
import subprocess
import sys
from threading import Thread, Timer
from time import monotonic
from urllib.request import build_opener, HTTPRedirectHandler, Request

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.probe import desktop_cli

ZONE = timezone(timedelta(hours=8))
KIMI_URL = "https://api.kimi.com/coding/v1/usages"
LIMIT = 20


def window(minutes, used, scale, reset):
    row = dict(minutes=minutes, remaining_pct=None, resets_at=None, low=False)
    if type(used) not in (int, float) or not 0 <= used <= scale:
        return row
    try:
        if type(reset) in (int, float):
            end = datetime.fromtimestamp(reset, ZONE)
        elif isinstance(reset, str):
            end = datetime.fromisoformat(reset)
        else:
            return row
        if end.tzinfo is None or end <= datetime.now(ZONE):
            return row
    except (OSError, ValueError, OverflowError):
        return row
    remaining = round(100 - used * (100 / scale), 12)
    row.update(remaining_pct=remaining, resets_at=end.astimezone(ZONE).isoformat(timespec="seconds"),
               low=used > scale * ((100 - LIMIT) / 100))
    return row


def codex_windows(data):
    pools = data.get("rateLimitsByLimitId") or {}
    bucket = pools.get("codex") if pools else data.get("rateLimits")
    if not bucket or bucket.get("limitId") not in (None, "codex"):
        return []
    rows = []
    for name in ("primary", "secondary"):
        value = bucket.get(name)
        if value is None:
            continue
        minutes = value.get("windowDurationMins") if isinstance(value, dict) else None
        if type(minutes) is not int or minutes <= 0:
            rows.append(window(None, None, 100, None))
            continue
        rows.append(window(minutes, value.get("usedPercent"), 100, value.get("resetsAt")))
    return rows


def kimi_windows(data):
    usage = data.get("usages", {})
    rows = []
    for name, minutes in (("limit_5h", 300), ("limit_7d", 10080)):
        if name in usage:
            value = usage[name] if isinstance(usage[name], dict) else {}
            rows.append(window(minutes, value.get("used_ratio"), 1, value.get("reset_time")))
    return rows


def agy_windows(groups):
    # Only the Gemini pool applies to the Google seat. These are fractions LEFT.
    rows = []
    for key, span, minutes in (("gemini-5h", "5h", 300), ("gemini-weekly", "weekly", 10080)):
        matches = [b for g in groups if isinstance(g, dict) for b in g.get("buckets", [])
                   if isinstance(b, dict) and b.get("id") == key]
        if not matches:
            continue
        b = matches[0]
        fraction = b.get("remaining_fraction")
        if (len(matches) != 1 or b.get("window") != span or type(fraction) not in (int, float)
                or not 0 <= fraction <= 1):
            rows.append(window(minutes, None, 1, None))
        else:
            rows.append(window(minutes, 1 - fraction, 1, b.get("reset_time")))
    return rows


def child_env():
    # The ChatGPT login belongs to the desktop runtime. Do not pass model keys.
    allow = {"SYSTEMROOT", "WINDIR", "COMSPEC", "USERPROFILE", "HOME", "APPDATA",
             "LOCALAPPDATA", "TEMP", "TMP", "PATH", "PATHEXT", "CODEX_HOME", "PROGRAMDATA",
             "PROGRAMFILES", "PROGRAMFILES(X86)", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY",
             "ALL_PROXY", "USERNAME", "HOMEDRIVE", "HOMEPATH"}
    return {k: v for k, v in os.environ.items() if k.upper() in allow}


def rpc(lines, wire, *, models=False):
    def send(method, **fields):
        print(json.dumps(dict(method=method, **fields)), file=wire, flush=True)

    send("initialize", id=1, params={"clientInfo": {"name": "team_review", "version": "0.1"},
                                     "capabilities": {}})
    expected = 1
    for line in lines:
        item = json.loads(line)
        if item.get("id") != expected or "method" in item:
            continue
        if "error" in item:
            raise RuntimeError("RPC failure")
        if expected == 2:
            return item["result"]
        send("initialized")
        if models:
            send("model/list", id=2, params={"includeHidden": False, "limit": 100})
        else:
            send("account/rateLimits/read", id=2, params={})
        expected = 2
    raise RuntimeError("No response")


def read_codex(*, models=False):
    binary = desktop_cli()
    # Stay outside the reviewed repository. Windows helpers may keep cwd open
    # briefly after the server exits, so use the trusted installation directory.
    with subprocess.Popen(
        [binary, "app-server", "--listen", "stdio://"], cwd=Path(binary).parent, env=child_env(),
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        text=True, encoding="utf-8",
    ) as proc:
        deadline = Timer(15, proc.kill)
        deadline.start()
        try:
            return rpc(proc.stdout, proc.stdin, models=models)
        finally:
            deadline.cancel()
            try:
                proc.stdin.close()
                proc.wait(timeout=1)
            except (OSError, subprocess.TimeoutExpired):
                proc.kill()


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def read_kimi(*, models=False):
    from scripts.clients import kimi_token
    key = kimi_token()
    req = Request("https://api.kimi.com/coding/v1/models" if models else KIMI_URL)
    req.add_unredirected_header("Authorization", "Bearer " + key)
    with build_opener(NoRedirect).open(req, timeout=10) as response:
        raw = response.read(262145)
    if len(raw) > 262144:
        raise ValueError("Unexpected response size")
    return json.loads(raw)


def sample(read, parse):
    try:
        rows = parse(read())
    except Exception:
        # Provider errors can contain URLs, response bodies and credentials.
        rows = []
    valid = sum(w["remaining_pct"] is not None for w in rows)
    status = "unknown" if not valid else "ok" if valid == len(rows) else "partial"
    return dict(status=status, windows=rows,
                sampled_at=datetime.now(ZONE).isoformat(timespec="seconds"))


def collect(timeout=16, include_agy=False):
    # A socket timeout alone cannot bound a slow trickle. This one-shot CLI
    # must be free to exit even if the HTTP worker is still blocked.
    deadline = monotonic() + timeout
    kimi = Future()
    Thread(target=lambda: kimi.set_result(sample(read_kimi, kimi_windows)), daemon=True).start()
    google = Future()
    if include_agy:
        from scripts.agy import usage
        # Bound the CLI Job itself, including time spent verifying the binary.
        # A stalled verifier must not prevent this one-shot process from exiting.
        def query_google():
            # Leave time for Job closure and temporary profile cleanup.
            google.set_result(sample(lambda: usage(deadline=deadline - .3), agy_windows))
        Thread(target=query_google, daemon=True).start()
    codex = sample(read_codex, codex_windows)  # app-server has its own process watchdog
    try:
        result = kimi.result(timeout=max(0, deadline - monotonic()))
    except TimeoutError:
        result = dict(status="unknown", windows=[],
                      sampled_at=datetime.now(ZONE).isoformat(timespec="seconds"))
    agy = dict(status="not_connected", windows=[], sampled_at=None)
    if include_agy:
        try:
            agy = google.result(timeout=max(0, deadline - monotonic()))
        except TimeoutError:
            agy = dict(status="unknown", windows=[], sampled_at=datetime.now(ZONE).isoformat(timespec="seconds"))
    return dict(codex=codex, kimi=result, antigravity=agy)


def render(report):
    out = ["Team Review · 共享额度（北京时间）"]
    for name, label in (("codex", "Codex"), ("kimi", "Kimi Code"), ("antigravity", "Antigravity")):
        data = report[name]
        if data["status"] == "not_connected":
            out.append(f"{label}  本次未查询")
            continue
        stamp = data["sampled_at"][:19].replace("T", " ")
        out.append(f"{label}  采样 {stamp}")
        if not data["windows"]:
            out.append("  未知（请检查网络、登录或运行环境）")
        for row in data["windows"]:
            minutes = row["minutes"]
            span = {None: "窗口", 300: "5 小时", 10080: "7 天"}.get(minutes, f"{minutes} 分钟")
            pct = row["remaining_pct"]
            if pct is None:
                out.append(f"  {span}  未知")
                continue
            reset = row["resets_at"][5:16].replace("T", " ")
            alert = f"  ⚠ 低于 {LIMIT}%" if row["low"] else ""
            cells = math.floor(pct / 5)
            bar = "█" * cells + "░" * (20 - cells)
            shown = f"<{LIMIT}%" if row["low"] and round(pct, 2) >= LIMIT else f"{pct:.2f}%"
            out.append(f"  {span}  {bar}  剩余 {shown}  重置 {reset}{alert}")
    return "\n".join(out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--dual-only", action="store_true")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    report = collect(include_agy=not args.dual_only)
    print(json.dumps(report, ensure_ascii=False, allow_nan=False) if args.json else render(report))
