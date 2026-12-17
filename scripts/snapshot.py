"""Read-only Git snapshots for trusted local working trees. No model calls."""
import argparse
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from threading import Timer

from ai_jury.redaction import redact

MAX_DIFF = 128 * 1024
MAX_OUTPUT = 2 * 1024 * 1024  # Includes raw records or the untracked file list.
GIT = shutil.which("git.exe" if os.name == "nt" else "git", path=os.environ.get("PATH", ""))
SENSITIVE = re.compile(
    r"(^|/)(\.env(?:[.-].*)?|\.npmrc|\.netrc|\.pypirc|\.git-credentials|"
    r"(\.aws|\.ssh|secrets?|credentials?)/.*|id_(rsa|dsa|ecdsa|ed25519)(\..*)?|"
    r"(secrets?|credentials?|service[-_]?account)([.-].*)?|.*\.(pem|key|p12|pfx|jks))$",
    re.I,
)
SECRET = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----|"
    r"""(?:\b|[_-])(?:password|passwd|api[_-]?key|secret|token)["']?[ \t]*[:=][ \t]*"""
    r"""(?:["'][^"'\r\n]{4,}["']|[a-z0-9_+/!-]{4,}(?=[ \t,;#\r\n]|$))""",
    re.I,
)


class Blocked(ValueError):
    """Safe to display. Never include patch contents or Git stderr."""


@dataclass(frozen=True)
class Snapshot:
    scope: str
    baseline: str
    head: str
    files: tuple[str, ...]
    untracked_count: int
    diff: bytes = field(repr=False)

    @property
    def sha256(self):
        return hashlib.sha256(self.diff).hexdigest()

    def summary(self):
        return dict(scope=self.scope, baseline=self.baseline, head=self.head, files=self.files,
                    untracked_count=self.untracked_count, bytes=len(self.diff), sha256=self.sha256)


def _git(repo, *args, overrides=()):
    if not GIT or not Path(GIT).is_absolute():
        raise Blocked("Git not found on PATH")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0",
               GIT_NO_REPLACE_OBJECTS="1", LC_ALL="C")
    cmd = [GIT, "--no-pager", "-c", "core.fsmonitor=false", "-c", "core.quotePath=false",
           "-c", "core.warnAmbiguousRefs=true", "-c", "diff.suppressBlankEmpty=false",
           *overrides, *args]
    # Ambiguous short refs produce a valid SHA plus a warning and exit 0.
    # Mix diagnostics into rev-parse only, so its strict output check rejects them.
    errors = subprocess.STDOUT if args[0] == "rev-parse" else subprocess.DEVNULL
    try:
        with subprocess.Popen(cmd, cwd=repo, env=env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=errors) as proc:
            watchdog = Timer(30, proc.kill)
            watchdog.start()
            try:
                output = proc.stdout.read(MAX_OUTPUT + 1)
                if len(output) > MAX_OUTPUT:
                    proc.kill()
                    raise Blocked("Git output too large (128 KiB patch budget)")
                if proc.wait():
                    raise Blocked(f"Git {args[0]} failed: check repository, revision or timeout")
                return output
            finally:
                watchdog.cancel()
    except OSError as exc:
        raise Blocked("Cannot open Git or repository") from exc


def _resolve(repo, ref):
    if not ref or ref.startswith("-") or "\0" in ref:
        raise Blocked("Invalid or missing revision")
    sha = _git(repo, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}").strip()
    if not re.fullmatch(rb"[0-9a-f]{40}|[0-9a-f]{64}", sha):
        raise Blocked("Ambiguous revision")
    return sha.decode("ascii")


