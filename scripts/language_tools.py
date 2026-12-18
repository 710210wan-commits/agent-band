"""D5.5 isolated checks. Only the trusted tool directory can choose a runtime."""
import argparse
from hashlib import file_digest
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from threading import Thread

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import languages, typescript_tools
from scripts.agy_bridge import NODE_HASH
from scripts.agy_isolation import SYS, finish, identity, process
from scripts.snapshot import Blocked

CSC = SYS.parent / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
PIN = Path(__file__).resolve().parents[1] / ".local/mono-image"
DOCKER = Path(os.environ["ProgramFiles"]) / "Docker/Docker/resources/bin/docker.exe"
REFERENCES = ("System", "System.Core", "System.Data", "System.Drawing", "System.Windows.Forms",
              "System.Xml", "System.Xml.Linq", "System.IO.Compression", "System.IO.Compression.FileSystem",
              "System.Net.Http", "System.Security", "System.Web.Extensions", "System.Configuration",
              "System.Runtime.Serialization", "Microsoft.CSharp")
RUN = """
const {run} = require('node:test');
let ok = 0, bad = false;
const stream = run({files:process.argv.slice(1), isolation:'none', concurrency:1});
stream.on('test:pass', e => {
    if(e.skip || e.todo) bad = true;
    else if(e.details.type === 'test' && e.name !== process.argv[1]) ++ok;
});
stream.on('test:fail', () => bad = true);
stream.on('end', () => { process.exitCode = ok && !bad ? 71 : 1; });
stream.resume();
"""


def capture(sid, work, args, *, compiler=False):
    # Drain both pipes while the child runs. Never echo arbitrary diagnostics.
    data = bytearray()
    def drain(pipe, save):
        while chunk := pipe.read(8192):
            if save and len(data) < 8192:
                data.extend(chunk[:8192-len(data)])
    with process(sid, work, args, pipes=True, framework_compile=compiler) as (handle, streams):
        streams[0].close()
        threads = [Thread(target=drain, args=(p, i == 0), daemon=True)
                   for i, p in enumerate(streams[1:])]
        for t in threads:
            t.start()
        try:
            status = finish(handle, 35)
        except TimeoutError:
            raise Blocked("isolated check timed out") from None
        for t in threads:
            t.join(2)
    return status, bytes(data)


def compile_check(sid, work, args, label):
    code, out = capture(sid, work, args, compiler=label == "CS")
    if code:
        error = re.search(rb"\b" + label.encode() + rb"\d{3,6}\b", out)
        reason = error[0].decode() if error else "exit " + str(code)
        raise Blocked(label + " compilation failed: " + reason)


def node_binary():
    found = shutil.which("node.exe", path=os.environ.get("PATH", ""))
    if found and Path(found).is_absolute():
        with open(found, "rb") as stream:
            if file_digest(stream, "sha256").hexdigest() == NODE_HASH:
                return Path(found)
    raise Blocked("expected verified Windows Node.js 24.14.1 x64 on PATH")


def node_tests(sid, work, files, kind):
    node = work / "node.exe"
    shutil.copyfile(node_binary(), node)
    with node.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != NODE_HASH:
            raise Blocked("Node runtime changed")
    args = [node, "--preserve-symlinks", "--preserve-symlinks-main"]
    paths = ["project/" + p for p in files]
    if kind == "typescript":
        typescript_tools.stage(work)
        compile_check(sid, work, [*args, "node_modules/typescript/lib/_tsc.js", "--strict",
                                  "--noEmitOnError", "--skipLibCheck", "--target", "ES2022",
                                  "--module", "Node16", "--pretty", "false", "--types", "node",
                                  "--rootDir", "project", "--outDir", "output", *paths], "TS")
        paths = ["output/" + p[:-2] + "js" for p in files]
    else:
        for path in paths:
            if capture(sid, work, [*args, "--check", path])[0] != 0:
                raise Blocked("JavaScript syntax check failed: " + path)
    tests = [dest for name, dest in zip(files, paths) if languages.role(name) == "test"]
    # Every declared suite must actually execute a test, including async assertions.
    for test in tests:
        if capture(sid, work, [*args, "-e", RUN, test])[0] != 71:
            raise Blocked("node:test failed, skipped or empty: " + test)
    return bool(tests)


