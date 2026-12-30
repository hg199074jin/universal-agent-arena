"""Phase R / R18: browser DOM harness (structure-level contract + live runbook).

Headless-runnable DOM contract: the served document exposes all seven page
templates and app.js wires every hash route — what a real browser renders.
Live browser evidence (Playwright MCP): docs/validation/phase-r/r18-dom-runbook.md
records the real Chromium drive (seven templates present, routing works,
console clean apart from favicon 404).
"""
import json
import tempfile
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
INDEX = ROOT / "scripts" / "arena" / "web" / "static" / "index.html"
APP_JS = ROOT / "scripts" / "arena" / "web" / "static" / "app.js"

PAGES = ("task", "review", "evidence", "delivery", "agents", "packs", "history")


class R18DomContractTests(unittest.TestCase):
    def test_served_document_exposes_all_seven_templates(self):
        html = INDEX.read_text(encoding="utf-8")
        for page in PAGES:
            self.assertIn(f'id="{page}-template"', html, f"template missing: {page}")

    def test_app_js_wires_every_route(self):
        js = APP_JS.read_text(encoding="utf-8")
        for page in PAGES:
            self.assertIn(f'hash.startsWith("#/{page}")', js, f"route missing: {page}")

    def test_live_server_serves_the_document(self):
        # The real Web server must serve the DOM contract over HTTP.
        from arena.web.app import create_server
        import threading

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            server = create_server(Path(tmp))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{server.server_port}/", timeout=10
                ) as response:
                    html = response.read().decode()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)
        for page in PAGES:
            self.assertIn(f'id="{page}-template"', html, f"served template missing: {page}")

    def test_r18_live_browser_runbook_exists(self):
        runbook = Path(__file__).resolve().parents[3] / "docs" / "validation" / "phase-r" / "r18-dom-runbook.md"
        self.assertTrue(runbook.is_file(), "R18 live-browser runbook missing")
        text = runbook.read_text(encoding="utf-8")
        self.assertIn("seven templates", text.lower())


if __name__ == "__main__":
    unittest.main()