def _parse(raw):
    if not raw:
        return (), b""
    records, split, diff = raw.partition(b"\0\0")
    if not split or not diff.startswith(b"diff --git "):
        raise Blocked("Missing or unsupported Git patch")
    if len(diff) > MAX_DIFF:
        raise Blocked("Diff exceeds 128 KiB")
    if b"\0" in diff or re.search(rb"^(Binary files .* differ|GIT binary patch)$", diff, re.M):
        raise Blocked("Unsupported binary change")
    fields = records.split(b"\0")
    if len(fields) % 2:
        raise Blocked("Incomplete Git metadata")
    paths = []
    try:
        text = diff.decode("utf-8")
        for meta, name in zip(fields[::2], fields[1::2]):
            row = meta.split()
            if len(row) != 5 or row[-1] not in (b"A", b"D", b"M", b"T"):
                raise Blocked("Unmerged or unsupported change")
            if b"160000" in (row[0][1:], row[1]):
                raise Blocked("Unsupported submodule change")
            path = name.decode("utf-8")
            if not path.isprintable() or SENSITIVE.search(path):
                raise Blocked("Unsafe or sensitive path")
            paths.append(path)
    except UnicodeDecodeError:
        raise Blocked("Non-UTF-8 patch or filename") from None
    if SECRET.search(text) or redact(text)[1]:
        raise Blocked("Possible secret in change, including removed lines or context")
    return tuple(paths), diff


def _disable_worktree_filters(repo):
    # A worktree diff may execute a clean/process program during conversion.
    # Force Git to fail if one is needed, without blocking unrelated LFS installs.
    # A nested repository has its own filter configuration. Reject before
    # diff could run status inside it, even when the gitlink itself is unchanged.
    if b"160000" in _git(repo, "ls-files", "--format=%(objectmode)").splitlines():
        raise Blocked("Working preview blocked for submodules. Use staged or branch.")
    keys = _git(repo, "config", "--name-only", "--list", "-z").split(b"\0")
    overrides = []
    drivers = {k.rsplit(b".", 1)[0] for k in keys if k.startswith(b"filter.")
               and k.endswith((b".clean", b".process"))}
    for driver in sorted(drivers):
        if not re.fullmatch(rb"filter\.[a-zA-Z0-9_.+-]+", driver):
            raise Blocked("Unsupported Git filter name")
        for setting in ("clean=", "process=", "required=true"):
            overrides.extend(("-c", driver.decode("ascii") + "." + setting))
    return overrides


def capture(repo: Path, scope: str = "staged", base: str | None = None) -> Snapshot:
    """Take raw file metadata and patch bytes from one Git invocation."""
    if scope not in ("staged", "working", "branch") or (scope == "branch") != (base is not None):
        raise Blocked("Only branch scope requires --base")
    if _git(repo, "rev-parse", "--show-prefix") != b"\n":
        raise Blocked("Select the working tree root")
    head = baseline = _resolve(repo, "HEAD")
    revisions = [head]
    if scope == "staged":
        revisions.insert(0, "--cached")
    elif scope == "branch":
        bases = _git(repo, "merge-base", "--all", _resolve(repo, base), head).splitlines()
        if len(bases) != 1:
            raise Blocked("Expected one merge base")
        baseline = bases[0].decode("ascii")
        revisions = [baseline, head]
    raw = _git(repo, "diff", "--raw", "-z", "--patch", "--no-renames", "--no-relative",
               "--no-ext-diff", "--no-textconv", "--no-color", "--ignore-submodules=dirty",
               "--submodule=short", "--src-prefix=a/", "--dst-prefix=b/", *revisions, "--",
               overrides=_disable_worktree_filters(repo) if scope == "working" else ())
    paths, diff = _parse(raw)
    count = _git(repo, "ls-files", "--others", "--exclude-standard", "-z").count(b"\0")
    return Snapshot(scope, baseline, head, paths, count, diff)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--scope", default="staged", choices=("staged", "working", "branch"))
    parser.add_argument("--base")
    options = parser.parse_args()
    try:
        result = capture(options.repo, options.scope, options.base)
    except Blocked as exc:
        sys.exit(f"Blocked: {exc}")
    print(json.dumps(result.summary(), ensure_ascii=False))
