"""CR-028: the Web workbench actually serves the IPv6 loopback (`--host ::1`).

``::1`` was on the loopback allowlist but the server class was AF_INET-only,
so the documented host raised socket.gaierror; Host checks and the startup
URL also ignored the bracketed IPv6 form.
"""
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

from arena.web.app import create_server, issue_startup_url


class IPv6LoopbackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        (self.root / "input").mkdir()
        self.server = create_server(self.root, host="::1")
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_port

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.tmp.cleanup()

    def test_ipv6_server_binds_and_startup_url_brackets_the_literal(self):
        url = issue_startup_url(self.server)
        self.assertIn(f"http://[::1]:{self.port}/#code=", url)

    def test_bracketed_ipv6_host_is_allowed(self):
        connection = http.client.HTTPConnection("::1", self.port, timeout=10)
        connection.request("GET", "/api/v1/runs", headers={"Host": f"[::1]:{self.port}"})
        response = connection.getresponse()
        connection.close()
        # 401 (no session yet) proves the Host check PASSED.
        self.assertEqual(response.status, 401)

    def test_non_allowed_host_is_denied_on_ipv6(self):
        connection = http.client.HTTPConnection("::1", self.port, timeout=10)
        connection.request("GET", "/api/v1/runs", headers={"Host": "evil.example"})
        response = connection.getresponse()
        payload = json.loads(response.read().decode())
        connection.close()
        self.assertEqual(response.status, 403)
        self.assertEqual(payload["error_code"], "HOST_DENIED")


if __name__ == "__main__":
    unittest.main()
