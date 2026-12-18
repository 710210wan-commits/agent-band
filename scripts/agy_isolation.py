"""Windows AppContainer launcher and local capability checks."""
from contextlib import contextmanager, ExitStack
import ctypes as ct
from ctypes import wintypes as wt
import os
import msvcrt
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import tempfile

from scripts.winjob import job_limits, close, kernel

SYS = Path(os.environ["SYSTEMROOT"]) / "System32"
P = wt.LPVOID
SIZE = ct.c_size_t


class Capabilities(ct.Structure):
    _fields_ = [("sid", P), ("capabilities", P), ("count", wt.DWORD), ("reserved", wt.DWORD)]


class Startup(ct.Structure):
    _fields_ = [("cb", wt.DWORD), ("reserved", P), ("desktop", P), ("title", P),
                ("fields", wt.DWORD * 8), ("show", wt.WORD), ("reserved_size", wt.WORD),
                ("reserved_ptr", P), ("stdin", wt.HANDLE), ("stdout", wt.HANDLE),
                ("stderr", wt.HANDLE), ("attributes", P)]


class ProcessInfo(ct.Structure):
    _fields_ = [("process", wt.HANDLE), ("thread", wt.HANDLE),
                ("pid", wt.DWORD), ("tid", wt.DWORD)]


def api(dll, name, args, result=wt.BOOL):
    fn = getattr(dll, name)
    fn.argtypes = args
    fn.restype = result
    return fn


userenv = ct.WinDLL("userenv", use_last_error=True)
create_profile = api(userenv, "CreateAppContainerProfile",
                     [wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, P, wt.DWORD, P], ct.c_long)
delete_profile = api(userenv, "DeleteAppContainerProfile", [wt.LPCWSTR], ct.c_long)
string_sid = api(ct.WinDLL("advapi32", use_last_error=True), "ConvertSidToStringSidW", [P, P])
free_sid = api(ct.WinDLL("advapi32"), "FreeSid", [P], P)
free_string = api(kernel, "LocalFree", [P], P)
initialize = api(kernel, "InitializeProcThreadAttributeList", [P, wt.DWORD, wt.DWORD, P])
update = api(kernel, "UpdateProcThreadAttribute", [P, wt.DWORD, SIZE, P, SIZE, P, P])
delete = api(kernel, "DeleteProcThreadAttributeList", [P], None)
launch = api(kernel, "CreateProcessW", [wt.LPCWSTR, wt.LPWSTR, P, P, wt.BOOL,
                                       wt.DWORD, P, wt.LPCWSTR, P, P])
wait = api(kernel, "WaitForSingleObject", [wt.HANDLE, wt.DWORD], wt.DWORD)
exit_code = api(kernel, "GetExitCodeProcess", [wt.HANDLE, P])


def require(ok):
    if not ok:
        raise ct.WinError(ct.get_last_error())


@contextmanager
def identity(folder, *, package_temp=False):
    # Only delete the random profile we created successfully. No loopback exemption.
    sid = P()
    name = "TeamReview." + secrets.token_hex(12)
    hr = create_profile(name, name, "Temporary isolation check", None, 0, ct.byref(sid))
    if hr:
        raise OSError(hr, "Cannot create AppContainer profile")
    label = wt.LPWSTR()
    try:
        require(string_sid(sid, ct.byref(label)))
        subprocess.run([SYS / "icacls.exe", folder, "/grant", f"*{label.value}:(OI)(CI)(M)"],
                       check=True, capture_output=True, timeout=5)
        if package_temp:
            (folder / "Packages" / name.lower() / "AC" / "Temp").mkdir(parents=True)
        yield sid
    finally:
        free_string(label)
        free_sid(sid)
        hr = delete_profile(name)
        if hr:
            raise OSError(hr, "Cannot remove temporary AppContainer profile", name)


