"""S27: real Office/PDF generation on a long synthetic Chinese document.

The document is generated through the shipped export path, independently
parsed (pandoc/openpyxl/pdftotext), structurally validated (officecli), and
rendered (Quick Look for docx/xlsx, pdftoppm for PDF). It is synthetic; actual
enterprise documents and a real Office installation are not required.

Artifacts are copied to docs/validation/phase-r-followup/office-v11/ so the
reviewer can inspect the exact files this run produced.
"""
import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from arena.delivery.export import export_delivery

REPO = Path(__file__).resolve().parents[2]
EVIDENCE = REPO / "docs" / "validation" / "phase-r-followup" / "office-v11"
LONG_TAIL = "长段落结束标记已核对"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _make_ready(out: Path, doc: dict) -> None:
    delivery_id = doc["delivery_id"]
    version = doc["version"]
    doc_dir = out / delivery_id
    doc_dir.mkdir(parents=True, exist_ok=True)
    json_text = json.dumps(doc, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    md_text = f"# Delivery {delivery_id} v{version}\n"
    (doc_dir / f"v{version}.json").write_text(json_text)
    (doc_dir / f"v{version}.md").write_text(md_text)
    (out / f"{delivery_id}-v{version}.json").write_text(json.dumps({
        "delivery_id": delivery_id,
        "version": version,
        "state": "READY",
        "artifact_hashes": {
            "json_file_sha256": _sha(json_text.encode()),
            "md_file_sha256": _sha(md_text.encode()),
        },
    }))


class LongOfficeBundleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.out = self.root / "deliveries"
        claims = []
        for index in range(1, 81):
            claims.append({
                "claim_id": f"C{index:03d}",
                "status": "included",
                "statement": (
                    f"第{index:03d}笔付款经核对合同与付款记录后确认存在差异，"
                    f"涉及金额 {1000 + index}.00 元，建议复核并整改。"
                ),
                "amount": f"{1000 + index}.00",
                "unit": "CNY",
            })
        claims.append({
            "claim_id": "C081",
            "status": "included",
            "statement": "这是一段用于验证长文本换行与多页排版的中文说明。" * 60 + LONG_TAIL,
            "amount": "9999.00",
            "unit": "CNY",
        })
        self.doc = {
            "delivery_id": "s27-long",
            "version": 1,
            "claims": claims,
            "body_claims": claims,
        }
        _make_ready(self.out, self.doc)
        self.records = {
            fmt: export_delivery(self.doc, output_dir=self.out, fmt=fmt)
            for fmt in ("word", "excel", "pdf")
        }

    def tearDown(self):
        self.tmp.cleanup()

    def _path(self, fmt: str) -> Path:
        return self.out / self.records[fmt]["path"]

    def test_office_packages_are_structurally_valid_and_parse_with_real_content(self):
        officecli = shutil.which("officecli")
        self.assertIsNotNone(officecli, "officecli is required for structural validation")
        for fmt in ("word", "excel"):
            proc = subprocess.run(
                [officecli, "validate", str(self._path(fmt))],
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("no errors", proc.stdout.lower())

        pandoc = shutil.which("pandoc")
        self.assertIsNotNone(pandoc, "pandoc is required to parse the Word export")
        word_text = subprocess.run(
            [pandoc, str(self._path("word")), "-f", "docx", "-t", "plain"],
            capture_output=True, text=True, check=True, timeout=60,
        ).stdout
        for needle in ("C001", "C080", "C081", "1080.00", "9999.00", LONG_TAIL):
            self.assertIn(needle, word_text, f"word lost {needle}")

        import openpyxl

        workbook = openpyxl.load_workbook(self._path("excel"), read_only=True)
        rows = list(workbook.active.iter_rows(values_only=True))
        workbook.close()
        self.assertEqual(len(rows), 82)  # header + 81 claims
        flat = " ".join(str(value) for row in rows for value in row if value is not None)
        for needle in ("C001", "C080", "C081", "1080.00", "9999.00", LONG_TAIL):
            self.assertIn(needle, flat, f"excel lost {needle}")

    def test_pdf_is_multi_page_text_extractable_and_font_is_reported(self):
        pdfinfo = shutil.which("pdfinfo")
        pdftotext = shutil.which("pdftotext")
        pdffonts = shutil.which("pdffonts")
        self.assertTrue(all((pdfinfo, pdftotext, pdffonts)), "poppler tools are required")
        info = subprocess.run(
            [pdfinfo, str(self._path("pdf"))], capture_output=True, text=True, check=True,
        ).stdout
        pages = int(next(line.split(":")[1] for line in info.splitlines() if line.startswith("Pages:")))
        self.assertGreaterEqual(pages, 5, f"long document produced only {pages} PDF pages")
        text = subprocess.run(
            [pdftotext, "-layout", str(self._path("pdf")), "-"],
            capture_output=True, text=True, check=True,
        ).stdout
        for needle in ("C001", "C080", "C081", "1080.00", "9999.00"):
            self.assertIn(needle, text, f"pdf lost {needle}")
        self.assertIn("长段落", text)
        fonts = subprocess.run(
            [pdffonts, str(self._path("pdf"))], capture_output=True, text=True, check=True,
        ).stdout
        self.assertIn("STSong-Light", fonts)
        self.assertIn("UniGB-UCS2-H", fonts)
        # The standard CJK font is not embedded: the text layer is the
        # deliverable and the export record says so, not a visual-fidelity claim.
        font_row = re.search(
            r"^STSong-Light\s+.*?UniGB-UCS2-H\s+(?P<emb>yes|no)\s+"
            r"(?P<sub>yes|no)\s+(?P<uni>yes|no)\b",
            fonts,
            re.MULTILINE,
        )
        self.assertIsNotNone(font_row, fonts)
        self.assertEqual(font_row.group("emb"), "no", "font embedding claim changed")
        self.assertEqual(font_row.group("uni"), "yes", "Unicode text layer must remain")

    def test_word_excel_and_pdf_actually_render_to_pixels(self):
        qlmanage = shutil.which("qlmanage")
        pdftoppm = shutil.which("pdftoppm")
        pdfinfo = shutil.which("pdfinfo")
        self.assertIsNotNone(qlmanage, "macOS Quick Look is unavailable")
        self.assertIsNotNone(pdftoppm, "pdftoppm is unavailable")
        self.assertIsNotNone(pdfinfo, "pdfinfo is unavailable")
        pdf_info = subprocess.run(
            [pdfinfo, str(self._path("pdf"))], capture_output=True, text=True, check=True,
        ).stdout
        pdf_pages = int(
            next(line.split(":")[1] for line in pdf_info.splitlines() if line.startswith("Pages:"))
        )
        render_dir = self.root / "render"
        render_dir.mkdir()
        rendered = {}
        for fmt, name in (("word", "word-preview.png"), ("excel", "excel-preview.png")):
            proc = subprocess.run(
                [qlmanage, "-t", "-s", "1200", "-o", str(render_dir), str(self._path(fmt))],
                capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            produced = render_dir / f"{self._path(fmt).name}.png"
            self.assertTrue(produced.is_file(), f"{fmt} produced no Quick Look render")
            self.assertGreater(produced.stat().st_size, 10_000, f"{fmt} render is blank")
            rendered[fmt] = produced
        for page in (1, 2):
            proc = subprocess.run(
                [pdftoppm, "-f", str(page), "-l", str(page), "-png", "-r", "90",
                 str(self._path("pdf")), str(render_dir / f"pdf-page-{page}")],
                capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
        pages = sorted(render_dir.glob("pdf-page-*.png"))
        self.assertEqual(len(pages), 2)
        self.assertTrue(all(page.stat().st_size > 5_000 for page in pages))

        # Persist the generated artifacts and renders as reviewable evidence.
        EVIDENCE.mkdir(parents=True, exist_ok=True)
        for fmt, name in (("word", "s27-long.docx"), ("excel", "s27-long.xlsx"), ("pdf", "s27-long.pdf")):
            shutil.copy2(self._path(fmt), EVIDENCE / name)
        for produced, name in (
            (rendered["word"], "word-preview.png"),
            (rendered["excel"], "excel-preview.png"),
            (pages[0], "pdf-page-1.png"),
            (pages[1], "pdf-page-2.png"),
        ):
            shutil.copy2(produced, EVIDENCE / name)
        (EVIDENCE / "render-status.json").write_text(json.dumps({
            "word": "quicklook_rendered",
            "excel": "quicklook_rendered",
            "pdf": "pdftoppm_rendered",
            "pdf_pages": pdf_pages,
            "pdf_font": "STSong-Light / UniGB-UCS2-H (not embedded; text layer authoritative)",
            "synthetic": True,
        }, indent=2) + "\n")


if __name__ == "__main__":
    unittest.main()
