"""BB01/BB-T01: DOCX reader is bounded, honest, and wired into ingest anchors."""
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from arena.evidence.docx import read_docx
from arena.evidence.ingest import EXTRACTOR_VERSION, ingest_snapshot


def _docx(path: Path, *, tracked: bool = False, tables: bool = True) -> Path:
    body = '<w:p><w:r><w:t>Payment due within 30 days.</w:t></w:r></w:p>'
    if tables:
        body += (
            '<w:tbl><w:tr><w:tc><w:p><w:r><w:t>payer</w:t></w:r></w:p></w:tc>'
            '<w:tc><w:p><w:r><w:t>amount</w:t></w:r></w:p></w:tc></w:tr>'
            '<w:tr><w:tc><w:p><w:r><w:t>alpha</w:t></w:r></w:p></w:tc>'
            '<w:tc><w:p><w:r><w:t>10</w:t></w:r></w:p></w:tc></w:tr></w:tbl>'
        )
    if tracked:
        body += '<w:p><w:r><w:ins w:id="1"><w:t>inserted revision</w:t></w:ins></w:r></w:p>'
    content_types = (
        '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" /><Default Extension="xml" />'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml" />'
        '</Types>'
    )
    rels = (
        '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml" />'
        '</Relationships>'
    )
    document = (
        '<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f'<w:body>{body}</w:body></w:document>'
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", rels)
        archive.writestr("word/document.xml", document)
    return path


class DocxReaderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_paragraph_and_table_mapping(self):
        path = _docx(self.root / "invoice.docx")
        parsed = read_docx(path)
        self.assertTrue(parsed.ok)
        self.assertEqual(parsed.parse_status, "parsed")
        self.assertIn("Payment due within 30 days.", parsed.text)
        self.assertIn("payer", parsed.text)
        self.assertGreaterEqual(parsed.locator_payload["block_count"], 2)

    def test_section_narrowing(self):
        path = _docx(self.root / "invoice.docx")
        parsed = read_docx(path, section="Payment")
        self.assertTrue(parsed.ok)
        self.assertIn("Payment due within 30 days.", parsed.text)

    def test_tracked_revisions_are_unsupported(self):
        path = _docx(self.root / "tracked.docx", tracked=True)
        parsed = read_docx(path)
        self.assertEqual(parsed.parse_status, "unsupported")
        self.assertTrue(any("revision" in limitation.lower() for limitation in parsed.coverage_limitations))

    def test_bomb_member_is_unsupported_not_truncated(self):
        path = self.root / "bomb.docx"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("[Content_Types].xml", "<Types />")
            archive.writestr("word/document.xml", "<doc />")
            archive.writestr("padding.bin", "x" * (40 * 1024 * 1024))
        parsed = read_docx(path)
        self.assertEqual(parsed.parse_status, "unsupported")
        self.assertTrue(any("member" in limitation.lower() for limitation in parsed.coverage_limitations))


class DocxIngestWiringTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_docx_import_yields_docx_anchors(self):
        _docx(self.source / "invoice.docx")
        snapshot = ingest_snapshot(self.root / "runs" / "run-1", self.source)
        self.assertEqual(EXTRACTOR_VERSION, "arena.evidence/1.2")
        docx_anchors = [
            anchor
            for anchor in snapshot.anchors.values()
            if anchor["locator_type"] == "docx"
        ]
        self.assertGreaterEqual(len(docx_anchors), 2)
        for anchor in docx_anchors:
            self.assertIn("block_index", anchor["locator_payload"])

    def test_docx_anchor_resolves_exactly(self):
        _docx(self.source / "invoice.docx")
        snapshot = ingest_snapshot(self.root / "runs" / "run-2", self.source)
        anchor_id = next(iter(snapshot.anchors))
        self.assertEqual(snapshot.resolve_anchor(anchor_id)["anchor_id"], anchor_id)
        self.assertIsNone(snapshot.resolve_anchor("A" + "0" * 16))


if __name__ == "__main__":
    unittest.main()
