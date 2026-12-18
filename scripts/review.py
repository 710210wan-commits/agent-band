"""Review an approved Git snapshot with two seats or an explicit host trio."""
import argparse
from collections import Counter
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
from time import monotonic

from ai_jury.findings import VERDICT_STATUSES

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from scripts.probe import refresh_quota
from scripts.quota import child_env
from scripts.snapshot import Blocked, Snapshot, capture

BUDGET = {"normal": 300, "deep": 600}
SEATS = {"codex": ("openai", "gpt-6.3-astra"), "kimi": ("kimi", "k3.1-pro[1m]")}


def seats_for(panel):
    if panel in ("trio", "mock-trio"):
        from scripts.agy import MODEL
        return {**SEATS, "antigravity": ("google", MODEL)}
    return SEATS


@dataclass
class RunResult:
    exit_code: int
    status: str
    mode: str
    panel: str
    snapshot: dict
    duration_s: float = 0.0
    issues: list[str] = field(default_factory=list)
    phases: list[dict] = field(default_factory=list)
    report: dict | None = None

    def fail(self, issue, code=3):
        self.issues.append(issue)
        self.status = "incomplete"
        self.exit_code = self.exit_code or code


def worker_command(mode, panel):
    return [sys.executable, "-I", "-X", "utf8", str(ROOT / "scripts/jury_worker.py"), mode, panel]


@contextmanager
def process_tree(proc):
    if os.name == "nt":
        from scripts.winjob import contain
        with contain(proc):
            yield
    else:
        try:
            yield
        finally:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def wait_for_result(proc, diff, timeout):
    return proc.communicate(input=diff, timeout=timeout)[0]


def launch(folder, snapshot, mode, panel):
    env = child_env()
    if panel in ("dual", "trio") and "CODEX_APP_RUNTIME_CLI_PATH" in os.environ:
        env["CODEX_APP_RUNTIME_CLI_PATH"] = os.environ["CODEX_APP_RUNTIME_CLI_PATH"]
    with subprocess.Popen(worker_command(mode, panel), cwd=folder, env=env,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          start_new_session=os.name != "nt") as proc:
        try:
            with process_tree(proc):
                raw = wait_for_result(proc, snapshot.diff, BUDGET[mode])
                return proc.returncode, raw
        finally:
            if proc.poll() is None:
                proc.kill()


def read_steps(path):
    if not path.exists():
        return []
    records = []
    for line in path.read_text(encoding="utf8").splitlines():
        row = json.loads(line)
        if row.get("event") == "step":
            records.append({k: row.get(k) for k in (
                "phase", "agent", "vendor", "model", "ok", "error_code", "duration_s", "round")})
    return records


def validate(result, raw):
    """Check first ballots separately from later calls, even on a zero CLI exit."""
    doc = json.loads(raw)
    if (not isinstance(doc, dict) or doc.get("schema_version") != "1.8"
            or not isinstance(doc.get("metadata"), dict)
            or not isinstance(doc["metadata"].get("panel"), dict)
            or not isinstance(doc.get("excluded_files"), list)
            or not isinstance(doc.get("verdict"), str) or not doc["verdict"].strip()
            or any(not isinstance(doc.get(k), list) or any(not isinstance(r, dict) for r in doc[k])
                   for k in ("reviewers", "findings", "verdicts", "consensus"))):
        result.fail("invalid_report")
        return
    meta = doc["metadata"]
    deep = result.mode == "deep"
    if doc["excluded_files"] or meta.get("redaction_count") != 0:
        result.fail("coverage_changed")
    if (meta.get("from_cache") is not False or meta.get("budget_exhausted") is not False
            or meta.get("redact_secrets") is not True or meta.get("context_mode") != "diff-only"
            or meta.get("rounds_executed") != (2 if deep else 1)
            or meta.get("verify_enabled") is not deep):
        result.fail("incomplete_execution")
    ballots = [b for b in doc["reviewers"] if b["role"] == "panelist"]
    expected = seats_for(result.panel)
    for name, identity in expected.items():
        matching = [b for b in ballots if b.get("name") == name]
        if len(matching) != 1:
            result.fail(f"{name}:missing_or_duplicate")
            continue
        b = matching[0]
        if (b.get("vendor"), b.get("model")) != identity:
            result.fail(f"{name}:wrong_identity")
        if (b.get("round1_ok") is not True or b.get("counts_as_review") is not True
                or b.get("verdict") not in ("APPROVE", "COMMENT", "REQUEST_CHANGES")
                or b.get("abstention_cause")):
            result.fail(f"{name}:no_valid_review")
    if (len(ballots) != len(expected) or meta["panel"].get("reviews_supplied") != len(expected)
            or meta["panel"].get("vendors") != len(expected)):
        result.fail("no_quorum")
    # Adapter diagnostics can contain prompt fragments, don't echo them.
    for b in doc["reviewers"]:
        b.pop("error", None)
    if deep and doc["findings"]:
        if not doc["verdicts"]:
            result.fail("verify:no_verdicts")
        elif (not doc["consensus"]
              or any(g.get("verification_status") not in VERDICT_STATUSES for g in doc["consensus"])
              or any(v.get("status") not in VERDICT_STATUSES for v in doc["verdicts"])):
            result.fail("verify:partial")
    result.report = doc


