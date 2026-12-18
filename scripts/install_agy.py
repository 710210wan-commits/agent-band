"""Opt-in installation of the pinned CLI through the same local HTTP CONNECT proxy."""
from hashlib import sha512
import http.client
import os
from pathlib import Path
import tempfile
from time import monotonic

from scripts import agy, clients, model_choices

HOST = "storage.googleapis.com"
URL = "/antigravity-public/antigravity-cli/1.5.32-6473668667244544/windows-x64/cli_windows_x64.exe"
SIZE = 310732544
TARGET = agy.ROOT / ".local/agy.exe"


def receive(response, stream, deadline):
    if response.status != 200 or response.getheader("Content-Length") != str(SIZE):
        raise ValueError("unexpected download")
    digest = sha512()
    remaining = SIZE
    while remaining:
        block = response.read1(min(remaining, 256 * 1024))
        if not block or monotonic() > deadline:
            raise ValueError("incomplete download")
        stream.write(block)
        digest.update(block)
        remaining -= len(block)
    if digest.hexdigest() != agy.DIGEST:
        raise ValueError("unexpected binary")


def install():
    model_choices.check_path(TARGET)
    if TARGET.exists() or agy.CLI != TARGET:
        raise FileExistsError("preserve existing installation")
    port = agy.endpoint()
    TARGET.parent.mkdir(exist_ok=True)
    connection = http.client.HTTPSConnection("127.0.0.1", port, timeout=25)
    connection.set_tunnel(HOST, 443)
    try:
        connection.request("GET", URL, headers={"Host": HOST})
        response = connection.getresponse()
        with tempfile.TemporaryDirectory(dir=TARGET.parent) as temp:
            candidate = Path(temp) / "agy.exe"
            with candidate.open("xb") as f:
                receive(response, f, monotonic() + 220)
            st = candidate.stat()
            if clients.publisher(candidate, st.st_size, st.st_mtime_ns) != "Google LLC":
                raise ValueError("unverified signature")
            agy.verify_cli(candidate)
            # Windows rename fails if a concurrent install already created the destination.
            os.rename(candidate, TARGET)
    finally:
        connection.close()
    return {"installed": True}
