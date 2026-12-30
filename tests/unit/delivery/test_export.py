"""BB04/S23: exports come from a READY, hash-verified delivery artifact.

Every test builds the same on-disk shape the real pipeline produces: a version
record in ``deliveries/<id>-v<N>.json`` and the validated ``v<N>.json``/``v<N>.md``
artifacts under ``deliveries/<id>/``. Formats are checked by reading the bytes
back (zip XML, text-PDF text layer), not by trusting the renderer.
"""
import hashlib
import json
import re
import tempfile
import unittest
import zipfile
import zlib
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


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def make_ready(out: Path, doc: dict, *, state: str = "READY", md_text: str | None = None) -> None:
    """Write the validated artifact + version record the exporter must verify."""
    out.mkdir(parents=True, exist_ok=True)
    delivery_id = str(doc["delivery_id"])
    version = int(doc["version"])
    doc_dir = out / delivery_id
    doc_dir.mkdir(parents=True, exist_ok=True)
    json_text = json.dumps(doc, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    md = md_text if md_text is not None else f"# Delivery {delivery_id} v{version}\n"
    (doc_dir / f"v{version}.json").write_bytes(json_text.encode("utf-8"))
    (doc_dir / f"v{version}.md").write_bytes(md.encode("utf-8"))
    record = {
        "delivery_id": delivery_id,
        "version": version,
        "state": state,
        "artifact_hashes": {
            "json_file_sha256": _sha(json_text.encode("utf-8")),
            "md_file_sha256": _sha(md.encode("utf-8")),
        },
    }
    (out / f"{delivery_id}-v{version}.json").write_text(
        json.dumps(record, indent=2, sort_keys=True) + "\n"
    )


def pdf_text_layer(path: Path) -> str:
    """Decode the PDF's hex Tj strings (UniGB-UCS2-H == UTF-16BE codes)."""
    data = path.read_bytes()
    texts: list[str] = []
    for match in re.finditer(rb"stream\r?\n", data):
        end = data.find(b"endstream", match.end())
        if end < 0:
            continue
        raw = data[match.end():end]
        try:
            content = zlib.decompress(raw)
        except zlib.error:
            content = raw  # text-PDF streams are stored uncompressed
        for literal in re.finditer(rb"<([0-9A-Fa-f]+)>\s*Tj", content):
            texts.append(bytes.fromhex(literal.group(1).decode("ascii")).decode("utf-16-be"))
    return "\n".join(texts)


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.out = Path(self.tmp.name) / "out"
        make_ready(self.out, DOC)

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
        text = pdf_text_layer(self.out / pdf["path"])
        self.assertIn("c1", text)
        self.assertIn("included", text)

    def test_word_and_excel_bytes_are_reproducible(self):
        """Same document -> same OOXML bytes/hash (fixed ZIP timestamps)."""
        first = Path(self.tmp.name) / "first"
        second = Path(self.tmp.name) / "second"
        make_ready(first, DOC)
        make_ready(second, DOC)
        for fmt, member in (("word", "word/document.xml"), ("excel", "xl/worksheets/sheet1.xml")):
            left = export_delivery(DOC, output_dir=first, fmt=fmt)
            right = export_delivery(DOC, output_dir=second, fmt=fmt)
            left_bytes = (first / left["path"]).read_bytes()
            right_bytes = (second / right["path"]).read_bytes()
            self.assertEqual(hashlib.sha256(left_bytes).hexdigest(),
                             hashlib.sha256(right_bytes).hexdigest(), fmt)
            with zipfile.ZipFile(first / left["path"]) as archive:
                self.assertIn(member, archive.namelist())
                self.assertEqual(archive.getinfo(member).date_time, (1980, 1, 1, 0, 0, 0))

    def test_overwrite_refused_without_confirmation(self):
        export_delivery(DOC, output_dir=self.out, fmt="pdf")
        with self.assertRaises(ExportError) as ctx:
            export_delivery(DOC, output_dir=self.out, fmt="pdf")
        self.assertIn("overwrite", str(ctx.exception).lower())

    def test_formula_injection_refused(self):
        bad = {"delivery_id": "d2", "version": 1, "claims": [{"claim_id": "=SUM(A1)", "status": "included"}]}
        make_ready(self.out, bad)
        with self.assertRaises(ExportError) as ctx:
            export_delivery(bad, output_dir=self.out, fmt="pdf")
        self.assertIn("formula injection", str(ctx.exception))

    def test_unsupported_format_refused(self):
        with self.assertRaises(ExportError):
            export_delivery(DOC, output_dir=self.out, fmt="pptx")

    # -- S23: readiness gates ------------------------------------------------ #
    def test_a_draft_version_is_refused(self):
        draft_dir = Path(self.tmp.name) / "draft"
        draft = {"delivery_id": "d2", "version": 1, "claims": []}
        make_ready(draft_dir, draft, state="DRAFT")
        with self.assertRaises(ExportError) as ctx:
            export_delivery(draft, output_dir=draft_dir, fmt="pdf")
        self.assertIn("not READY", str(ctx.exception))
        self.assertFalse((draft_dir / "d2-v1.pdf").exists())

    def test_a_superseded_version_is_refused(self):
        (self.out / "d1-v1-superseded.json").write_text('{"state": "SUPERSEDED"}\n')
        with self.assertRaises(ExportError) as ctx:
            export_delivery(DOC, output_dir=self.out, fmt="word")
        self.assertIn("superseded", str(ctx.exception))

    def test_a_tampered_artifact_is_refused(self):
        artifact = self.out / "d1" / "v1.json"
        artifact.write_text(artifact.read_text().replace("support", "invented"))
        with self.assertRaises(ExportError) as ctx:
            export_delivery(DOC, output_dir=self.out, fmt="pdf")
        self.assertIn("changed since validation", str(ctx.exception))

    def test_export_renders_the_verified_artifact_not_the_caller_dict(self):
        # The in-memory dict is stale/tampered after validation; only the signed
        # artifact may reach the export.
        stale = json.loads(json.dumps(DOC))
        stale["claims"][0]["claim_id"] = "injected"
        record = export_delivery(stale, output_dir=self.out, fmt="excel")
        with zipfile.ZipFile(self.out / record["path"]) as archive:
            sheet = archive.read("xl/worksheets/sheet1.xml").decode()
        self.assertIn("c1", sheet)
        self.assertNotIn("injected", sheet)

    def test_markdown_and_json_exports_copy_the_verified_bytes(self):
        for fmt, suffix in (("markdown", ".md"), ("json", ".json")):
            record = export_delivery(DOC, output_dir=self.out, fmt=fmt)
            exported = (self.out / record["path"]).read_bytes()
            source = (self.out / "d1" / f"v1{suffix}").read_bytes()
            self.assertEqual(exported, source)
            self.assertEqual(record["sha256"], _sha(source))


class ExportRoundTripTests(unittest.TestCase):
    """BB04: exports round-trip through the same readers, carry the full claim
    columns in every format, refuse traversal/ratio overruns, and never claim
    a measured render status."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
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
        make_ready(self.out, doc)
        for fmt in ("word", "excel", "pdf"):
            record = export_delivery(doc, output_dir=self.out, fmt=fmt)
            self.assertNotEqual(record["render_status"], "measured")
            if fmt == "pdf":
                text = pdf_text_layer(self.out / record["path"])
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
        make_ready(self.out, doc)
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
        make_ready(self.out, doc)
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
        make_ready(self.out, doc)
        with self.assertRaises(ExportError) as ctx:
            export_delivery(doc, output_dir=self.out, fmt="pdf", source_bytes=10)
        self.assertIn("ratio", str(ctx.exception))
        self.assertFalse((self.out / "d6-v1.pdf").exists())


class ExportSanitizeTests(unittest.TestCase):
    """CR-016: signed amounts / bullets / CRLF prose export; formula triggers
    stay refused in XLSX cells and ``=``/``@`` stay refused in prose formats."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.out = Path(self.tmp.name) / "out"

    def tearDown(self):
        self.tmp.cleanup()

    def _ready_doc(self, delivery_id: str, claim: dict) -> dict:
        doc = {"delivery_id": delivery_id, "version": 1, "claims": [claim]}
        make_ready(self.out, doc)
        return doc

    def test_negative_amount_and_percent_export_in_every_format(self):
        claim = {
            "claim_id": "c-neg",
            "status": "included",
            "statement": "本期调减 -5000.00 元",
            "amount": "-5000.00",
            "unit": "CNY",
        }
        doc = self._ready_doc("neg-amount", claim)
        for fmt in ("word", "excel", "pdf"):
            record = export_delivery(doc, output_dir=self.out, fmt=fmt)
            if fmt == "pdf":
                text = pdf_text_layer(self.out / record["path"])
            else:
                with zipfile.ZipFile(self.out / record["path"]) as archive:
                    text = "".join(
                        archive.read(name).decode()
                        for name in sorted(archive.namelist())
                        if name.endswith(".xml")
                    )
            self.assertIn("-5000.00", text, f"{fmt} lost the signed amount")

    def test_percent_and_bullet_prose_export_in_word_and_pdf(self):
        claim = {
            "claim_id": "c-bullet",
            "status": "included",
            "statement": "+12% 增长\n- bullet line",
            "amount": "1",
        }
        doc = self._ready_doc("bullet-prose", claim)
        for fmt in ("word", "pdf"):
            record = export_delivery(doc, output_dir=self.out, fmt=fmt)
            if fmt == "pdf":
                text = pdf_text_layer(self.out / record["path"])
            else:
                with zipfile.ZipFile(self.out / record["path"]) as archive:
                    text = archive.read("word/document.xml").decode()
            self.assertIn("+12%", text, f"{fmt} lost signed prose")
            self.assertIn("- bullet line", text, f"{fmt} lost the bullet line")

    def test_crlf_prose_is_normalized_not_refused(self):
        claim = {"claim_id": "c-crlf", "status": "included", "statement": "line1\r\nline2\rline3"}
        doc = self._ready_doc("crlf-prose", claim)
        for fmt in ("word", "excel", "pdf"):
            record = export_delivery(doc, output_dir=self.out, fmt=fmt)
            if fmt == "pdf":
                text = pdf_text_layer(self.out / record["path"])
            elif fmt == "word":
                with zipfile.ZipFile(self.out / record["path"]) as archive:
                    text = archive.read("word/document.xml").decode()
            else:
                with zipfile.ZipFile(self.out / record["path"]) as archive:
                    text = archive.read("xl/worksheets/sheet1.xml").decode()
            self.assertIn("line1", text)
            self.assertIn("line3", text)
        from arena.delivery.export import _sanitize

        self.assertEqual(_sanitize("line1\r\nline2"), "line1\nline2")

    def test_negative_amount_reaches_xlsx_cells(self):
        from arena.delivery.export import _claim_cells

        claim = {"claim_id": "c1", "status": "included", "amount": "-5000.00", "unit": "元"}
        cells = _claim_cells(claim, spreadsheet=True)
        self.assertEqual(cells[3], "-5000.00元")
        self.assertEqual(_claim_cells({"claim_id": "c2", "amount": "+12%"}, spreadsheet=True)[3], "+12%")

    def test_formula_triggers_are_still_refused_in_xlsx_cells(self):
        from arena.delivery.export import _claim_cells

        for value in ("=CMD|'!A0", "=1+1", "@SUM(A1)", "+cmd|'!A0", "-cmd|'!A0", "+1+1"):
            claim = {"claim_id": "c1", "status": "included", "statement": value}
            with self.assertRaises(ExportError, msg=value):
                _claim_cells(claim, spreadsheet=True)

    def test_equals_and_at_triggers_stay_refused_in_prose_formats(self):
        from arena.delivery.export import _sanitize

        for value in ("=CMD|'!A0", "=1+1", "@SUM(A1)"):
            with self.assertRaises(ExportError, msg=value):
                _sanitize(value)
            with self.assertRaises(ExportError, msg=value):
                _sanitize(value, spreadsheet=True)
        # control characters and NUL stay refused in both modes
        for value in ("bad\x00null", "bad\x01bell"):
            with self.assertRaises(ExportError, msg=value):
                _sanitize(value)
            with self.assertRaises(ExportError, msg=value):
                _sanitize(value, spreadsheet=True)

    def test_signed_prose_is_refused_in_xlsx_but_allowed_in_word(self):
        from arena.delivery.export import _sanitize

        # A non-numeric "-..." string is a formula risk in a CELL (refused) and
        # harmless in prose (allowed).
        self.assertEqual(_sanitize("- bullet line"), "- bullet line")
        with self.assertRaises(ExportError):
            _sanitize("- bullet line", spreadsheet=True)
        with self.assertRaises(ExportError):
            _sanitize("+cmd|'!A0", spreadsheet=True)


if __name__ == "__main__":
    unittest.main()
