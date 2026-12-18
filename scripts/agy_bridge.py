"""AppContainer-local HTTP proxy transport to the existing Google CONNECT filter."""
from contextlib import contextmanager
from hashlib import file_digest
from pathlib import Path
from queue import Empty, Queue
import shutil
import socket
from struct import Struct
import tempfile
from threading import Lock, Thread

from scripts.agy_isolation import SYS, finish, identity, process, run
from scripts.agy_proxy import relay

NODE_HASH = "58e74bf02fc5bbacc41dcb8bef089961cd5bddd37830b87784e4fc624d145d1f"
HEADER = Struct("!II")
OAUTH = "oauth2.googleapis.com"


def read_exact(stream, size):
    parts = bytearray()
    while len(parts) < size:
        chunk = stream.read(size - len(parts))
        if not chunk:
            raise EOFError
        parts.extend(chunk)
    return bytes(parts)


def read_frame(stream):
    number, length = HEADER.unpack(read_exact(stream, HEADER.size))
    if number > 64 or length > 65536:
        raise ValueError("invalid proxy frame")
    return number, read_exact(stream, length)


def transport(channels, address, ready, failed):
    writer, reader, _ = channels
    lock = Lock()
    state = Lock()
    connections = {}
    closed = set()

    def send(number, data):
        with lock:
            # A reset may have retired this stream while recv was returning.
            # Check inside the same write lock used for the terminal frame.
            with state:
                if data and number in closed:
                    return
            pending = memoryview(HEADER.pack(number, len(data)) + data)
            while pending:
                count = writer.write(pending)
                if not count:
                    raise EOFError
                pending = pending[count:]

    def retire(number, notify=True):
        with state:
            if number in closed:
                return
            closed.add(number)
            conn = connections.pop(number, None)
        if conn:
            conn.close()
        if notify:
            try:
                send(number, b"")
            except (OSError, EOFError, ValueError):
                failed.append(True)

    def receive(number, conn):
        try:
            while chunk := conn.recv(65536):
                send(number, chunk)
        except (OSError, EOFError, ValueError):
            pass
        finally:
            retire(number)

    try:
        number, raw = read_frame(reader)
        if number or not raw.isdigit() or not 0 < int(raw) <= 65535:
            raise ValueError("invalid relay port")
        ready.put(int(raw))
        while True:
            number, chunk = read_frame(reader)
            if not number:
                raise ValueError("invalid stream")
            if not chunk:
                retire(number, notify=False)
                continue
            with state:
                if number in closed:
                    continue  # late frames cannot reopen a retired stream
                conn = connections.get(number)
                if conn is None and len(connections) >= 16:
                    raise ValueError("too many streams")
            try:
                if conn is None:
                    # Only the host filter selects any upstream destination.
                    conn = socket.create_connection(address, timeout=3)
                    with state:
                        connections[number] = conn
                    conn.settimeout(140)
                    Thread(target=receive, args=(number, conn), daemon=True).start()
                conn.sendall(chunk)
            except OSError:
                retire(number)
    except (OSError, EOFError, ValueError):
        failed.append(True)
        ready.put(None)
    finally:
        with state:
            active = list(connections)
        for number in active:
            retire(number, notify=False)


@contextmanager
def bridge(sid, work, upstream):
    binary = work / "node.exe"
    node = shutil.which("node.exe")
    if not node or not Path(node).is_absolute():
        raise OSError("missing Node runtime")
    shutil.copyfile(node, binary)
    with binary.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != NODE_HASH:
            raise OSError("unexpected Node runtime")
    source = Path(__file__).with_suffix(".cjs").read_text("utf8")
    ready, failed = Queue(), []
    with relay(upstream, allowed={OAUTH}) as server:
        with process(sid, work, [binary, "-e", source], pipes=True) as (_, channels):
            worker = Thread(target=transport, args=(channels, server.server_address, ready, failed), daemon=True)
            worker.start()
            try:
                port = ready.get(timeout=8)
            except Empty:
                raise TimeoutError("relay start timeout") from None
            if not port:
                raise OSError("relay did not start")
            yield port, server
            if failed:
                raise OSError("relay failed")
        worker.join(2)


def classify_login(code, stdout, stderr, routes):
    diagnostic = stderr.lower()
    if b"keyring" in diagnostic and b"access is denied" in diagnostic:
        return "keyring_denied"
    if (code == 0 and OAUTH in routes and not stderr.strip()
            and stdout.strip().lower().split()[:2] == [b"signed", b"in"]
            and b"authentication required" not in stdout.lower()):
        return "signed_in"
    return "unverified"


def read_status(handle, streams, timeout):
    streams[0].close()
    captured = [None, None]

    def drain(index, pipe):
        data = bytearray()
        try:
            while chunk := pipe.read(16384):
                data.extend(chunk[:4097 - len(data)])
            captured[index] = bytes(data)
        except (OSError, ValueError):
            pass  # Missing output must fail closed.

    workers = [Thread(target=drain, args=(i, pipe), daemon=True)
               for i, pipe in enumerate(streams[1:])]
    for worker in workers:
        worker.start()
    code = finish(handle, timeout)
    for worker in workers:
        worker.join(2)
    if None in captured:
        raise OSError("incomplete login status")
    return code, *captured


def check_login(cli, verify, upstream):
    """Two separate filter instances prevent the TLS test from attesting login."""
    verify(cli)
    with tempfile.TemporaryDirectory(prefix="team-isolation-") as temp:
        work = Path(temp) / "inside"
        work.mkdir()
        with identity(work) as sid:
            source = Path(__file__).with_name("agy_tls.cjs").read_text("utf8")
            with bridge(sid, work, upstream) as (port, server):
                with process(sid, work, [work / "node.exe", "-e", source, str(port)]) as (handle, _):
                    code = finish(handle, 20)
                if code or server.blocked or OAUTH not in server.destinations:
                    return False, "not_checked"
            binary = work / "agy.exe"
            shutil.copyfile(cli, binary)
            verify(binary)
            with bridge(sid, work, upstream) as (port, server):
                with process(sid, work, [binary, "login", "--status"], pipes=True,
                             proxy=port) as (handle, streams):
                    code, stdout, stderr = read_status(handle, streams, 35)
                if server.blocked or max(len(stdout), len(stderr)) > 4096:
                    return True, "unverified"
                return True, classify_login(code, stdout, stderr, server.destinations)


def check_denial():
    # No upstream is needed to reject an unlisted domain.
    with tempfile.TemporaryDirectory(prefix="team-isolation-") as temp:
        work = Path(temp) / "inside"
        work.mkdir()
        with identity(work) as sid, bridge(sid, work, 0) as (port, server):
            code = run(sid, work, [SYS / "curl.exe", "-q", "--proxy", f"http://127.0.0.1:{port}",
                                   "--max-time", "5", "--silent", "https://denied.invalid/"])
            return code != 0 and server.blocked and not server.destinations
