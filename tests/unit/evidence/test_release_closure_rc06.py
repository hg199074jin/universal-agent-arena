"""RC06 RED-GREEN: real XLSX/PDF evidence and bounded parsing.

On 5708fa4 ingest classified every non-CSV/MD/DOCX file as text and explicitly
deferred XLSX/PDF, so a real Excel/PDF audit never produced anchors or a
locatable citation. Readers also read whole files before checking limits and
called zlib.decompress without an output cap.
"""
from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from arena.delivery.export import _render_pdf
from arena.evidence.formats import (
    _load_xlsx_members,
    pdf_text,
    read_text,
    xlsx_cells,
)
from arena.evidence.ingest import ingest_snapshot
from arena.manifest import create_run
from arena.review.tools import EvidenceToolScope


def _xlsx(path: Path) -> None:
    try:
        from openpyxl import Workbook
    except ImportError:  # pragma: no cover - environment dependent
        raise unittest.SkipTest("openpyxl is not installed")
    workbook = Workbook()
    payments = workbook.active
    payments.title = "Payments"
    payments.append(["invoice", "amount"])
    payments.append(["INV001", 6000])
    payments.append(["INV002", 5835])
    payments["B4"] = "=B2-B3"
    summary = workbook.create_sheet("Summary")
    summary.append(["total", 165])
    workbook.save(path)


def _multi_page_pdf(path: Path) -> None:
    claims = []
    for index in range(60):
        statement = f"CLAIM-{index:03d} synthetic payment fact"
        if index == 12:
            statement = "SECOND-PAGE-ONLY 3800 paid once"
        claims.append({
            "claim_id": f"c{index}",
            "status": "included",
            "statement": statement,
            "amount": str(100 + index),
            "evidence_refs": [{"anchor_id": "A1", "excerpt": "paid"}],
        })
    path.write_bytes(_render_pdf({
        "delivery_id": "pdf-fixture",
        "version": 1,
        "body_claims": claims,
    }))


