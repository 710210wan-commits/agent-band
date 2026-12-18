"""Read-only probes for the setup tab. Do not expose paths, command output or credentials."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
import subprocess
import tempfile

from scripts import agy, clients, install_skills, providers, quota


def status(binary, args, *, native=False):
    if not binary:
        return "missing"
    try:
        with tempfile.TemporaryDirectory(prefix="band-check-") as cwd:
            proc = subprocess.run([str(binary), *args], stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  cwd=cwd, env=quota.child_env(), timeout=7)
        if native:
            result = json.loads(proc.stdout)
            if not isinstance(result, dict):
                return "unknown"
            if result.get("loggedIn") is False:
                return "login"
            if result.get("apiProvider") != "firstParty" or result.get("loggedIn") is not True:
                return "unknown"
        if proc.returncode == 0:
            return "signed_in"
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return "unknown"


def codex():
    desktop = clients.desktop()
    cli = clients.signed("codex")
    selected = desktop or (cli if "CODEX_APP_RUNTIME_CLI_PATH" not in os.environ else None)
    return dict(desktop=bool(desktop), standalone=bool(cli and cli != desktop),
                found=bool(desktop or clients.find("codex")),
                auth=status(selected, ["login", "status"]))


def claude():
    binary = clients.claude()
    try:
        clients.kimi_token()
        key = True
    except ValueError:
        key = False
    return dict(found=bool(clients.find("claude")), verified=bool(binary),
                auth=status(binary, ["auth", "status"], native=True), key=key)


def antigravity():
    result = dict(desktop=bool(clients.find("Antigravity")), found=agy.CLI.is_file(),
                  port=None, reachable=False, verified=False, auth="unknown")
    try:
        result["port"] = agy.configured_port()
        agy.endpoint()
        result["reachable"] = True
    except agy.Blocked:
        pass
    try:
        agy.verify_cli()
        result["verified"] = True
        if result["reachable"]:
            agy.signed_in(*agy.invoke(["login", "--status"], timeout=9))
            result["auth"] = "signed_in"
    except (agy.Blocked, OSError, ValueError, subprocess.SubprocessError):
        pass
    return result


def ollama():
    found = bool(clients.find("ollama"))
    spec = dict(kind="ollama", name="Ollama", auth="none", base=providers.DEFAULTS["ollama"],
                model="catalog", response="")
    try:
        models = providers.catalog(spec, timeout=3)
        return dict(found=found, online=True, models=models)
    except providers.Failure:
        return dict(found=found, online=False, models=[])


def scan():
    from scripts import language_tools
    probes = dict(languages=language_tools.status, codex=codex, claude=claude, agy=antigravity, ollama=ollama,
                  kimi_cli=lambda: bool(clients.find("kimi")), gemini_cli=lambda: bool(clients.find("gemini")),
                  git=lambda: bool(clients.find("git")), skills=install_skills.skills)
    results = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        jobs = {name: pool.submit(fn) for name, fn in probes.items()}
        for name, job in jobs.items():
            try:
                results[name] = job.result()
            except Exception:
                results[name] = None
    return results
