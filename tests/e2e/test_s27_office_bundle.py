"""S27: real Office/PDF generation on a long synthetic Chinese document.

The document is generated through the shipped export path, independently
parsed (pandoc/openpyxl/pdftotext), structurally validated (officecli), and
rendered (Quick Look for docx/xlsx, pdftoppm for PDF). It is synthetic; actual
enterprise documents and a real Office installation are not required.

When ``ARENA_S27_EVIDENCE_DIR`` is set, artifacts are copied there; otherwise
they are written to a temporary directory under the test root so running the
test never dirties the repository tree.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from arena.delivery.export import export_delivery

LONG_TAIL = "长段落结束标记已核对"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class _OfficeRenderer:
    """Render a docx/xlsx to a PNG through whatever real renderer this host has.

    macOS has Quick Look (qlmanage). Windows has no built-in thumbnail CLI, so
    the render goes through LibreOffice (headless docx→pdf) and then poppler's
    pdftoppm — still a real layout render, never a stub. The ``kind`` attribute
    is recorded in the evidence file so a reviewer can tell which engine drew
    the pixels.
    """

    def __init__(self, out_dir: Path, kind: str, command: str) -> None:
        self.out_dir = out_dir
        self.kind = kind
        self.command = command

    def __call__(self, path: Path) -> Path:
        if self.kind == "quicklook":
            proc = subprocess.run(
                [self.command, "-t", "-s", "1200", "-o", str(self.out_dir), str(path)],
                capture_output=True, text=True, timeout=120,
            )
            if proc.returncode != 0:
                raise AssertionError(proc.stderr)
            return self.out_dir / f"{path.name}.png"
        pdf = self.out_dir / f"{path.stem}.pdf"  # LibreOffice keeps the source stem
        # A private profile: a shared LibreOffice profile is locked by any
        # other instance (including a stale one), which turns a valid render
        # into a spurious non-zero exit.
        profile = (self.out_dir / "lo-profile").as_uri()
        proc = subprocess.run(
            [self.command, f"-env:UserInstallation={profile}",
             "--headless", "--convert-to", "pdf",
             "--outdir", str(self.out_dir), str(path)],
            capture_output=True, text=True, timeout=180,
        )
        if proc.returncode != 0 or not pdf.is_file():
            raise AssertionError(f"soffice render failed: {proc.stdout}{proc.stderr}")
        pdftoppm = shutil.which("pdftoppm")
        if pdftoppm is None:
            raise unittest.SkipTest("pdftoppm is required to rasterise the LibreOffice PDF")
        stem = self.out_dir / f"{path.stem}-office"
        proc = subprocess.run(
            [pdftoppm, "-f", "1", "-l", "1", "-png", "-r", "110", "-scale-to", "1200",
             str(pdf), str(stem)],
            capture_output=True, text=True, timeout=120,
        )
        if proc.returncode != 0:
            raise AssertionError(proc.stderr)
        produced = sorted(self.out_dir.glob(f"{path.stem}-office*.png"))
        if not produced:
            raise AssertionError(f"no page image for {path.name}")
        return produced[0]


def _office_renderer(out_dir: Path) -> _OfficeRenderer:
    qlmanage = shutil.which("qlmanage")
    if qlmanage:
        return _OfficeRenderer(out_dir, "quicklook", qlmanage)
    for name in ("soffice", "libreoffice", "zcode-soffice"):
        command = shutil.which(name)
        if command:
            return _OfficeRenderer(out_dir, "libreoffice", command)
    raise unittest.SkipTest(
        "no Office renderer available (need macOS qlmanage or LibreOffice soffice)"
    )


def _make_ready(out: Path, doc: dict) -> None:
    delivery_id = doc["delivery_id"]
    version = doc["version"]
    doc_dir = out / delivery_id
    doc_dir.mkdir(parents=True, exist_ok=True)
    json_text = json.dumps(doc, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    md_text = f"# Delivery {delivery_id} v{version}\n"
    # UTF-8 + LF on every platform: the recorded hashes are of these strings,
    # and Windows text mode would write CRLF (and the locale codec).
    (doc_dir / f"v{version}.json").write_text(json_text, encoding="utf-8", newline="\n")
    (doc_dir / f"v{version}.md").write_text(md_text, encoding="utf-8", newline="\n")
    record = {
        "delivery_id": delivery_id,
        "version": version,
        "state": "READY",
        "artifact_hashes": {
            "json_file_sha256": _sha(json_text.encode()),
            "md_file_sha256": _sha(md_text.encode()),
        },
    }
    (out / f"{delivery_id}-v{version}.json").write_text(
        json.dumps(record), encoding="utf-8", newline="\n"
    )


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
        self.assertTrue(all((pdfinfo, pdftotext)), "poppler pdfinfo/pdftotext are required")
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
        if pdffonts:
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
        else:
            # Poppler's pdffonts is not part of every toolchain (it is absent
            # from the Windows bundle, which ships pdfinfo/pdftotext/pdftoppm).
            # The export writes font dictionaries uncompressed, so the same
            # three facts are provable straight from the file bytes.
            raw = self._path("pdf").read_bytes()
            self.assertIn(b"STSong-Light", raw, "base font changed")
            self.assertIn(b"UniGB-UCS2-H", raw, "Unicode encoding changed")
            self.assertNotIn(b"/FontFile", raw, "the standard CJK font must not be embedded")

    def test_word_excel_and_pdf_actually_render_to_pixels(self):
        pdftoppm = shutil.which("pdftoppm")
        pdfinfo = shutil.which("pdfinfo")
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
        renderer, rendered = _office_renderer(render_dir), {}
        for fmt in ("word", "excel"):
            produced = renderer(self._path(fmt))
            self.assertTrue(produced.is_file(), f"{fmt} produced no render")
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

        # Persist generated artifacts to an explicit evidence dir or temp dir.
        evidence_dir = (
            Path(os.environ["ARENA_S27_EVIDENCE_DIR"])
            if os.environ.get("ARENA_S27_EVIDENCE_DIR")
            else self.root / "office-v11"
        )
        evidence_dir.mkdir(parents=True, exist_ok=True)
        for fmt, name in (("word", "s27-long.docx"), ("excel", "s27-long.xlsx"), ("pdf", "s27-long.pdf")):
            shutil.copy2(self._path(fmt), evidence_dir / name)
        for produced, name in (
            (rendered["word"], "word-preview.png"),
            (rendered["excel"], "excel-preview.png"),
            (pages[0], "pdf-page-1.png"),
            (pages[1], "pdf-page-2.png"),
        ):
            shutil.copy2(produced, evidence_dir / name)
        (evidence_dir / "render-status.json").write_text(json.dumps({
            "word": f"{renderer.kind}_rendered",
            "excel": f"{renderer.kind}_rendered",
            "pdf": "pdftoppm_rendered",
            "pdf_pages": pdf_pages,
            "pdf_font": "STSong-Light / UniGB-UCS2-H (not embedded; text layer authoritative)",
            "synthetic": True,
        }, indent=2) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    unittest.main()
