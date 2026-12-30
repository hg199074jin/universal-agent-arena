"""CR-010: web input hardening — untrusted Content-Length, bounded SSE.

Covers: negative Content-Length (400), non-integer Content-Length (400),
conflicting duplicate Content-Length headers (400), chunked transfer encoding
(400), the bounded SSE concurrency limit (429 TOO_MANY_STREAMS) and SSE
session invalidation (logout closes an open stream immediately).
"""
import http.client
import json
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path

from arena.config import AgentConfig, default_config
from arena.web import handles
from arena.web.app import create_server, SSE_MAX_CONCURRENT_STREAMS


FAKE_AGENT = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "fake-cli" / "fake_agent.py"


class ContentLengthHardeningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "input.md").write_text("synthetic input\n")
        config = default_config()
        config.agents = {"claude": AgentConfig(command=str(FAKE_AGENT), enabled=True)}
        config_path = self.root / "web-config.json"
        config_path.write_text(json.dumps(config.to_dict()))
        self.input_handle = handles.register_handle(self.root, self.source, kind="input")["handle"]
        self.config_handle = handles.register_handle(self.root, config_path, kind="config")["handle"]
        self.server = create_server(self.root)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_port
        self.base = f"http://127.0.0.1:{self.port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.tmp.cleanup()

    def raw_exchange(self, headers, body=b"{}"):
        """POST /api/v1/session/exchange with fully controlled headers."""
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        connection.putrequest("POST", "/api/v1/session/exchange")
        connection.putheader("Host", f"127.0.0.1:{self.port}")
        connection.putheader("Content-Type", "application/json")
        connection.putheader("Origin", self.base)
        for key, value in headers:
            connection.putheader(key, value)
        connection.endheaders(message_body=body)
        response = connection.getresponse()
        raw = response.read()
        connection.close()
        try:
            data = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            data = {"raw": raw.decode(errors="replace")}
        return response.status, data

    def test_negative_content_length_is_rejected_400(self):
        status, data = self.raw_exchange([("Content-Length", "-5")])
        self.assertEqual(status, 400)
        self.assertEqual(data["error_code"], "INVALID_CONTENT_LENGTH")

    def test_non_integer_content_length_is_rejected_400(self):
        status, data = self.raw_exchange([("Content-Length", "abc")])
        self.assertEqual(status, 400)
        self.assertEqual(data["error_code"], "INVALID_CONTENT_LENGTH")

    def test_conflicting_duplicate_content_length_is_rejected_400(self):
        status, data = self.raw_exchange([("Content-Length", "2"), ("Content-Length", "9")])
        self.assertEqual(status, 400)
        self.assertEqual(data["error_code"], "INVALID_CONTENT_LENGTH")

    def test_chunked_transfer_encoding_is_rejected_400(self):
        status, data = self.raw_exchange(
            [("Transfer-Encoding", "chunked"), ("Content-Length", "2")]
        )
        self.assertEqual(status, 400)
        self.assertEqual(data["error_code"], "INVALID_CONTENT_LENGTH")

    def test_oversized_content_length_is_still_413(self):
        status, data = self.raw_exchange([("Content-Length", str(2 * 1024 * 1024))])
        self.assertEqual(status, 413)
        self.assertEqual(data["error_code"], "BODY_TOO_LARGE")


class SseHardeningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "input.md").write_text("synthetic input\n")
        config = default_config()
        config.agents = {"claude": AgentConfig(command=str(FAKE_AGENT), enabled=True)}
        config_path = self.root / "web-config.json"
        config_path.write_text(json.dumps(config.to_dict()))
        self.input_handle = handles.register_handle(self.root, self.source, kind="input")["handle"]
        self.config_handle = handles.register_handle(self.root, config_path, kind="config")["handle"]
        self.server = create_server(self.root)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_port
        self.base = f"http://127.0.0.1:{self.port}"
        self.cookie = None
        self.csrf = None
        self._connections = []
        self.login()
        self.run_id = self.create_run()

    def tearDown(self):
        for connection in self._connections:
            try:
                connection.close()
            except Exception:
                pass
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.tmp.cleanup()

    def request(self, method, path, body=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        payload = json.dumps(body) if body is not None else None
        headers = {"Content-Type": "application/json", "Origin": self.base}
        if self.cookie:
            headers["Cookie"] = self.cookie
        if self.csrf:
            headers["X-CSRF-Token"] = self.csrf
        connection.request(method, path, body=payload, headers=headers)
        response = connection.getresponse()
        raw = response.read()
        connection.close()
        try:
            data = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            data = {"raw": raw.decode(errors="replace")}
        return response.status, data

    def login(self):
        code = self.server.app.startup_code
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        connection.request(
            "POST", "/api/v1/session/exchange",
            body=json.dumps({"code": code, "landing_path": "/"}),
            headers={"Content-Type": "application/json", "Origin": self.base},
        )
        response = connection.getresponse()
        data = json.loads(response.read() or b"{}")
        self.cookie = response.getheader("Set-Cookie", "").split(";")[0]
        self.csrf = data["csrf_token"]
        connection.close()

    def create_run(self):
        status, data = self.request(
            "POST",
            "/api/v1/runs",
            {
                "task_text": "# Task\nReturn the required JSON.\n",
                "input_handle": self.input_handle,
                "config_ref": self.config_handle,
                "workspace_type": "Document",
                "create_key": "cr010-streams",
            },
        )
        assert status in {200, 201}, data
        return data["run_id"]

    def open_stream(self, run_id, last_event_id="0"):
        """Open a raw SSE connection (full socket control for EOF tests)."""
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=10)
        request = (
            f"GET /api/v1/runs/{run_id}/events HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{self.port}\r\n"
            f"Cookie: {self.cookie}\r\n"
            f"Origin: {self.base}\r\n"
            f"Last-Event-ID: {last_event_id}\r\n"
            "\r\n"
        ).encode()
        sock.sendall(request)
        self._connections.append(sock)
        return sock

    def read_until_headers_or_frame(self, sock, timeout=5.0):
        """Read until the stream produces data (headers = slot is held)."""
        sock.settimeout(0.5)
        deadline = time.time() + timeout
        buffer = b""
        while time.time() < deadline:
            try:
                chunk = sock.recv(4096)
            except (socket.timeout, TimeoutError):
                continue
            if not chunk:
                return buffer
            buffer += chunk
            if b"\r\n\r\n" in buffer or b"\n\n" in buffer.split(b"\r\n\r\n", 1)[-1]:
                return buffer
        raise AssertionError("no SSE response arrived in time")

    def test_saturated_stream_limit_returns_429(self):
        sockets = []
        try:
            for _ in range(SSE_MAX_CONCURRENT_STREAMS):
                sock = self.open_stream(self.run_id)
                sockets.append(sock)
                self.read_until_headers_or_frame(sock)
            connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
            connection.request(
                "GET",
                f"/api/v1/runs/{self.run_id}/events",
                headers={"Cookie": self.cookie, "Origin": self.base},
            )
            response = connection.getresponse()
            raw = response.read()
            connection.close()
            self.assertEqual(response.status, 429)
            self.assertEqual(json.loads(raw)["error_code"], "TOO_MANY_STREAMS")
        finally:
            for sock in sockets:
                sock.close()

    def test_sse_stream_closes_after_logout(self):
        sock = self.open_stream(self.run_id)
        self.read_until_headers_or_frame(sock)
        status, _ = self.request("POST", "/api/v1/session/logout", body={})
        self.assertEqual(status, 204)
        # CR-010: the open stream must close immediately (EOF), not run to its
        # 60s deadline.
        sock.settimeout(0.5)
        deadline = time.time() + 5
        closed = False
        buffer = b""
        while time.time() < deadline:
            try:
                chunk = sock.recv(4096)
            except (socket.timeout, TimeoutError):
                continue
            if not chunk:
                closed = True
                break
            buffer += chunk
        sock.close()
        self.assertTrue(closed, "SSE stream stayed open after logout")


if __name__ == "__main__":
    unittest.main()