class Rc06IngestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.run = create_run(self.root, task_sha256="a" * 64, workspace_type="Document")
        self.workspace = self.run.run_dir / "workspaces" / "claude" / "input"
        self.workspace.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def _ingest(self):
        return ingest_snapshot(self.run.run_dir, self.workspace)

    def test_xlsx_is_ingested_as_real_sheet_and_cell_anchors(self):
        _xlsx(self.workspace / "payments.xlsx")
        snapshot = self._ingest()
        files = {record["relative_path"]: record for record in snapshot.manifest["files"]}
        record = files["payments.xlsx"]
        self.assertEqual(record["type"], "xlsx")
        self.assertEqual(record["parse_status"], "parsed")
        self.assertEqual(set(record["sheets"]), {"Payments", "Summary"})
        anchors = [
            anchor for anchor in snapshot.anchors.values()
            if anchor["locator_type"] == "xlsx" and anchor["locator_payload"]["sheet"] == "Payments"
        ]
        by_cell = {anchor["locator_payload"]["cell"]: anchor for anchor in anchors}
        self.assertEqual(by_cell["B2"]["excerpt_or_value"], "6000")
        self.assertEqual(by_cell["B3"]["excerpt_or_value"], "5835")
        # A formula with no cached value is recorded as a formula, never a
        # fabricated computed amount.
        formula = by_cell["B4"]
        self.assertEqual(formula["locator_payload"]["cell_kind"], "formula")
        self.assertIn("B2-B3", formula["excerpt_or_value"])
        self.assertNotIn("165", formula["excerpt_or_value"])

    def test_xlsx_read_range_returns_the_exact_cell(self):
        _xlsx(self.workspace / "payments.xlsx")
        snapshot = self._ingest()
        record = next(
            item for item in snapshot.manifest["files"]
            if item["relative_path"] == "payments.xlsx"
        )
        scope = EvidenceToolScope.for_run(self.run.run_dir, run_id=self.run.run_dir.name)
        result = scope.call("read_range", {
            "run_id": self.run.run_dir.name,
            "file_id": record["file_id"],
            "locator_type": "xlsx",
            "locator_payload": {"sheet": "Payments", "cell": "B2", "cell_kind": "raw"},
        })
        self.assertEqual(result["excerpt"], "6000")
        self.assertEqual(result["locator_payload"]["cell"], "B2")

    def test_pdf_ingest_has_real_page_locators(self):
        _multi_page_pdf(self.workspace / "audit.pdf")
        snapshot = self._ingest()
        record = next(
            item for item in snapshot.manifest["files"]
            if item["relative_path"] == "audit.pdf"
        )
        self.assertEqual(record["type"], "pdf")
        self.assertEqual(record["parse_status"], "parsed")
        self.assertGreaterEqual(record["page_count"], 2)
        page_anchors = {
            anchor["locator_payload"]["page"]: anchor
            for anchor in snapshot.anchors.values()
            if anchor["locator_type"] == "pdf"
        }
        self.assertGreaterEqual(len(page_anchors), 2)
        matching = [
            page for page, anchor in page_anchors.items()
            if "SECOND-PAGE-ONLY" in (anchor["excerpt_or_value"] or "")
        ]
        self.assertEqual(len(matching), 1)
        self.assertEqual(matching[0], 2)

    def test_pdf_page_read_range_matches_the_anchor(self):
        _multi_page_pdf(self.workspace / "audit.pdf")
        snapshot = self._ingest()
        record = next(
            item for item in snapshot.manifest["files"]
            if item["relative_path"] == "audit.pdf"
        )
        scope = EvidenceToolScope.for_run(self.run.run_dir, run_id=self.run.run_dir.name)
        result = scope.call("read_range", {
            "run_id": self.run.run_dir.name,
            "file_id": record["file_id"],
            "locator_type": "pdf",
            "locator_payload": {"page": 2},
        })
        self.assertIn("SECOND-PAGE-ONLY", result["excerpt"])

    def test_scanned_pdf_without_text_is_honestly_unsupported(self):
        (self.workspace / "scan.pdf").write_bytes(
            b"%PDF-1.4\\n1 0 obj << /Type /Page /Parent 2 0 R >> endobj\\n"
            b"2 0 obj << /Type /Pages /Kids [1 0 R] /Count 1 >> endobj\\n"
            b"trailer << /Root 2 0 R >>\\n%%EOF\\n"
        )
        parsed = pdf_text(self.workspace / "scan.pdf", page=1)
        self.assertFalse(parsed.ok)
        self.assertIn("OCR", " ".join(parsed.coverage_limitations))
        snapshot = self._ingest()
        record = next(
            item for item in snapshot.manifest["files"]
            if item["relative_path"] == "scan.pdf"
        )
        self.assertEqual(record["parse_status"], "unsupported")
        self.assertFalse(
            [anchor for anchor in snapshot.anchors.values()
             if anchor["locator_type"] == "pdf"]
        )

    def test_xlsx_member_size_is_checked_before_decompression(self):
        bomb = self.workspace / "bomb.xlsx"
        with zipfile.ZipFile(bomb, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("xl/worksheets/sheet1.xml", b"\0" * (33 * 1024 * 1024))
        with mock.patch.object(zipfile.ZipFile, "open", side_effect=AssertionError("decompressed")):
            members, problem = _load_xlsx_members(bomb)
        self.assertEqual(members, {})
        self.assertIsNotNone(problem)
        self.assertIn("exceeds", " ".join(problem.coverage_limitations))

    def test_text_read_stops_at_the_byte_cap_without_reading_the_whole_file(self):
        large = self.workspace / "huge.txt"
        with large.open("wb") as handle:
            handle.truncate(8 * 1024 * 1024)
        original = Path.read_bytes

        def forbidden(self):
            raise AssertionError(f"read_bytes on {self}")

        with mock.patch.object(Path, "read_bytes", forbidden):
            parsed = read_text(large)
        self.assertTrue(parsed.ok)
        self.assertTrue(parsed.truncated)
        self.assertLessEqual(len(parsed.text), 64 * 1024)
        self.assertTrue(original)  # keep the reference explicit

    def test_xlsx_formula_cells_expose_cached_values_separately(self):
        _xlsx(self.workspace / "payments.xlsx")
        cells = xlsx_cells(self.workspace / "payments.xlsx", sheet="Payments")
        self.assertTrue(cells.ok)
        by_ref = {cell["ref"]: cell for cell in cells.locator_payload["cells"]}
        self.assertEqual(by_ref["B4"]["kind"], "formula")
        self.assertEqual(by_ref["B4"]["value"], "")


if __name__ == "__main__":
    unittest.main()