def check_phases(result):
    seats = seats_for(result.panel)
    expected = [("review", name) for name in seats] + [("synthesis", "codex")]
    if result.mode == "deep":
        expected.extend([("debate", name) for name in seats] + [("verify", "codex")])
    observed = Counter()
    for step in result.phases:
        phase, name = step["phase"], step["agent"]
        observed[phase, name] += 1
        if (step["vendor"], step["model"]) != seats.get(name):
            result.fail("phase_identity_mismatch")
        if step["ok"] is not True:
            result.fail(f"{phase}:{name}:{step['error_code'] or 'failed'}")
    for phase, name in Counter(expected) - observed:
        result.fail(f"{phase}:{name}:missing")
    if observed - Counter(expected):
        result.fail("unexpected_calls")


def run_review(snapshot: Snapshot, mode: str, panel: str) -> RunResult:
    if mode not in BUDGET or panel not in ("dual", "mock", "trio", "mock-trio"):
        raise ValueError("Unsupported mode or panel")
    mock = panel.startswith("mock")
    result = RunResult(0, "mock" if mock else "complete", mode, panel, snapshot.summary())
    if not snapshot.diff:
        result.status = "empty"
        return result
    worker_panel = panel
    unavailable = None
    if panel == "trio":
        from scripts import agy
        print(agy.HOST_WARNING, file=sys.stderr, flush=True)
        try:
            agy.preflight(host=True)
        except (agy.Blocked, OSError, subprocess.SubprocessError) as exc:
            reason = str(exc) if isinstance(exc, agy.Blocked) else "preflight_failed"
            unavailable = f"antigravity:{reason}"
            worker_panel = "dual"
    if not mock:
        refresh_quota("审查前", include_agy=panel == "trio")
    start = monotonic()
    try:
        with tempfile.TemporaryDirectory(prefix="team-review-") as folder:
            try:
                code, raw = launch(folder, snapshot, mode, worker_panel)
                if code:
                    result.fail(f"worker_exit:{code}", code if code in (2, 3, 130) else 3)
                if not raw.strip():
                    result.fail("empty_response")
                else:
                    validate(result, raw)
            except subprocess.TimeoutExpired:
                result.fail("timeout", 124)
            except KeyboardInterrupt:
                result.fail("cancelled", 130)
            finally:
                result.phases = read_steps(Path(folder) / "steps.jsonl")
                check_phases(result)
    except (ValueError, KeyError, TypeError, AttributeError):
        result.fail("invalid_response")
    except OSError:
        result.fail("worker_or_isolation_error", 2)
    finally:
        result.duration_s = round(monotonic() - start, 3)
        if unavailable:
            # Preserve the worker's timeout, cancellation or configuration code.
            result.fail(unavailable)
        if not mock:
            refresh_quota("审查后", include_agy=panel == "trio")
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--scope", choices=("staged", "working", "branch"), default="staged")
    parser.add_argument("--base")
    parser.add_argument("--mode", choices=tuple(BUDGET), default="normal")
    parser.add_argument("--sha256")
    parser.add_argument("--report", action="store_true", help="Chinese evidence checklist instead of JSON")
    parser.add_argument("--trio", action="store_true",
                        help="Trusted diffs only. Add Neon High via host agy without OS-level read-only isolation.")
    select = parser.add_mutually_exclusive_group(required=True)
    select.add_argument("--mock", action="store_true")
    select.add_argument("--live", action="store_true")
    args = parser.parse_args(argv)
    from scripts.activity import Stage
    # Embedded callers own their activity stream. Only the standalone CLI records this stage.
    observer = Stage("diff" if argv is None else None, args.repo, mock=args.mock,
                     panel="trio" if args.trio else "dual")
    try:
        snap = capture(args.repo, args.scope, args.base)
    except Blocked as exc:
        observer.finish(2)
        print(f"Blocked: {exc}", file=sys.stderr)
        return 2
    if (args.sha256 is not None or (args.live and snap.diff)) and args.sha256 != snap.sha256:
        observer.finish(2)
        print("Snapshot SHA-256 missing or changed. Nothing sent.", file=sys.stderr)
        return 2
    panel = ("trio" if args.live else "mock-trio") if args.trio else ("dual" if args.live else "mock")
    try:
        result = run_review(snap, args.mode, panel)
    except KeyboardInterrupt:
        observer.finish(130)
        raise
    current_hash = snap.sha256
    if snap.diff:
        try:
            now = capture(args.repo, args.scope, args.base)
            current_hash = now.sha256
            if (now.baseline, now.head, now.sha256) != (snap.baseline, snap.head, snap.sha256):
                result.fail("snapshot_changed")
        except Blocked:
            current_hash = ""
            result.fail("snapshot_unavailable")
    observer.finish(result.exit_code, result.status)
    if args.report:
        from scripts.report import summarize
        print(summarize(result, snap, current_hash))
    else:
        print(json.dumps(asdict(result), ensure_ascii=False))
    return result.exit_code


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
