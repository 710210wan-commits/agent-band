"""Deterministic process double. No network, no provider executables."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

case = sys.argv[1]
if case == "hang":
    subprocess.Popen([sys.executable, "-I", __file__, "heartbeat", sys.argv[2]])
    time.sleep(15)
    sys.exit(1)
if case == "heartbeat":
    with open(sys.argv[2], "ab", buffering=0) as marker:
        for _ in range(100):
            marker.write(b"x")
            time.sleep(.1)
    sys.exit(0)

diff = sys.stdin.buffer.read()
if case == "isolation":
    assert not set(os.environ).intersection({"MOONSHOT_API_KEY", "JURY_EVENTS_DIR", "GIT_DIR",
                                             "ANTHROPIC_AUTH_TOKEN"})
    assert not list(Path.cwd().iterdir())
    assert b"amount * 9" in diff and not any("amount" in arg for arg in sys.argv)
if case == "empty":
    sys.exit(0)
if case == "not-json":
    print("untrusted text")
    sys.exit(0)
if case == "broken":
    print('{"reviewers": [null]}')
    sys.exit(0)

seats = [dict(role="panelist", name=n, vendor=v, model=m, round1_ok=True,
              counts_as_review=True, verdict="APPROVE") for n, v, m in
         [("kimi", "kimi", "k3.1-pro[1m]"), ("codex", "openai", "gpt-6.3-astra")]]
steps = [dict(event="step", phase=phase, agent=s["name"], vendor=s["vendor"],
              model=s["model"], ok=True, duration_s=.1, error_code=None)
         for s, phase in [(seats[0], "review"), (seats[1], "review"), (seats[1], "synthesis")]]
if case == "duplicate":
    seats[1] = seats[0]
if case == "wrong-vendor":
    seats[0]["vendor"] = "openai"
if case == "wrong-model":
    seats[1]["model"] = "k3.1-pro[1m]"
if case == "abstain":
    seats[1]["counts_as_review"] = False
if case == "contradictory":
    seats[0]["verdict"] = "ABSTAIN"
if case == "missing-phase":
    steps.pop()
if case == "failed-synthesis":
    steps[-1]["ok"] = False
Path("steps.jsonl").write_text("".join(json.dumps(s) + "\n" for s in steps), encoding="utf8")
meta = dict(rounds_executed=1, from_cache=False, budget_exhausted=False,
            context_mode="diff-only", redaction_count=0, redact_secrets=True,
            verify_enabled=False, panel=dict(reviews_supplied=2, vendors=2))
print(json.dumps(dict(schema_version="1.8", reviewers=seats, metadata=meta, consensus=[],
                      excluded_files=["filtered"] if case == "excluded" else [],
                      findings=[None] if case == "bad-finding" else [], verdicts=[],
                      verdict="" if case == "no-synthesis" else "APPROVE")))
sys.exit(3 if case == "exit3" else 0)
