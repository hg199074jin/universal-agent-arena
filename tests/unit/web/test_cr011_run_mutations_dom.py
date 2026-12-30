"""CR-011: the Task page's Run Cancel / Slot Cancel / Slot Replay buttons must
send ``expected_version`` in the POST body.

The strict CAS contract (R02) requires expected_version on every run
mutation; the buttons used to send ``body: "{}"`` and failed with
422 MISSING_EXPECTED_VERSION. showRun now tracks status.version from the
status poll and refreshes it right before each mutation.

This is a source-level DOM contract (R18 style): the JS is asserted
statically so the harness needs no browser; live-browser evidence lives in
docs/validation/phase-r/r18-dom-runbook.md.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
APP_JS = ROOT / "scripts" / "arena" / "web" / "static" / "app.js"

MUTATION_ENDPOINTS = (
    "/api/v1/runs/${runId}/cancel",
    "/api/v1/runs/${runId}/slots/${slot}/cancel",
    "/api/v1/runs/${runId}/slots/${slot}/replay",
)


def showrun_source() -> str:
    js = APP_JS.read_text(encoding="utf-8")
    match = re.search(r"async function showRun\(runId\) \{.*?\n\}", js, re.DOTALL)
    assert match, "showRun function not found in app.js"
    return match.group(0)


class RunMutationDomContractTests(unittest.TestCase):
    def test_showrun_tracks_version_from_status_poll(self):
        source = showrun_source()
        self.assertIn("let runVersion = 0;", source)
        self.assertIn("runVersion = Number(status.version || 0);", source)

    def test_every_run_mutation_sends_expected_version(self):
        source = showrun_source()
        for endpoint in MUTATION_ENDPOINTS:
            self.assertIn(
                f"postWithVersion(`{endpoint}`)",
                source,
                f"mutation not routed through postWithVersion: {endpoint}",
            )

    def test_postwithversion_refreshes_then_sends_expected_version(self):
        source = showrun_source()
        # Refresh right before the mutation, then send the strict CAS body.
        self.assertIn("await api(`/api/v1/runs/${runId}`);", source)
        self.assertIn("JSON.stringify({ expected_version: version })", source)

    def test_showrun_never_posts_an_empty_body(self):
        source = showrun_source()
        self.assertNotIn('body: "{}"', source)

    def test_whole_app_has_no_empty_body_run_mutation(self):
        js = APP_JS.read_text(encoding="utf-8")
        for endpoint in MUTATION_ENDPOINTS:
            for match in re.finditer(re.escape(endpoint), js):
                call_site = js[max(0, match.start() - 120):match.end() + 120]
                self.assertNotIn(
                    'body: "{}"',
                    call_site,
                    f"empty-body POST to run mutation endpoint: {endpoint}",
                )


if __name__ == "__main__":
    unittest.main()
