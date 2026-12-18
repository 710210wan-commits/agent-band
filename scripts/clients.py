"""Windows executable discovery. PATH hits alone never authorize process execution."""
from functools import lru_cache
import os
from pathlib import Path
import subprocess
import winreg


def candidates(name):
    home = Path.home()
    local = home / "AppData/Local"
    program = Path(r"C:\Program Files")
    roots = {
        "claude": [local / "Programs/Claude", home / ".claude/local"],
        "codex": [local / "Programs/OpenAI/Codex/bin"],
        "agy": [home / ".antigravity/bin", local / "Programs/Antigravity/bin"],
        "ollama": [local / "Programs/Ollama", program / "Ollama"],
        "Antigravity": [local / "Programs/Antigravity", program / "Antigravity"],
    }
    paths = [home / ".local/bin", *roots.get(name, []), home / "AppData/Roaming/npm"]
    paths.extend(Path(p.strip('"')) for p in os.environ.get("PATH", "").split(os.pathsep) if p)
    for path in dict.fromkeys(paths):
        if not path.is_absolute() or path.drive.startswith("\\\\") or path == Path.cwd():
            continue
        for ext in (".exe", ".cmd", ".ps1"):
            candidate = path / (name + ext)
            if candidate.is_file():
                yield candidate


def find(name):
    return next(candidates(name), None)


def powershell(command, **extra):
    binary = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    env = {k: v for k, v in os.environ.items() if k.upper() in {
        "SYSTEMROOT", "WINDIR", "USERPROFILE", "TEMP", "TMP", "LOCALAPPDATA", "APPDATA",
        "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMDATA", "PROCESSOR_ARCHITECTURE"}}
    try:
        result = subprocess.run([str(binary), "-NoProfile", "-NonInteractive", "-Command",
                                 "$ErrorActionPreference='Stop'; " + command],
                                cwd=binary.parent, env=dict(env, **extra), timeout=6, check=True,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        return result.stdout.decode("ascii").strip()
    except (OSError, ValueError, subprocess.SubprocessError):
        return ""


@lru_cache(maxsize=32)
def publisher(path, size, changed):
    return powershell(
        "$s=Get-AuthenticodeSignature -LiteralPath $env:BAND_BINARY; "
        "if($s.Status -eq 'Valid'){$s.SignerCertificate.GetNameInfo('SimpleName',$false)}",
        BAND_BINARY=str(path))


def signed(name):
    company = {"codex": "OpenAI OpCo, LLC", "claude": "Anthropic, PBC", "ollama": "Ollama Inc."}[name]
    for path in candidates(name):
        if path.suffix != ".exe":
            continue
        try:
            target = path.resolve(strict=True)
            if target.drive.startswith("\\\\") or target.suffix.lower() != ".exe":
                continue
            st = target.stat()
            if publisher(target, st.st_size, st.st_mtime_ns) == company:
                return target
        except (OSError, ValueError):
            continue
    return None


def claude():
    return signed("claude")


def desktop():
    supplied = os.environ.get("CODEX_APP_RUNTIME_CLI_PATH")
    if supplied is not None:
        path = Path(supplied).resolve()
    else:
        package = powershell("(Get-AppxPackage -Name OpenAI.Codex | Select-Object -First 1).InstallLocation")
        if not package:
            return None
        path = (Path(package) / "app/resources/codex.exe").resolve()
    if (path.is_file() and path.parent.parent.parent.parent == Path(r"C:\Program Files\WindowsApps")
            and path.match("OpenAI.Codex_*__2p2nqsd0c76g0/app/resources/codex.exe")):
        return path
    return None


def codex():
    selected = desktop()
    if not selected and "CODEX_APP_RUNTIME_CLI_PATH" not in os.environ:
        selected = signed("codex")
    if not selected:
        raise RuntimeError("No verified Codex runtime")
    return str(selected)


def kimi_token():
    """User-level Kimi Code only. Never reuse Anthropic credentials for another service."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as reg:
            def get(name):
                try:
                    return winreg.QueryValueEx(reg, name)[0]
                except OSError:
                    return ""
            token = get("MOONSHOT_API_KEY")
            if not token and get("ANTHROPIC_BASE_URL") in ("https://api.kimi.com/coding", "https://api.kimi.com/coding/"):
                token = get("ANTHROPIC_AUTH_TOKEN") or get("ANTHROPIC_API_KEY")
            if isinstance(token, str) and token.startswith("sk-kimi-"):
                return token
    except OSError:
        pass
    raise ValueError("Kimi Code unavailable")
