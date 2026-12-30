"""BB01/BB-T01: DOCX reader is bounded, honest, and wired into ingest anchors."""
import json
import struct
import tempfile
import unittest
import unittest.mock
import zipfile
import zlib
from pathlib import Path

from arena.evidence.docx import read_docx
from arena.evidence.formats import load_bounded_zip_members
from arena.evidence.ingest import DEFAULT_LIMITS, EXTRACTOR_VERSION, _extract_docx_anchors, ingest_snapshot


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


def _flagged_zip(path: Path, *, flags: int = 0, method: int = 0,
                 data: bytes = b"<doc />", name: bytes = b"word/document.xml") -> None:
    """CR-017: hand-built zip with caller-chosen flag bits.

    ``zipfile.writestr`` clears the encryption bit on write, so an encrypted
    member fixture must be assembled directly.
    """
    crc = zlib.crc32(data) & 0xFFFFFFFF
    if method == 8:
        compressor = zlib.compressobj(9, zlib.DEFLATED, -15)
        compressed = compressor.compress(data) + compressor.flush()
    else:
        compressed = data
    local = struct.pack("<IHHHHHIIIHH", 0x04034B50, 20, flags, method, 0, 0, crc,
                        len(compressed), len(data), len(name), 0) + name
    central = struct.pack("<IHHHHHHIIIHHHHHII", 0x02014B50, 20, 20, flags, method, 0, 0, crc,
                          len(compressed), len(data), len(name), 0, 0, 0, 0, 0, 0) + name
    end = struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, 1, 1, len(central),
                      len(local) + len(compressed), 0)
    path.write_bytes(local + compressed + central + end)


def _spoofed_zip(payload: bytes, declared_size: int = 10, name: bytes = b"word/document.xml") -> bytes:
    """CR-017: hand-built zip whose central directory LIES about the sizes.

    The deflate stream really holds ``payload`` (with a matching CRC so the
    data itself is well-formed), but the local header and central directory
    both declare ``declared_size`` bytes — the spoofed-small-header shape a
    total-cap bypass would use.
    """
    compressor = zlib.compressobj(9, zlib.DEFLATED, -15)
    compressed = compressor.compress(payload) + compressor.flush()
    crc = zlib.crc32(payload) & 0xFFFFFFFF
    local = struct.pack("<IHHHHHIIIHH", 0x04034B50, 20, 0, 8, 0, 0, crc,
                        declared_size, declared_size, len(name), 0) + name
    central = struct.pack("<IHHHHHHIIIHHHHHII", 0x02014B50, 20, 20, 0, 8, 0, 0, crc,
                          declared_size, declared_size, len(name), 0, 0, 0, 0, 0, 0) + name
    end = struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, 1, 1, len(central),
                      len(local) + len(compressed), 0)
    return local + compressed + central + end


