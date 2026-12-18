"""Closed source and test conventions shared by planning, patch parsing and verification."""
from pathlib import PurePosixPath
import re

from scripts.dispatch import check_path
from scripts.snapshot import Blocked

EXT = {"py": "python", "ts": "typescript", "mts": "typescript", "cts": "typescript",
       "js": "javascript", "mjs": "javascript", "cjs": "javascript", "cs": "csharp"}
ROOTS = {"src", "scripts", "tests", "test", "__tests__", "lib", "packages", "apps", "dashboard",
         "api", "server", "web", "client", "frontend", "backend"}
DENY = {"bin", "obj", "dist", "build", "node_modules", "vendor", "coverage", "out", "wwwroot"}
HINT = {
    "python": "Python 3.13, standard library only.",
    "javascript": "Node.js 24 JavaScript, node:test and node:assert/strict. Built-ins only. No package scripts.",
    "typescript": ("TypeScript 5.9 strict, ES2022, Node16 modules, node:test and node:assert/strict. "
                   "Built-ins only. No tsconfig or packages. Use named imports. No JSX."),
    "csharp": ("C# 5, .NET Framework 4.x, WinForms and framework assemblies only. "
               "Use one console test entry point static int Main in the tests, 0 for success, nonzero for failure. "
               "No interactive UI, NuGet, project or build file changes."),
}


def language(path):
    check_path(path)
    parts = path.split("/")
    kind = EXT.get(path.rsplit(".", 1)[-1])
    if kind == "python":
        if not re.fullmatch(r"(scripts/|tests/test_)[a-z][a-z0-9_]{0,39}\.py", path):
            raise Blocked("expected a Python module or test")
    elif (not kind or not 2 <= len(parts) <= 10 or parts[0].lower() not in ROOTS
          or any(not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,95}", p)
                 or p.lower() in DENY for p in parts)
          or parts[-1].endswith((".d.ts", ".d.mts", ".d.cts", ".min.js"))):
        raise Blocked("unsupported language or source path")
    return kind


def family(paths):
    kinds = {language(p) for p in paths}
    if len(kinds) != 1:
        raise Blocked("use one language per plan")
    return kinds.pop()


def role(path):
    parts = path.lower().split("/")
    test = (any(d in {"test", "tests", "__tests__"} for d in parts[:-1])
            or path.endswith(("Tests.cs", "Test.cs"))
            or re.search(r"\.(test|spec)\.[cm]?[jt]s$", parts[-1]))
    return "test" if test else "impl"


def test_path(target):
    path = PurePosixPath(target)
    kind = language(target)
    if kind == "python":
        return "tests/test_" + path.name
    if kind == "csharp":
        return "tests/" + path.stem + "Tests.cs"
    return str(path.with_name(path.stem + ".test" + path.suffix))


def task_id(path, job_role):
    stem = PurePosixPath(path).stem
    if language(path) != "python":
        from hashlib import sha256
        stem = stem[:38] + "-" + sha256(path.encode()).hexdigest()[:10]
    return stem + "." + job_role


def validate_text(text, kind):
    if any(c in text for c in "\v\f\x1c\x1d\x1e\x85\u2028\u2029") or "\ufeff" in text.lstrip("\ufeff"):
        raise Blocked("unsupported source separator")
    if kind == "csharp" and re.search(r"(?m)^\s*#\s*(pragma\s+checksum|line|load|r)\b", text):
        raise Blocked("unsupported C# directive")


def convention(kind):
    return {"typescript": "tsc-strict + node:test", "javascript": "node:test",
            "csharp": "Framework csc + console tests", "python": "unittest"}[kind]
