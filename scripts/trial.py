"""Opt-in, fixed-message tests of the three built-in model routes."""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Event
from time import monotonic

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import agy, discovery, model_choices, pilot, quota, research
from scripts.snapshot import Blocked

PROMPT = "Reply with exactly BAND_OK. No tools."
MODELS = research.MODELS
ROUTES = {"codex": "OpenAI · Codex", "kimi": "Kimi Code · Claude Code",
          "gemini": "Google · Antigravity"}
HINTS = {
    "ok": "固定短句回复正确。正式派单仍需检查额度与授权。",
    "codex_client": "请检查 Codex 桌面版或签名 CLI，以及指定的运行路径。",
    "kimi_client": "请安装签名版 Claude Code，独立 Kimi CLI 无法代替。",
    "kimi_key": "请检查用户变量 MOONSHOT_API_KEY，使用 Kimi Code 凭据。",
    "agy_client": "请检查 agy 1.5.32 及文件校验结果。",
    "proxy": "请检查 Antigravity 本机代理、端口和 Google 连接。",
    "login": "未能验证登录。请在官方客户端检查账号及网络。",
    "exhausted": "已知可用额度为零，请在额度恢复后重试。",
    "timeout": "请求超时。请检查网络，稍后单独重试，可能已计费。",
    "guard": "客户端权限、工具或事件校验未通过。请核对版本，保留安全检查。",
    "mismatch": "收到回复，但未准确返回 BAND_OK。请检查型号或客户端输出格式。",
    "failed": "未取得有效回复。请核对账号、网络、型号权限和客户端版本。",
}


def preflight(seat):
    if seat == "codex":
        status = discovery.codex()
        if status["auth"] == "missing":
            return "codex_client"
        if status["auth"] != "signed_in":
            return "login"
        sample = quota.sample(quota.read_codex, quota.codex_windows)
    else:
        # Same login, pinned agy host policy and quota readers as development.
        remaining = pilot.preflight((seat,))[seat]
        return "exhausted" if remaining == 0 else None
    if any(w["remaining_pct"] == 0 for w in sample["windows"]):
        return "exhausted"


def classify(reason):
    if reason in ("proxy_changed", "proxy_unavailable", "proxy_unverified", "proxy_denied"):
        return "proxy"
    if reason in ("login_required", "login_unverified"):
        return "login"
    if reason in ("missing_cli", "binary_changed"):
        return "agy_client"
    if reason in ("missing_kimi_login", "missing_kimi_cli"):
        return "kimi_key" if reason == "missing_kimi_login" else "kimi_client"
    if reason in ("cli_error", "unsuccessful_turn", "empty_response", "kimi_cli_failed",
                  "Codex research failed"):
        return "failed"
    return "guard"


def run(seat, *, host_gemini=False):
    if seat not in MODELS or host_gemini is not (seat == "gemini"):
        raise ValueError("check seat and host consent")
    start = monotonic()
    attempted = False
    try:
        code = preflight(seat)
        if not code:
            attempted = True
            if seat == "gemini":
                answer = pilot.gemini_reply(PROMPT, Event(), MODELS[seat])
            elif seat == "kimi":
                answer = pilot.kimi_reply(PROMPT, Event(), MODELS[seat])
            else:
                answer, _ = research.codex(PROMPT, False)
            code = "ok" if answer.strip() == "BAND_OK" else "mismatch"
    except (TimeoutError, subprocess.TimeoutExpired):
        code = "timeout"
    except (Blocked, agy.Blocked) as exc:
        code = classify(str(exc))
    except Exception:
        # Never return subprocess diagnostics, credentials or provider text.
        code = "failed"
    return dict(seat=seat, model=MODELS[seat], code=code, attempted=attempted,
                elapsed_ms=round((monotonic() - start) * 1000),
                at=datetime.now(quota.ZONE).isoformat(timespec="seconds"))


def save(result, folder):
    path = folder / ("trial-" + result["seat"] + ".json")
    model_choices.check_path(path)
    folder.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=folder, delete=False, encoding="utf8") as tmp:
        json.dump(result, tmp)
    try:
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def last(seat, folder):
    path = folder / ("trial-" + seat + ".json")
    try:
        model_choices.check_path(path)
        if path.stat().st_size > 1024:
            return None
        r = json.loads(path.read_bytes())
        if (isinstance(r, dict) and set(r) == {"seat", "model", "code", "attempted", "elapsed_ms", "at"}
                and r["seat"] == seat and r["model"] == MODELS[seat] and r["code"] in HINTS
                and type(r["attempted"]) is bool and type(r["elapsed_ms"]) is int
                and 0 <= r["elapsed_ms"] and datetime.fromisoformat(r["at"]).tzinfo == quota.ZONE
                and datetime.fromisoformat(r["at"]).isoformat(timespec="seconds") == r["at"]):
            return dict(r, hint=HINTS[r["code"]])
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        pass
    return None


def describe(folder):
    return {seat: dict(route=ROUTES[seat], model=model, prompt=PROMPT, last=last(seat, folder))
            for seat, model in MODELS.items()}


def execute(seat, folder, *, host_gemini=False):
    r = run(seat, host_gemini=host_gemini)
    try:
        save(r, folder)
        saved = True
    except (OSError, ValueError):
        saved = False
    return dict(r, hint=HINTS[r["code"]], saved=saved)


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False, description="默认只预览。真实试跑可能计费，不附带项目内容。")
    parser.add_argument("--seat", choices=MODELS, action="append")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--host-gemini", action="store_true", help="允许宿主 agy，缺少系统级只读隔离")
    args = parser.parse_args()
    seats = args.seat or list(MODELS)
    if args.live and not args.seat:
        parser.error("explicit --seat required")
    if len(set(seats)) != len(seats) or args.host_gemini != (args.live and "gemini" in seats):
        parser.error("select each seat once and opt in to host Gemini only for a live Gemini test")
    folder = model_choices.PREFS.parent
    if not args.live:
        plans = describe(folder)
        print(json.dumps({k: plans[k] for k in seats}, ensure_ascii=False, indent=2))
        return 0
    failed = False
    for seat in seats:
        r = execute(seat, folder, host_gemini=seat == "gemini")
        print(json.dumps(r, ensure_ascii=False), flush=True)
        failed |= r["code"] != "ok"
    return 3 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