class DocxBoundedLoaderTests(unittest.TestCase):
    """CR-017: the shared bounded ZIP loader fails closed instead of crashing,
    and a spoofed header cannot push real bytes past the total cap."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_encrypted_member_is_refused_before_decompression(self):
        path = self.root / "encrypted.docx"
        _flagged_zip(path, flags=0x1)
        parsed = read_docx(path)
        self.assertEqual(parsed.parse_status, "unsupported")
        self.assertTrue(any("encrypted" in item for item in parsed.coverage_limitations))

    def test_corrupt_deflate_stream_fails_cleanly(self):
        path = self.root / "corrupt.docx"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("[Content_Types].xml", "<Types />")
            archive.writestr("word/document.xml", "<doc>real body text</doc>")
        data = bytearray(path.read_bytes())
        with zipfile.ZipFile(path) as archive:
            info = archive.getinfo("word/document.xml")
            start = info.header_offset
        name_len = int.from_bytes(data[start + 26:start + 28], "little")
        extra_len = int.from_bytes(data[start + 28:start + 30], "little")
        data_start = start + 30 + name_len + extra_len
        for offset in range(data_start, data_start + 8):
            data[offset] ^= 0xFF
        path.write_bytes(bytes(data))
        parsed = read_docx(path)
        self.assertEqual(parsed.parse_status, "unsupported")
        self.assertFalse(parsed.ok)
        self.assertTrue(parsed.coverage_limitations)

    def test_spoofed_small_file_size_is_refused_not_stored(self):
        # The declared sizes are tiny; the real member decompresses to 2 MB.
        blob = _spoofed_zip(b"A" * (2 * 1024 * 1024), declared_size=10)
        path = self.root / "spoofed.docx"
        path.write_bytes(blob)
        members, reason = load_bounded_zip_members(
            path, max_members=100, max_member=32 * 1024 * 1024,
            max_total=128 * 1024 * 1024, max_ratio=100, label="docx",
        )
        self.assertEqual(members, {})
        self.assertIsNotNone(reason)

    def test_actual_decompressed_bytes_cannot_exceed_the_total_cap(self):
        # Honest headers, but a total cap tighter than the real content: the
        # ACTUAL decompressed byte accumulation (not the header-declared
        # total) must refuse the archive. A greedy handle hands back as many
        # bytes as the loader asks for, simulating a reader that ignores the
        # declared member sizes.
        path = self.root / "over-total.docx"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("a.xml", "<a />")
            archive.writestr("b.xml", "<b />")
        real_open = zipfile.ZipFile.open

        class Greedy:
            def __init__(self, inner):
                self._inner = inner

            def read(self, n):
                return b"x" * n  # always returns the full ask

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return self._inner.__exit__(*exc)

        def greedy_open(zip_obj, name, *args, **kwargs):
            return Greedy(real_open(zip_obj, name, *args, **kwargs))

        with unittest.mock.patch.object(zipfile.ZipFile, "open", greedy_open):
            members, reason = load_bounded_zip_members(
                path, max_members=100, max_member=32 * 1024 * 1024,
                max_total=256, max_ratio=100, label="docx",
            )
        self.assertEqual(members, {})
        self.assertIsNotNone(reason)
        self.assertIn("total", reason)
        self.assertIn("256", reason)

    def test_not_a_zip_at_all_fails_cleanly(self):
        path = self.root / "garbage.docx"
        path.write_bytes(b"this is not a zip archive at all")
        parsed = read_docx(path)
        self.assertEqual(parsed.parse_status, "unsupported")
        self.assertTrue(any("zip archive" in item for item in parsed.coverage_limitations))


class DocxAnchorCapTests(unittest.TestCase):
    """CR-017: DOCX anchors honour max_anchors_per_file like every other
    extractor (text/CSV/XLSX/PDF), with an explicit truncation limitation."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_anchor_cap_truncates_docx_anchors_with_a_limitation(self):
        path = self.source / "many.docx"
        body = "".join(
            f'<w:p><w:r><w:t>paragraph {index}</w:t></w:r></w:p>'
            for index in range(12)
        )
        content_types = (
            '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml" />'
            "</Types>"
        )
        document = (
            '<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f"<w:body>{body}</w:body></w:document>"
        )
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("[Content_Types].xml", content_types)
            archive.writestr("word/document.xml", document)
        record = {
            "file_id": "F" + "0" * 15,
            "relative_path": "many.docx",
            "sha256": "a" * 64,
            "parse_status": "unsupported",
            "coverage_limitations": [],
        }
        sources: list[dict] = []
        limits = {**DEFAULT_LIMITS, "max_anchors_per_file": 5}
        _extract_docx_anchors(path, record, sources, limits)
        self.assertEqual(len(sources), 5)
        self.assertTrue(
            any("anchor coverage truncated" in item for item in record["coverage_limitations"])
        )
        self.assertEqual(record["parse_status"], "parsed")


if __name__ == "__main__":
    unittest.main()