def image_id(value):
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", value):
        raise Blocked("expected full local image SHA-256")
    return value


def mono_tests(image, binary):
    # Local Linux engine only. No bind mounts, registry pulls, network or project commands.
    cmd = [DOCKER, "--host", "npipe:////./pipe/dockerDesktopLinuxEngine", "run", "--pull=never",
           "--rm", "-i", "--network=none", "--read-only", "--cap-drop=ALL",
           "--security-opt=no-new-privileges", "--user", "65534:65534", "--pids-limit", "48",
           "--memory=384m", "--cpus=1", "--tmpfs", "/tmp:rw,noexec,nosuid,size=32m",
           "--workdir=/tmp", "--env=HOME=/tmp", "--entrypoint=/usr/bin/timeout", image_id(image),
           "30", "/bin/sh", "-ec",
           "cat > tests.exe; /usr/bin/Xvfb :99 -nolisten tcp -noreset -screen 0 1280x800x24 & "
           "export DISPLAY=:99; for i in 1 2 3 4 5 6 7 8 9 10; do "
           "if test -S /tmp/.X11-unix/X99; then exec /usr/bin/mono tests.exe; fi; sleep 0.1; done; exit 125"]
    try:
        res = subprocess.run(cmd, input=binary, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             timeout=50, env={k: os.environ[k] for k in ("SYSTEMROOT", "TEMP", "TMP",
                                                                        "USERPROFILE") if k in os.environ})
    except (OSError, subprocess.TimeoutExpired):
        raise Blocked("Mono container unavailable or timed out") from None
    if res.returncode:
        raise Blocked("Mono container or console test failed: exit " + str(res.returncode))
    return True


def csharp_tests(sid, work, files):
    entry = [p for p, source in files.items() if re.search(r"\bstatic\s+int\s+Main\s*\(", source)]
    if len(entry) != 1 or languages.role(entry[0]) != "test":
        raise Blocked("include exactly one console test entry point: static int Main")
    args = [CSC, "/noconfig", "/nologo", "/langversion:5", "/codepage:65001", "/target:exe",
            "/out:tests.exe", *["/r:" + lib + ".dll" for lib in REFERENCES],
            *[str(work / "project" / path) for path in files]]
    compile_check(sid, work, args, "CS")
    binary = work / "tests.exe"
    if PIN.exists():
        if PIN.is_symlink() or not PIN.is_file() or PIN.stat().st_size > 128:
            raise Blocked("invalid local Mono setting")
        if not binary.is_file() or binary.is_symlink() or binary.stat().st_size > 4 * 1024 * 1024:
            raise Blocked("invalid C# test artifact")
        return mono_tests(PIN.read_text("ascii").strip(), binary.read_bytes())
    try:
        return capture(sid, work, [binary])[0] == 0
    except OSError as exc:
        if getattr(exc, "winerror", None) == 4551:
            raise Blocked("Windows policy blocked test EXE; configure isolated Mono tests") from None
        raise


def isolated(files):
    kind = languages.family(files)
    if not any(languages.role(p) == "test" for p in files):
        raise Blocked("no tests")
    with tempfile.TemporaryDirectory(prefix="band-check-") as root:
        work = Path(root) / "check"
        work.mkdir()
        with identity(work, package_temp=True) as sid:
            for path, text in files.items():
                dest = work / "project" / path
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(text.encode())
            if kind == "csharp":
                return csharp_tests(sid, work, files)
            if kind in ("javascript", "typescript"):
                return node_tests(sid, work, files, kind)
            raise Blocked("unsupported checker")


def ready(fn):
    try:
        fn()
        return True
    except (OSError, ValueError):
        return False


def status():
    node = ready(node_binary)
    return dict(javascript=node, typescript=node and ready(lambda: list(typescript_tools.archives())),
                csharp_compiler=CSC.is_file(), csharp_runner="mono-docker" if PIN.exists() else "appcontainer")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--mono-image", help="Pin the full sha256:... ID of an existing trusted local image")
    args = parser.parse_args()
    if args.mono_image:
        image_id(args.mono_image)
        PIN.parent.mkdir(exist_ok=True)
        if PIN.parent.is_junction() or PIN.parent.is_symlink():
            sys.exit("unsafe folder")
        with PIN.open("x", encoding="ascii") as output:
            output.write(args.mono_image)
    print(json.dumps(status()))
