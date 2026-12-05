"""F10: seven-page final UI — every nav target has a template with real
content markers (not loading-only) and a wired route handler."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
INDEX = ROOT / "scripts" / "arena" / "web" / "static" / "index.html"
APP_JS = ROOT / "scripts" / "arena" / "web" / "static" / "app.js"

PAGES = {
    "task": ("#/task", "task-template", "create-form"),
    "review": ("#/review", "review-template", "review-heading"),
    "evidence": ("#/evidence", "evidence-template", "evidence-list"),
    "delivery": ("#/delivery", "delivery-template", "delivery-preview-panel"),
    "agents": ("#/agents", "agents-template", "agents-table"),
    "packs": ("#/packs", "packs-template", "packs-heading"),
    "history": ("#/history", "history-template", "history-body"),
}


class SevenPageStructureTests(unittest.TestCase):
    def test_nav_has_seven_targets(self):
        html = INDEX.read_text(encoding="utf-8")
        for page, (hash_link, _, _) in PAGES.items():
            self.assertIn(f'href="{hash_link}"', html, f"nav link missing: {page}")

    def test_every_page_has_content_markers(self):
        html = INDEX.read_text(encoding="utf-8")
        for page, (_, template_id, marker) in PAGES.items():
            self.assertIn(f'id="{template_id}"', html, f"template missing: {page}")
            start = html.index(f'id="{template_id}"')
            end = html.index("</template>", start)
            body = html[start:end]
            self.assertIn(marker, body, f"loading-only page: {page}")
            self.assertNotIn("加载中…</p>", body, f"placeholder-only page: {page}")

    def test_evidence_binds_named_sse_events(self):
        # P0-1: the SSE wire sends NAMED events (public_state/telemetry) —
        # the evidence page must bind listeners by name, never plain onmessage.
        js = APP_JS.read_text(encoding="utf-8")
        self.assertIn('addEventListener("public_state"', js)
        self.assertIn('addEventListener("telemetry"', js)
        self.assertNotIn("source.onmessage", js)  # default handler never fires
        # P2-7: auto-reconnect — the error handler must NOT close the stream
        self.assertNotIn("source.close()", js)

    def test_packs_page_binds_pack_hash(self):
        # P2-1: the packs table binds pack_hash — the response field
        # (dag_hash never exists server-side).
        js = APP_JS.read_text(encoding="utf-8")
        self.assertIn("pack.pack_hash || \"-\"", js)
        self.assertNotIn("pack.dag_hash", js)

    def test_packs_page_implements_preview_confirm_import(self):
        # S20: the page is a real two-step import flow, not a static table.
        html = INDEX.read_text(encoding="utf-8")
        for marker in ("pack-file", "pack-preview", "pack-confirm",
                       "pack-preview-panel", "pack-manifest-table",
                       "pack-permissions", "pack-warnings"):
            self.assertIn(f'id="{marker}"', html, marker)
        js = APP_JS.read_text(encoding="utf-8")
        for marker in ('mode: "preview"', 'mode: "confirm"', "confirm_token",
                       "pack_bytes_base64", "renderPreview", "verificationLabel",
                       "arena.pending_pack"):
            self.assertIn(marker, js, marker)
        # The chosen pack is handed to the real run form.
        self.assertIn("packSelect.value = pending", js)

    def test_html_document_well_formed(self):
        # P1-1 round-3: exactly ONE </html>, after </body>, at EOF — the
        # document must be parseable without browser error recovery.
        html = INDEX.read_text(encoding="utf-8")
        self.assertEqual(html.count("</html>"), 1)
        self.assertLess(html.index("</body>"), html.rindex("</html>"))
        self.assertTrue(html.rstrip().endswith("</html>"))

    def test_templates_live_inside_body(self):
        # P1-1: every template must sit before </body> — browsers recover from
        # out-of-body templates unpredictably; the document must be well-formed.
        html = INDEX.read_text(encoding="utf-8")
        last_template = html.rindex("</template>")
        body_close = html.index("</body>")
        self.assertLess(last_template, body_close)

    def test_app_js_wires_all_routes(self):
        js = APP_JS.read_text(encoding="utf-8")
        for page, (hash_link, _, _) in PAGES.items():
            self.assertIn(f'hash.startsWith("{hash_link}")', js, f"route missing: {page}")
        self.assertIn("renderEvidence", js)
        self.assertIn("renderDelivery", js)
        self.assertIn("renderAgents", js)
        self.assertIn("renderPacks", js)

    def test_history_page_renders_real_tables_not_only_json(self):
        # S17: profiles/leaderboard/trends must be rendered with denominators and
        # an expandable sample provenance — a raw JSON dump is not the UI.
        html = INDEX.read_text(encoding="utf-8")
        for element_id in ("cohort-cards", "profiles-body", "leaderboard-body",
                           "trends-body", "limitations-list"):
            self.assertIn(f'id="{element_id}"', html, f"missing container: {element_id}")
        js = APP_JS.read_text(encoding="utf-8")
        self.assertIn("function renderMetrics", js)
        self.assertIn("cohort.profiles", js)
        self.assertIn("profile.samples", js)
        self.assertIn("bucket.unknown_dimensions", js)
        self.assertIn("detailRow.hidden = !detailRow.hidden", js)


if __name__ == "__main__":
    unittest.main()
