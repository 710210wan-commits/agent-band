import io
import json
import os
import socket
import subprocess
import sys
import unittest
from queue import Queue
from threading import Event, Thread
from unittest.mock import patch

if sys.platform != "win32":
    raise unittest.SkipTest("Windows AppContainer bridge")

from scripts import agy, review


class BridgeTests(unittest.TestCase):
    def test_late_payload_cannot_follow_terminal_frame(self):
        from scripts.agy_bridge import HEADER, transport
        from unittest.mock import MagicMock
        reading, terminal, done = Event(), Event(), Event()

        class Sink(io.BytesIO):
            def write(self, data):
                length = super().write(data)
                if data == HEADER.pack(1, 0):
                    terminal.set()
                return length

        def receive(size):
            if reading.is_set():
                done.set()
                return b""
            reading.set()
            terminal.wait(2)
            return b"late"

        def reset(data):
            reading.wait(2)
            raise ConnectionResetError

        conn = MagicMock()
        conn.sendall.side_effect = reset
        conn.recv.side_effect = receive
        result = Sink()
        rd, wr = os.pipe()
        with os.fdopen(rd, "rb", 0) as reader, os.fdopen(wr, "wb", 0) as writer, \
                patch.object(socket, "create_connection", return_value=conn):
            worker = Thread(target=transport, args=([result, reader, None], ("127.0.0.1", 1), Queue(), []),
                            daemon=True)
            worker.start()
            try:
                writer.write(HEADER.pack(0, 4) + b"1234" + HEADER.pack(1, 1) + b"x")
                self.assertTrue(terminal.wait(3))
                self.assertTrue(done.wait(3))
            finally:
                writer.close()
                worker.join(2)
        self.assertEqual(result.getvalue(), HEADER.pack(1, 0))

    def test_large_status_streams_are_drained_with_bounded_capture(self):
        from scripts.agy_bridge import read_status
        code = "import sys;sys.stdout.buffer.write(b'x'*200000);sys.stderr.buffer.write(b'y'*200000)"
        with subprocess.Popen([sys.executable, "-I", "-S", "-c", code], stdin=-1, stdout=-1, stderr=-1) as proc:
            try:
                result = read_status(int(proc._handle), [proc.stdin, proc.stdout, proc.stderr], 4)
                self.assertEqual(result, (0, b"x"*4097, b"y"*4097))
            finally:
                if proc.poll() is None:
                    proc.kill()

    def test_reset_only_closes_affected_stream(self):
        from scripts.agy_bridge import HEADER, transport
        closed, delivered, stop = Event(), Event(), Event()

        class Upstream:
            def __init__(self, broken):
                self.broken = broken

            def recv(self, size):
                if self.broken:
                    raise ConnectionResetError
                stop.wait(3)
                return b""

            def sendall(self, data):
                if self.broken and closed.is_set():
                    raise BrokenPipeError
                if not self.broken and data == b"still alive":
                    delivered.set()

            def close(self):
                if self.broken:
                    closed.set()

            def settimeout(self, value):
                pass

        def frame(number, data):
            return HEADER.pack(number, len(data)) + data

        rd, wr = os.pipe()
        result, ready = io.BytesIO(), Queue()
        with os.fdopen(rd, "rb", 0) as reader, os.fdopen(wr, "wb", 0) as writer, \
                patch.object(socket, "create_connection", side_effect=[Upstream(True), Upstream(False)]):
            worker = Thread(target=transport, args=([result, reader, None], ("127.0.0.1", 1), ready, []),
                            daemon=True)
            worker.start()
            try:
                writer.write(frame(0, b"1234") + frame(1, b"first"))
                self.assertTrue(closed.wait(2))
                writer.write(frame(1, b"late") + frame(2, b"still alive"))
                self.assertTrue(delivered.wait(2))
            finally:
                stop.set()
                writer.close()
                worker.join(2)
            self.assertIn(frame(1, b""), result.getvalue())

    def test_diagnostic_filter_only_allows_oauth_and_cannot_expand_global_list(self):
        from scripts.agy_bridge import OAUTH
        from scripts.agy_proxy import relay
        with relay(0, allowed={OAUTH, "other.invalid"}) as server:
            self.assertEqual(server.allowed, {OAUTH})
            for domain in ("aicode.googleapis.com", "other.invalid", OAUTH + ".invalid"):
                with socket.create_connection(server.server_address, timeout=2) as client:
                    client.sendall(f"CONNECT {domain}:443 HTTP/1.1\r\n\r\n".encode())
                    self.assertIn(b"403", client.recv(512))
            self.assertEqual(server.destinations, [])

    def test_rejects_truncated_oversized_and_unbounded_frames(self):
        from scripts.agy_bridge import read_frame, HEADER
        self.assertEqual(read_frame(io.BytesIO(HEADER.pack(2, 2) + b"ok")), (2, b"ok"))
        for raw in (b"", HEADER.pack(65, 0), HEADER.pack(1, 65537), HEADER.pack(1, 1)):
            with self.assertRaises((ValueError, EOFError)):
                read_frame(io.BytesIO(raw))

    def test_host_sign_in_does_not_count_as_container_login(self):
        host = subprocess.CompletedProcess([], 0, "Signed in as private", "")
        with patch.object(agy, "invoke", return_value=(host, ["oauth2.googleapis.com"])) as invoke, \
                patch.object(agy, "endpoint", return_value=7897), \
                patch("scripts.agy_bridge.check_login", return_value=(True, "keyring_denied")), \
                patch.object(sys, "argv", ["agy.py", "bridge"]), patch("builtins.print") as out:
            self.assertEqual(agy.main(), 3)
            self.assertEqual(invoke.call_args.args, (["login", "--status"],))
            result = json.loads(out.call_args.args[0])
            self.assertTrue(result["host_signed_in"])
            self.assertTrue(result["isolated_https"])
            self.assertEqual(result["isolated_login"], "keyring_denied")
            self.assertFalse(result["eligible"])
            self.assertNotIn("private", str(result))

    def test_login_requires_its_own_oauth_route_and_positive_status(self):
        from scripts.agy_bridge import classify_login
        self.assertEqual(classify_login(0, b"Signed in", b"", []), "unverified")
        self.assertEqual(classify_login(0, b"Signed in", b"", ["oauth2.googleapis.com"]), "signed_in")
        self.assertEqual(classify_login(1, b"", b"keyring: Access is denied.", []), "keyring_denied")
        self.assertEqual(classify_login(0, b"Not signed in", b"", ["oauth2.googleapis.com"]), "unverified")

    def test_trio_identity_is_neon_high(self):
        self.assertEqual(review.seats_for("trio")["antigravity"], ("google", "gemini-4-neon-high"))
        self.assertEqual(review.seats_for("mock-trio"), review.seats_for("trio"))
        self.assertIn("gemini-4-neon-high", agy.arguments(agy.MODEL))

    @unittest.skipUnless(os.environ.get("TEAM_REVIEW_TEST_APPCONTAINER") == "1",
                         "requires Windows profile creation")
    def test_isolated_client_cannot_reach_an_unlisted_host(self):
        from scripts.agy_bridge import check_denial
        self.assertTrue(check_denial())
