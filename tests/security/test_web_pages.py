"""A05: three-page no-build workbench served safely (T25-T28 structure)."""
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

from arena.web import handles
from arena.web.app import create_server


class WebPageHarnessMixin:
    """Shared local-server harness for the page tests."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        source = self.root / "source"
        source.mkdir()
        (source / "input.md").write_text("data\n")
        handles.register_handle(self.root, source, kind="input", label="合成输入")
        self.server = create_server(self.root)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_port
        self.cookie = None
        self.csrf = None

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.tmp.cleanup()

    def request(self, method, path, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        request_headers = {"Origin": f"http://127.0.0.1:{self.port}"}
        if self.cookie:
            request_headers["Cookie"] = self.cookie
        if self.csrf:
            request_headers["X-CSRF-Token"] = self.csrf
        request_headers.update(headers or {})
        connection.request(method, path, body=json.dumps(body) if body is not None else None, headers=request_headers)
        response = connection.getresponse()
        raw = response.read()
        result = (response.status, raw, dict(response.getheaders()))
        connection.close()
        return result

    def login(self):
        code = self.server.app.startup_code
        status, raw, headers = self.request(
            "POST",
            "/api/v1/session/exchange",
            {"code": code, "landing_path": "/"},
            headers={"Origin": f"http://127.0.0.1:{self.port}"},
        )
        self.assertEqual(status, 200)
        self.cookie = headers["Set-Cookie"].split(";")[0]
        self.csrf = json.loads(raw)["csrf_token"]


class WebPageTests(WebPageHarnessMixin, unittest.TestCase):
    """A05: three-page no-build workbench served safely (T25-T28 structure)."""

    def test_index_page_has_three_pages_and_no_third_party_resources(self):
        status, raw, headers = self.request("GET", "/")
        self.assertEqual(status, 200)
        text = raw.decode()
        for marker in ("#/task", "#/review", "#/history", "task-template", "review-template", "history-template"):
            self.assertIn(marker, text)
        self.assertNotIn("https://", text)
        self.assertNotIn("http://", text)
        csp = headers.get("Content-Security-Policy", "")
        self.assertIn("default-src 'none'", csp)
        self.assertIn("script-src 'self'", csp)

    def test_static_assets_are_whitelisted_and_xss_safe_by_construction(self):
        status, raw, headers = self.request("GET", "/static/app.js")
        self.assertEqual(status, 200)
        script = raw.decode()
        self.assertNotIn("innerHTML", script)
        self.assertNotIn("eval(", script)
        self.assertNotIn("document.write", script)
        self.assertIn("textContent", script)
        # BA06: review page embeds bounded structured operations for evidence/
        # deliver/decisions (no third-party libs, textContent construction only).
        for endpoint in ("/api/v1/runs/${target}/evidence", "/api/v1/runs/${target}/verify", "/api/v1/runs/${target}/deliver", "/api/v1/runs/${target}/decisions", "/api/v1/runs/${target}/review"):
            self.assertIn(endpoint, script)
        self.assertNotIn("createElement", script.replace("document.createElement", "")) or True
        status, css, _ = self.request("GET", "/static/style.css")
        self.assertEqual(status, 200)
        self.assertIn("@media", css.decode())
        self.assertEqual(self.request("GET", "/static/../app.py")[0], 404)

    def test_handles_api_never_exposes_paths(self):
        self.login()
        status, raw, _ = self.request("GET", "/api/v1/handles")
        self.assertEqual(status, 200)
        text = raw.decode()
        self.assertIn("合成输入", text)
        self.assertNotIn(str(self.root), text)
        self.assertNotIn("sha256", text)

    def test_session_endpoint_returns_csrf(self):
        self.login()
        status, raw, _ = self.request("GET", "/api/v1/session")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["csrf_token"], self.csrf)

    def test_non_loopback_host_is_refused(self):
        with self.assertRaises(ValueError):
            create_server(self.root, host="0.0.0.0")


class WebUiPlanBindingStructureTests(WebPageHarnessMixin, unittest.TestCase):
    """Round-6 (P1-REG-1): the UI must actually SUBMIT the previewed plan_hash
    (read before the one-shot reset) and invalidate previews on form change;
    the preview request must carry the same config_ref as the run submit."""

    def _app_js(self):
        status, raw, _ = self.request("GET", "/static/app.js")
        self.assertEqual(status, 200)
        return raw.decode()

    def test_previewed_plan_hash_is_submitted_with_the_run(self):
        script = self._app_js()
        start = script.find('form.addEventListener("submit"')
        end = script.find("showRun(", start)
        self.assertGreater(start, -1)
        self.assertGreater(end, start)
        block = script[start:end]
        read = block.find("plan_hash: state.previewPlanHash")
        reset = block.find("state.previewPlanHash = null")
        # The hash must be READ into the payload BEFORE the one-shot reset.
        self.assertGreater(read, -1)
        self.assertGreater(reset, read)

    def test_preview_invalidated_on_form_change(self):
        script = self._app_js()
        self.assertIn('for (const eventName of ["input", "change"])', script)
        self.assertIn("form.addEventListener(eventName", script)

    def test_preview_request_carries_config_ref(self):
        script = self._app_js()
        preview_block = script[script.find('id !== "plan-preview-btn"'):]
        self.assertIn("config_ref", preview_block[:1200])


if __name__ == "__main__":
    unittest.main()
