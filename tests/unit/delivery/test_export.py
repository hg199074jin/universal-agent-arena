"""BB04/BB-T11: same-source exports consistent; overwrite and injection refused."""
import tempfile
import unittest
import zipfile
from pathlib import Path

from arena.delivery.export import ExportError, export_delivery


DOC = {
    "delivery_id": "d1",
    "version": 1,
    "claims": [
        {"claim_id": "c1", "status": "included", "decision": {"reason": "support"}},
        {"claim_id": "c2", "status": "excluded"},
    ],
}


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name) / "out"

    def tearDown(self):
        self.tmp.cleanup()

    def test_word_excel_pdf_share_the_same_conclusions(self):
        word = export_delivery(DOC, output_dir=self.out, fmt="word")
        xlsx = export_delivery(DOC, output_dir=self.out, fmt="excel")
        pdf = export_delivery(DOC, output_dir=self.out, fmt="pdf")
        for record in (word, xlsx, pdf):
            self.assertEqual(record["delivery_id"], "d1")
            self.assertEqual(record["version"], 1)
        with zipfile.ZipFile(self.out / word["path"]) as archive:
            document = archive.read("word/document.xml").decode()
            self.assertIn("c1", document)
            self.assertIn("included", document)
        with zipfile.ZipFile(self.out / xlsx["path"]) as archive:
            sheet = archive.read("xl/worksheets/sheet1.xml").decode()
            self.assertIn("c1", sheet)
        html = (self.out / pdf["path"]).read_text()
        self.assertIn("c1", html)
        self.assertIn("included", html)

    def test_overwrite_refused_without_confirmation(self):
        export_delivery(DOC, output_dir=self.out, fmt="pdf")
        with self.assertRaises(ExportError) as ctx:
            export_delivery(DOC, output_dir=self.out, fmt="pdf")
        self.assertIn("overwrite", str(ctx.exception).lower())

    def test_formula_injection_refused(self):
        bad = {"delivery_id": "d2", "version": 1, "claims": [{"claim_id": "=SUM(A1)", "status": "included"}]}
        with self.assertRaises(ExportError) as ctx:
            export_delivery(bad, output_dir=self.out, fmt="pdf")
        self.assertIn("formula injection", str(ctx.exception))

    def test_unsupported_format_refused(self):
        with self.assertRaises(ExportError):
            export_delivery(DOC, output_dir=self.out, fmt="pptx")


if __name__ == "__main__":
    unittest.main()


class ExportRoundTripTests(unittest.TestCase):
    """BB04: exports round-trip through the same readers, carry the full claim
    columns in every format, refuse traversal/ratio overruns, and never claim
    a measured render status (D18: measurement BLOCKED)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name) / "out"

    def tearDown(self):
        self.tmp.cleanup()

    def test_word_excel_pdf_share_full_claim_columns(self):
        doc = {
            "delivery_id": "d3",
            "version": 1,
            "claims": [
                {
                    "claim_id": "c9",
                    "status": "included",
                    "statement": "Alpha owed 10",
                    "amount": "10",
                    "unit": "CNY",
                }
            ],
        }
        for fmt in ("word", "excel", "pdf"):
            record = export_delivery(doc, output_dir=self.out, fmt=fmt)
            self.assertNotEqual(record["render_status"], "measured")
            if fmt == "pdf":
                text = (self.out / record["path"]).read_text()
            else:
                with zipfile.ZipFile(self.out / record["path"]) as archive:
                    names = [name for name in archive.namelist() if name.endswith(".xml") and "rels" not in name]
                    text = "".join(archive.read(name).decode() for name in sorted(names))
            for column in ("c9", "included", "Alpha owed 10", "10CNY"):
                self.assertIn(column, text, f"{fmt} missing {column!r}")

    def test_word_round_trips_through_the_docx_reader(self):
        doc = {
            "delivery_id": "d4",
            "version": 1,
            "claims": [{"claim_id": "r1", "status": "included", "statement": "s1", "amount": "1", "unit": "CNY"}],
        }
        record = export_delivery(doc, output_dir=self.out, fmt="word")
        from arena.evidence.docx import read_docx

        parsed = read_docx(self.out / record["path"])
        self.assertTrue(parsed.ok)
        self.assertIn("r1", parsed.text)
        self.assertIn("included", parsed.text)

    def test_excel_round_trips_through_the_xlsx_reader(self):
        doc = {
            "delivery_id": "d5",
            "version": 1,
            "claims": [{"claim_id": "r2", "status": "included", "statement": "s2", "amount": "2", "unit": "CNY"}],
        }
        record = export_delivery(doc, output_dir=self.out, fmt="excel")
        from arena.evidence.formats import read_xlsx

        parsed = read_xlsx(self.out / record["path"])
        self.assertTrue(parsed.ok)
        self.assertIn("r2", parsed.text)

    def test_delivery_id_traversal_is_refused(self):
        doc = {"delivery_id": "../evil", "version": 1, "claims": []}
        with self.assertRaises(ExportError) as ctx:
            export_delivery(doc, output_dir=self.out, fmt="pdf")
        self.assertIn("delivery_id", str(ctx.exception))

    def test_ratio_overrun_is_refused_before_write(self):
        doc = {
            "delivery_id": "d6",
            "version": 1,
            "claims": [{"claim_id": "c1", "status": "x" * 4000}],
        }
        with self.assertRaises(ExportError) as ctx:
            export_delivery(doc, output_dir=self.out, fmt="pdf", source_bytes=10)
        self.assertIn("ratio", str(ctx.exception))
        self.assertFalse((self.out / "d6-v1.pdf").exists())
