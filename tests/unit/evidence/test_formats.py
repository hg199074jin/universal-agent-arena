"""BA02/BA-T03: format parsers are bounded, honest about coverage, distinguish cached/formula."""
import tempfile
import unittest
import zipfile
from pathlib import Path

from arena.evidence.formats import (
    MAX_PDF_PAGES,
    MAX_READ_LINES,
    MAX_READ_BYTES,
    ParsedRange,
    csv_reader,
    git_blob,
    pdf_text,
    read_markdown,
    read_text,
    read_xlsx,
)


class TextFormatTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_read_text_within_limits(self):
        path = self.root / "notes.md"
        path.write_text("\n".join(f"line {i}" for i in range(10)) + "\n")
        parsed = read_text(path, line_start=3, line_end=4)
        self.assertTrue(parsed.ok)
        self.assertEqual(parsed.parse_status, "parsed")
        self.assertIn("line 3", parsed.text)
        self.assertEqual(parsed.locator_payload["line_start"], 3)
        self.assertFalse(parsed.truncated)

    def test_read_text_truncates_rows_and_bytes(self):
        path = self.root / "big.txt"
        path.write_text("x" * (MAX_READ_BYTES + 100) + "\n" + "\n".join(f"row {i}" for i in range(MAX_READ_LINES + 10)) + "\n")
        parsed = read_text(path)
        self.assertTrue(parsed.truncated)
        self.assertLessEqual(len(parsed.text), MAX_READ_BYTES)
        self.assertTrue(any("truncat" in limitation.lower() for limitation in parsed.coverage_limitations))

    def test_read_text_missing_file_fails_closed(self):
        parsed = read_text(self.root / "missing.txt")
        self.assertFalse(parsed.ok)
        self.assertEqual(parsed.parse_status, "unsupported")

    def test_read_markdown_section_extraction(self):
        path = self.root / "doc.md"
        path.write_text("# Ledger\n\nIntro.\n\n## Rows\n\nrow one\nrow two\n")
        parsed = read_markdown(path, section="Rows")
        self.assertTrue(parsed.ok)
        self.assertIn("row one", parsed.text)
        self.assertEqual(parsed.locator_payload["section"], "Rows")
        parsed_all = read_markdown(path)
        self.assertIn("Intro.", parsed_all.text)


class CsvFormatTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.path = self.root / "payments.csv"
        self.path.write_text(" payer , amount\nalpha, 10\nbeta, 20\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_csv_rows_have_stable_hashes(self):
        import hashlib

        parsed = csv_reader(self.path, row_id="r2")
        self.assertTrue(parsed.ok)
        self.assertEqual(parsed.locator_payload["row_hash"], hashlib.sha256(parsed.excerpt_or_value.encode()).hexdigest())
        self.assertEqual(parsed.locator_payload["column_name"], None)

    def test_csv_out_of_range_row_is_rejected(self):
        parsed = csv_reader(self.path, row_id="r9")
        self.assertFalse(parsed.ok)

    def test_csv_column_value(self):
        parsed = csv_reader(self.path, row_id="r1", column_name="amount")
        self.assertTrue(parsed.ok)
        self.assertEqual(parsed.excerpt_or_value.strip(), "10")


class XlsxFormatTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.path = self._minimal_xlsx()

    def tearDown(self):
        self.tmp.cleanup()

    def _minimal_xlsx(self) -> Path:
        import xml.etree.ElementTree as ET

        path = self.root / "book.xlsx"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr(
                "[Content_Types].xml",
                '<?xml version="1.0"?><Types><Default Extension="rels" /><Default Extension="xml" /><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml" /></Types>',
            )
            archive.writestr(
                "_rels/.rels",
                '<?xml version="1.0"?><Relationships><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml" /></Relationships>',
            )
            archive.writestr(
                "xl/workbook.xml",
                '<?xml version="1.0"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheets><sheet name="Sheet1" sheetId="1" r:id="rId1" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" /></sheets></workbook>',
            )
            archive.writestr(
                "xl/_rels/workbook.xml.rels",
                '<?xml version="1.0"?><Relationships><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml" /></Relationships>',
            )
            archive.writestr(
                "xl/worksheets/sheet1.xml",
                '<?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1"><v>10</v></c></row><row r="2"><c r="A2" t="str"><f>SUM(B1:B1)</f><v>10</v></c><c r="B2"><v>20</v></c></row></sheetData></worksheet>',
            )
            archive.writestr("xl/sharedStrings.xml", '<?xml version="1.0"?><sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><si><t>payer</t></si></sst>')
        return path

    def test_xlsx_reads_shared_and_raw_cells(self):
        parsed = read_xlsx(self.path, sheet="Sheet1", a1_range="A1:B1")
        self.assertTrue(parsed.ok)
        self.assertIn("payer", parsed.text)
        self.assertIn("10", parsed.text)

    def test_xlsx_distinguishes_formula_cached_value(self):
        parsed = read_xlsx(self.path, sheet="Sheet1", a1_range="A2:B2", cell_kind="formula")
        self.assertTrue(parsed.ok)
        self.assertEqual(parsed.locator_payload.get("cell_kind"), "formula")
        self.assertIn("SUM(B1:B1)", parsed.text)

    def test_xlsx_compression_ratio_bomb_is_unsupported(self):
        import zipfile as zf

        path = self.root / "ratio-bomb.xlsx"
        with zf.ZipFile(path, "w", zf.ZIP_DEFLATED) as archive:
            archive.writestr(
                "xl/worksheets/sheet1.xml",
                '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
                + " " * (4 * 1024 * 1024)
                + '<row r="1"><c r="A1" t="inlineStr"><is><t>x</t></is></c></row></sheetData></worksheet>',
            )
        parsed = read_xlsx(path, sheet=None)
        self.assertFalse(parsed.ok)
        self.assertEqual(parsed.parse_status, "unsupported")
        self.assertTrue(any("compression ratio" in limitation for limitation in parsed.coverage_limitations))

    def test_xlsx_capped_members(self):
        import io
        import zipfile as zf

        path = self.root / "many.xlsx"
        with zf.ZipFile(path, "w") as archive:
            for index in range(2500):
                archive.writestr(f"padding-{index}.xml", "<p/>")
        parsed = read_xlsx(path, sheet="Sheet1")
        self.assertFalse(parsed.ok)
        self.assertEqual(parsed.parse_status, "unsupported")


class PdfFormatTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_pdf_text_extracts_literal_strings(self):
        import zlib

        path = self.root / "doc.pdf"
        content = b"BT (Hello PDF world) Tj ET"
        stream = zlib.compress(content)
        path.write_bytes(
            b"%PDF-1.4\n"
            + b"1 0 obj<</Type/Page>>endobj\n"
            + b"2 0 obj<</Length %d>>stream\n" % len(stream)
            + stream
            + b"\nendstream\nendobj\n"
            + b"trailer<<>>\n%%EOF"
        )
        parsed = pdf_text(path, page=1)
        self.assertTrue(parsed.ok)
        self.assertIn("Hello PDF world", parsed.text)

    def test_pdf_unsupported_when_no_literals(self):
        path = self.root / "scan.pdf"
        path.write_bytes(b"%PDF-1.4\n1 0 obj<</Type/Page/Contents 2 0 R>>endobj\ntrailer<<>>\n%%EOF")
        parsed = pdf_text(path, page=1)
        self.assertEqual(parsed.parse_status, "unsupported")

    def test_pdf_page_cap(self):
        path = self.root / "many.pdf"
        path.write_bytes(b"%PDF-1.4\n" + b"/Type/Page " * (MAX_PDF_PAGES + 1) + b"\n%%EOF")
        parsed = pdf_text(path, page=1)
        self.assertFalse(parsed.ok)
        self.assertEqual(parsed.parse_status, "unsupported")


class GitFormatTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        import subprocess

        self.repo = self.root / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "-C", str(self.repo), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.email", "t@t"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.name", "T"], check=True)
        (self.repo / "f.txt").write_text("one\ntwo\nthree\n")
        subprocess.run(["git", "-C", str(self.repo), "add", "f.txt"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-qm", "c"], check=True)
        self.commit = subprocess.run(["git", "-C", str(self.repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()

    def tearDown(self):
        self.tmp.cleanup()

    def test_git_blob_locator_is_content_bound(self):
        parsed = git_blob(self.repo, self.commit, "f.txt", line_start=2, line_end=2)
        self.assertTrue(parsed.ok)
        self.assertIn("two", parsed.text)
        self.assertEqual(parsed.locator_payload["commit"], self.commit)


if __name__ == "__main__":
    unittest.main()
