"""Probe the fixture or explicitly select this tool's own Git diff."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from ai_jury import adapters, cli, findings

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/discount.diff"
EXPECTED = "bacc4b16f9bf9afae50ff5ac3cef3789fc5807de989e203a81f18403958ce962"


def valid_block(output, phase):
    # Use the pinned parser's exact fence selection. Upstream normalizes missing
    # fields and can drop malformed rows while still counting a clean ballot.
    blocks = findings._JSON_BLOCK_RE.findall(output)
    if not blocks:
        return False
    try:
        rows = json.loads(blocks[-1])
    except (ValueError, RecursionError):
        return False
    if not isinstance(rows, list):
        return False
    verify = phase == "verify"
    required = ("claim", "reasoning") if verify else ("claim", "file", "evidence")
    for row in rows:
        if not isinstance(row, dict) or any(
                not isinstance(row.get(k), str) or not row[k].strip() for k in required):
            return False
        line = row.get("line")
        if line is not None and (type(line) is not int or line < 1):
            return False
        if verify:
            if row.get("status") not in findings.VERDICT_STATUSES:
                return False
        elif row.get("severity") not in findings.SEVERITIES:
            return False
    return True


class CheckedResponse:
    def run(self, prompt, phase="review", **kwargs):
        result = super().run(prompt, phase=phase, **kwargs)
        if (result.ok is True and phase in ("review", "verify")
                and not valid_block(result.output, phase)):
            result.ok = False
            result.output = ""
            result.error = "Invalid structured response"
            result.error_code = adapters.ERR_NO_REVIEW
        return result


class Kimi(CheckedResponse, adapters.ClaudeAdapter):
    def run(self, prompt, phase="review", **kwargs):
        if phase == "review":
            prompt += (
                "\n\nResponse format reminder. Even when no issues are found, begin with"
                " these two plain-text lines before your conclusion and fenced JSON array:\n"
                "Checked: <exact repo-relative file paths you actually examined, comma-separated>\n"
                "Tested: <commands actually run, or nothing run>\n"
                "Do not claim inspection of files you did not examine."
            )
        result = super().run(prompt, phase=phase, **kwargs)
        if result.exit_code == 124:
            result.error_code = adapters.ERR_TIMEOUT
        return result

    def available(self):
        return (Path.home() / ".local/bin/claude.exe").is_file()

    def build_argv(self, prompt):
        args = super().build_argv(prompt)
        return [sys.executable, "-I", str(ROOT / "scripts/kimi_child.py"), *args[1:]]


class DesktopCodex(CheckedResponse, adapters.CodexAdapter):
    def available(self):
        try:
            desktop_cli()
        except (OSError, RuntimeError):
            return False
        return True

    def build_argv(self, prompt):
        args = super().build_argv(prompt)
        return [desktop_cli(), *args[1:]]


def desktop_cli():
    path = Path(os.environ.get("CODEX_APP_RUNTIME_CLI_PATH", "")).resolve()
    if (not path.is_file() or path.parent.parent.parent.parent != Path(r"C:\Program Files\WindowsApps")
            or not path.match("OpenAI.Codex_*__2p2nqsd0c76g0/app/resources/codex.exe")):
        raise RuntimeError("Set CODEX_APP_RUNTIME_CLI_PATH to the Codex desktop runtime")
    return str(path)


def clean_environment():
    for key in list(os.environ):
        if key.startswith(("ANTHROPIC_", "CLAUDE_", "MOONSHOT_", "KIMI_", "OPENAI_")):
            del os.environ[key]


def refresh_quota(phase, include_agy=False):
    """Keep quota diagnostics separate from the review JSON and exit status."""
    try:
        result = subprocess.run(
            [sys.executable, "-I", "-X", "utf8", str(ROOT / "scripts/quota.py"),
             *([] if include_agy else ["--dual-only"])],
            cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, encoding="utf-8", timeout=24, check=True,
        )
        message = result.stdout.strip() or "额度未知"
    except (OSError, subprocess.SubprocessError, UnicodeError):
        message = "额度未知"
    try:
        print(f"[{phase}] {message}", file=sys.stderr, flush=True)
    except (OSError, ValueError):
        pass  # A closed diagnostic stream must never override the review result.


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    for option in ("mock", "live", "validate"):
        mode.add_argument("--" + option, action="store_true")
    parser.add_argument("--self", action="store_true", help="review team-review itself")
    parser.add_argument("--scope", choices=("staged", "working", "branch"))
    parser.add_argument("--base")
    parser.add_argument("--sha256", help="required when sending a self-review snapshot")
    options = parser.parse_args()
    if not options.self and any(v is not None for v in (options.scope, options.base, options.sha256)):
        parser.error("Git options require --self")
    if options.self and options.validate:
        parser.error("--validate only checks the configuration")
    if not sys.flags.utf8_mode:
        sys.exit("Run python -I -X utf8 scripts/probe.py with the requested mode")
    clean_environment()
    adapters.register_adapter("kimi", Kimi)
    adapters.register_adapter("anthropic", Kimi)
    adapters.register_adapter("openai", DesktopCodex)
    args = ["--config", str(ROOT / "config/dual.toml"), "--strict-config"]
    if options.validate:
        return cli.main([*args, "--config-validate"])
    if options.self:
        # Under -I only import local modules from the trusted tool checkout.
        sys.path.insert(0, str(ROOT / "scripts"))
        from snapshot import Blocked, capture
        try:
            snapshot = capture(ROOT, options.scope or "staged", options.base)
        except Blocked as exc:
            sys.exit(f"Blocked: {exc}")
        patch = snapshot.diff
        summary = json.dumps(snapshot.summary(), ensure_ascii=False)
        if not patch:
            print(summary)
            return 0
        print(summary, file=sys.stderr)
        if (options.live or options.sha256 is not None) and options.sha256 != snapshot.sha256:
            sys.exit("Snapshot SHA-256 missing or changed. Nothing sent.")
    else:
        patch = FIXTURE.read_bytes().replace(b"\r\n", b"\n")
        if hashlib.sha256(patch).hexdigest() != EXPECTED:
            sys.exit("P0 only accepts the original synthetic fixture")
    if options.mock:
        args.append("--mock")
    else:
        desktop_cli()
        args.extend(["--strict", "--min-vendors", "2", "--min-reviews", "2"])
    prev = Path.cwd()
    with tempfile.TemporaryDirectory(prefix="team-review-") as folder:
        try:
            os.chdir(folder)
            Path("review.diff").write_bytes(patch)
            if options.live:
                refresh_quota("审查前")
            return cli.main([*args, "--diff-file", "review.diff", "--format", "json",
                             "--max-diff-bytes", "131072", "--context-mode", "diff-only", "--redact",
                             "--no-auto", "--rounds", "1", "--no-verify", "--decision", "vote",
                             "--no-hints", "--no-chunk", "--total-timeout", "180"])
        finally:
            os.chdir(prev)
            if options.live:
                refresh_quota("审查后")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
