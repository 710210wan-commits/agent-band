"""Kimi-only child: translate Claude Code's JSON to ai-jury's text contract."""
import json
import os
from pathlib import Path
import subprocess
import sys
import winreg

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import clients


def _run():
    cli = clients.claude()
    try:
        token = clients.kimi_token()
    except ValueError:
        sys.exit("Kimi Code credential unavailable")
    if not cli:
        sys.exit("Claude Code unavailable")
    env = dict(os.environ, ANTHROPIC_BASE_URL="https://api.kimi.com/coding/",
               ANTHROPIC_AUTH_TOKEN=token, CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1")
    run = subprocess.run([str(cli), *sys.argv[1:]], env=env, input=sys.stdin.buffer.read(),
                         capture_output=True, timeout=120)
    if run.returncode:
        sys.exit("Claude Code failed, exit %d" % run.returncode)
    response = json.loads(run.stdout)
    models = response.get("modelUsage", {})
    # Only the fixed development argv can request the alternative. Review stays pinned.
    expected = ("k3.1-pro-highspeed" if sys.argv[1:4] == ["-p", "--model", "k3.1-pro-highspeed"]
                else "k3.1-pro[1m]")
    if response.get("is_error") or set(models) != {expected}:
        sys.exit("Unexpected Kimi model or error")
    sys.stdout.buffer.write(response["result"].encode("utf-8"))


def main():
    try:
        _run()
    except subprocess.TimeoutExpired:
        # Keep argv (including --permission-mode) out of the error classifier.
        sys.exit(124)


if __name__ == "__main__":
    main()