@contextmanager
def process(sid, work, argv, *, pipes=False, proxy=None, framework_compile=False):
    # Windows attaches the Job and capability-free AppContainer at process creation.
    # Legacy Framework csc invokes the system resource compiler CVTRES.EXE.
    if framework_compile and Path(argv[0]) != SYS.parent / "Microsoft.NET/Framework64/v4.0.30319/csc.exe":
        raise ValueError("unexpected compiler")
    with job_limits(2 if framework_compile else 1) as job, ExitStack() as parent, ExitStack() as child:
        values = [(0x20009, Capabilities(sid)), (0x2000D, wt.HANDLE(job))]
        startup = Startup(cb=ct.sizeof(Startup))
        channels = []
        if pipes:
            handles = []
            for name in ("stdin", "stdout", "stderr"):
                rd, wr = os.pipe()
                if name == "stdin":
                    outer, inner = os.fdopen(wr, "wb", 0), os.fdopen(rd, "rb", 0)
                else:
                    outer, inner = os.fdopen(rd, "rb", 0), os.fdopen(wr, "wb", 0)
                channels.append(parent.enter_context(outer))
                child.enter_context(inner)
                handle = msvcrt.get_osfhandle(inner.fileno())
                os.set_handle_inheritable(handle, True)
                setattr(startup, name, handle)
                handles.append(handle)
            startup.fields[7] = 0x100  # STARTF_USESTDHANDLES
            values.append((0x20002, (wt.HANDLE * 3)(*handles)))  # exact inherited handle list
        length = SIZE()
        initialize(None, len(values), 0, ct.byref(length))
        attrs = ct.create_string_buffer(length.value)
        require(initialize(attrs, len(values), 0, ct.byref(length)))
        info = ProcessInfo()
        try:
            for key, value in values:
                require(update(attrs, 0, key, ct.byref(value), ct.sizeof(value), None, None))
            startup.attributes = ct.addressof(attrs)
            env = dict(SYSTEMROOT=SYS.parent, WINDIR=SYS.parent, PATH=SYS,
                       TEMP=work, TMP=work, USERPROFILE=work, HOME=work,
                       APPDATA=work, LOCALAPPDATA=work)
            if proxy is not None:
                url = f"http://127.0.0.1:{int(proxy)}"
                env.update(HTTP_PROXY=url, HTTPS_PROXY=url, ALL_PROXY=url, NO_PROXY="localhost,127.0.0.1,::1")
            block = ct.create_unicode_buffer("".join(f"{k}={env[k]}\0" for k in sorted(env)))
            cmd = ct.create_unicode_buffer(subprocess.list2cmdline(argv))
            flags = subprocess.CREATE_NO_WINDOW | 0x400 | 0x80000  # Unicode env, extended startup
            require(launch(str(argv[0]), cmd, None, None, pipes, flags, block, str(work),
                           ct.byref(startup), ct.byref(info)))
        finally:
            delete(attrs)
        close(info.thread)
        try:
            child.close()
            yield info.process, channels
        finally:
            if wait(info.process, 0) == 258:
                terminate = api(kernel, "TerminateJobObject", [wt.HANDLE, wt.UINT])
                terminate(job, 3)
                wait(info.process, 3000)
            close(info.process)


def finish(handle, seconds):
    if wait(handle, int(seconds * 1000)) != 0:
        raise TimeoutError("AppContainer wait failed")
    result = wt.DWORD()
    require(exit_code(handle, ct.byref(result)))
    return result.value


def run(sid, work, argv):
    with process(sid, work, argv) as (handle, _):
        return finish(handle, 10)


def check(*, with_cli=False):
    with tempfile.TemporaryDirectory(prefix="team-isolation-") as temp:
        root = Path(temp)
        work = root / "inside"
        work.mkdir()
        with identity(work) as sid:
            inside, outside = work / "source", root / "sentinel"
            inside.write_bytes(secrets.token_bytes(32))
            outside.write_bytes(secrets.token_bytes(32))
            def curl(url, dest):
                return run(sid, work, [SYS / "curl.exe", "-q", "--silent", "--noproxy", "*",
                                       "--max-time", "2", "--output", dest, url])
            target = work / "copy"
            good = curl(inside.as_uri(), target)
            read = curl(outside.as_uri(), work / "leak")
            write = curl(inside.as_uri(), root / "outside")
            with socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                listener.listen(2)
                port = listener.getsockname()[1]
                listener.settimeout(2)
                with socket.create_connection(("127.0.0.1", port), timeout=2):
                    listener.accept()[0].close()
                connect = curl(f"http://127.0.0.1:{port}/", work / "local")
                listener.settimeout(.1)
                try:
                    listener.accept()[0].close()
                    reachable = True
                except TimeoutError:
                    reachable = False if connect in (7, 28) else None
            facts = dict(eligible=False, inside_copy=good == 0 and target.read_bytes() == inside.read_bytes(),
                         outside_read_denied=read == 37 and not (work / "leak").exists(),
                         outside_write_denied=write == 23 and not (root / "outside").exists(),
                         relay_reachable=reachable, curl_codes=[good, read, write, connect])
            if with_cli:
                from scripts.agy import CLI, verify_cli
                verify_cli()
                binary = work / "agy.exe"
                shutil.copyfile(CLI, binary)
                verify_cli(binary)
                facts["version_exit"] = run(sid, work, [binary, "--version"])
            return facts
