"""Local CONNECT relay to the launcher's mixed port. No TLS or content logging."""
from contextlib import contextmanager
from select import select
import re
import socket
import socketserver
from threading import Thread

DESTINATIONS = frozenset((
    "oauth2.googleapis.com", "daily-cloudcode-pa.googleapis.com", "aicode.googleapis.com",
    "lh3.googleusercontent.com", "play.googleapis.com", "www.googleapis.com",
    "antigravity-cli-auto-updater-974169037036.us-central1.run.app",
))


class Tunnel(socketserver.BaseRequestHandler):
    def handle(self):
        client = self.request
        client.settimeout(8)
        try:
            header = bytearray()
            while b"\r\n\r\n" not in header and len(header) < 16384:
                chunk = client.recv(4096)
                if not chunk:
                    return
                header.extend(chunk)
            match = re.fullmatch(rb"CONNECT ([a-zA-Z0-9.-]+):443 HTTP/1\.[01]",
                                 header.split(b"\r\n", 1)[0])
            if not match or not header.endswith(b"\r\n\r\n"):
                return
            host = match[1].decode("ascii").lower()
            if host not in self.server.allowed:
                self.server.blocked = True
                client.sendall(b"HTTP/1.1 403 Forbidden\r\n\r\n")
                return
            # Never resolve the remote service here or connect without the upstream.
            with socket.create_connection(("127.0.0.1", self.server.upstream), timeout=12) as proxy:
                proxy.sendall(f"CONNECT {host}:443 HTTP/1.1\r\nHost: {host}:443\r\n\r\n".encode())
                response = bytearray()
                while b"\r\n\r\n" not in response and len(response) < 16384:
                    part = proxy.recv(4096)
                    if not part:
                        return
                    response.extend(part)
                if not re.match(rb"HTTP/1\.[01] 200\b", response):
                    return
                client.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
                notified = False
                while True:
                    readable, _, _ = select([client, proxy], [], [], 140)
                    if not readable:
                        return
                    for source in readable:
                        data = source.recv(65536)
                        if not data:
                            return
                        (proxy if source is client else client).sendall(data)
                        if source is proxy and not notified:
                            self.server.destinations.append(host)
                            notified = True
        except OSError:
            return


@contextmanager
def relay(upstream, *, allowed=DESTINATIONS):
    with socketserver.ThreadingTCPServer(("127.0.0.1", 0), Tunnel) as server:
        server.daemon_threads = True
        server.upstream = upstream
        server.allowed = DESTINATIONS.intersection(allowed)
        server.destinations = []
        server.blocked = False
        thread = Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()
