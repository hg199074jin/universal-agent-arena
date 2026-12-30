"""BA02: generated negative fixtures must fail closed, not fabricate values."""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tests" / "fixtures" / "evidence"))

from gen_fixtures import build  # noqa: E402

from arena.evidence.formats import pdf_text, read_xlsx  # noqa: E402


class FixtureTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.paths = build(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_encrypted_pdf_is_unsupported(self):
        parsed = pdf_text(self.paths["encrypted.pdf"], page=1)
        self.assertEqual(parsed.parse_status, "unsupported")

    def test_scanned_pdf_is_unsupported(self):
        parsed = pdf_text(self.paths["scanned.pdf"], page=1)
        self.assertEqual(parsed.parse_status, "unsupported")

    def test_merged_xlsx_is_readable_without_fabricated_cells(self):
        parsed = read_xlsx(self.paths["merged.xlsx"], sheet=None, a1_range="A1:C3")
        self.assertTrue(parsed.ok)
        self.assertIn("merged payer", parsed.text)


if __name__ == "__main__":
    unittest.main()
