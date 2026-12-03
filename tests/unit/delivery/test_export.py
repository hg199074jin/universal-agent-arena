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
