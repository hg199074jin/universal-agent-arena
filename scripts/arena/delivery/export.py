"""BB04/S23: Office/PDF export from one READY delivery artifact.

Stdlib-only writers (docx/xlsx zip constructs, text PDF). Conclusions, amounts
and caveats render identically across formats because every renderer reads the
same verified JSON artifact. Export files are new; overwrite is refused without
explicit confirmation; formula injection and path escapes are rejected; a
DRAFT, superseded, tampered or unrecorded version never exports.
"""
from __future__ import annotations

import hashlib
import json
import re
import zipfile
from pathlib import Path
from typing import Any

MAX_EXPORT_RATIO = 3
FORMAT_EXTENSIONS = {"word": ".docx", "excel": ".xlsx", "pdf": ".pdf",
                     "markdown": ".md", "json": ".json"}
#: How much of an anchor's grounded excerpt a delivery cell may quote.
EVIDENCE_EXCERPT_CHARS = 120


class ExportError(RuntimeError):
    pass


#: A signed numeric literal ("-5000.00", "+12%", "+1,200.50 CNY") is legitimate
#: business content in every format; anything else beginning with a formula
#: character stays refused. ``=``/``@`` and formula-like shapes ("+cmd|",
#: "+1+1") never match this pattern.
_SIGNED_NUMBER_RE = re.compile(r"[+-]\d[\d,]*(?:\.\d+)?(?:\s*[A-Za-z%]+)?")


def _sanitize(text: str, *, spreadsheet: bool = False) -> str:
    """Refuse content no exported cell/paragraph may carry.

    CR-016: ``\\r\\n``/``\\r`` are normalized to ``\\n`` BEFORE the control-
    character check (a Windows line ending is prose, not an attack), and a
    signed numeric literal passes in every format. Spreadsheet cells keep the
    strict refusal for any OTHER ``=``/``+``/``-``/``@`` lead — Excel and
    LibreOffice still interpret those as formulas. Word/PDF prose has no
    formula interpreter, so only the ``=``/``@`` triggers are refused there and
    benign ``- `` bullets or signed prose pass.
    """
    value = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    stripped = value.lstrip()
    if stripped.startswith(("=", "+", "-", "@")):
        if _SIGNED_NUMBER_RE.fullmatch(stripped):
            return value
        if not spreadsheet and not stripped.startswith(("=", "@")):
            return value
        raise ExportError(f"formula injection refused: {(text or '')[:40]!r}")
    if "\x00" in value or any(ord(char) < 32 and char not in "\n\t" for char in value):
        raise ExportError("control characters are refused")
    return value


def _check_ratio(source_bytes: int, exported_bytes: int) -> None:
    if source_bytes > 0 and exported_bytes > MAX_EXPORT_RATIO * source_bytes:
        raise ExportError(
            f"ratio exceeded: exported file exceeds {MAX_EXPORT_RATIO}x the source size (runaway export refused)"
        )


def export_delivery(
    delivery_doc: dict,
    *,
    output_dir: Path,
    fmt: str,
    source_bytes: int = 0,
    source_dir: Path | None = None,
) -> dict:
    """Render one READY delivery version in the requested format (new file only).

    ``source_dir`` is where the validated version lives (normally the run's
    ``deliveries/`` directory); it defaults to ``output_dir``. The rendered
    content is the VERIFIED JSON artifact read back from disk — not the
    caller's in-memory dict — so an export can only carry what validation
    signed off.
    """
    if fmt not in FORMAT_EXTENSIONS:
        raise ExportError(f"unsupported format: {fmt}")
    delivery_id = str(delivery_doc.get("delivery_id", "delivery"))
    if "/" in delivery_id or "\\" in delivery_id or delivery_id.startswith("."):
        raise ExportError("export refused: delivery_id must be a simple name")
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    version = int(delivery_doc.get("version", 1))
    source_root = Path(source_dir).resolve() if source_dir is not None else output_dir
    # A JSON export cannot be named ``<id>-v<N>.json``: that name belongs to the
    # version record itself. The explicit ``.export`` infix keeps both.
    target_name = (
        f"{delivery_id}-v{version}.export.json"
        if fmt == "json"
        else f"{delivery_id}-v{version}{FORMAT_EXTENSIONS[fmt]}"
    )
    target = output_dir / target_name
    if not target.resolve().is_relative_to(output_dir):
        raise ExportError("export refused: target escapes the export directory")
    if target.exists():
        raise ExportError("export refused: file exists (overwrite needs explicit confirmation)")
    # 10 §5: only a READY version whose written artifacts still hash to the
    # recorded values may be exported. A DRAFT or a tampered/superseded version
    # is refused instead of being rendered as if it were deliverable.
    # RC03: the effective state is derived from the frozen events, not from a
    # mutable file and a marker glob. A superseded/tampered version is refused.
    from .version import DeliveryError, RunContext, delivery_version_record

    run_dir = source_root.parent if source_root.name == "deliveries" else source_root
    try:
        context = RunContext(run_dir)
        context.deliveries_dir = source_root
        version_record = delivery_version_record(
            context, delivery_id=delivery_id, version=version
        )
    except DeliveryError as exc:
        raise ExportError(f"export refused: {exc}") from exc
    if version_record is None:
        raise ExportError("export refused: delivery version has no state record")
    if version_record.get("state") == "SUPERSEDED":
        raise ExportError("export refused: delivery version is superseded")
    if version_record.get("state") != "READY":
        raise ExportError(
            f"export refused: delivery version is {version_record.get('state')}, not READY"
        )
    hashes = version_record.get("artifact_hashes") or {}
    verified: dict[str, bytes] = {}
    for key, artifact in (
        ("json_file_sha256", source_root / delivery_id / f"v{version}.json"),
        ("md_file_sha256", source_root / delivery_id / f"v{version}.md"),
    ):
        if not artifact.is_file():
            raise ExportError(f"export refused: delivery artifact missing: {artifact.name}")
        payload_bytes = artifact.read_bytes()
        if hashlib.sha256(payload_bytes).hexdigest() != hashes.get(key):
            raise ExportError(
                f"export refused: delivery artifact {artifact.name} changed since validation"
            )
        verified[key] = payload_bytes
    try:
        verified_doc = json.loads(verified["json_file_sha256"].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ExportError(f"export refused: verified delivery artifact is not valid JSON: {exc}") from exc
    if (str(verified_doc.get("delivery_id")) != delivery_id
            or int(verified_doc.get("version", 0)) != version):
        raise ExportError("export refused: verified artifact names a different delivery version")
    if fmt == "word":
        payload = _render_docx(verified_doc)
    elif fmt == "excel":
        payload = _render_xlsx(verified_doc)
    elif fmt in {"markdown", "json"}:
        payload = verified[{
            "markdown": "md_file_sha256",
            "json": "json_file_sha256",
        }[fmt]]
    else:
        payload = _render_pdf(verified_doc)
    _check_ratio(source_bytes, len(payload))  # refuse BEFORE writing
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_bytes(payload)
    import os

    os.chmod(tmp, 0o600)
    os.replace(tmp, target)
    record = {
        "export_id": "X" + hashlib.sha256(f"{delivery_id}:{version}:{fmt}".encode()).hexdigest()[:16],
        "delivery_id": delivery_id,
        "version": version,
        "format": fmt,
        "path": target_name,
        "sha256": hashlib.sha256(payload).hexdigest(),
        "render_status": {
            "word": "rendered_docx",
            "excel": "rendered_xlsx",
            "pdf": "rendered_text_pdf",
            "markdown": "copied_markdown",
            "json": "copied_json",
        }.get(fmt, "rendered"),
        "coverage_limitations": (
            ["PDF uses the standard Adobe-GB1 CID font STSong-Light (not embedded); "
             "the text layer is authoritative and viewers substitute a CJK font"]
            if fmt == "pdf" else []
        ),
    }
    return record


def body_claims(delivery_doc: dict) -> list[dict]:
    """The REPORT BODY: accepted, evidenced claims only (10 §5).

    A rejected, withdrawn or still-undecided record belongs in the review log.
    The document model carries the split explicitly (``body_claims``); the
    fallback keeps an older document readable while still excluding anything
    whose status is not ``included``, so no format can put a retracted
    statement back into the body.
    """
    explicit = delivery_doc.get("body_claims")
    if isinstance(explicit, list):
        return [claim for claim in explicit if isinstance(claim, dict)]
    return [
        claim for claim in delivery_doc.get("claims", [])
        if isinstance(claim, dict) and claim.get("status") == "included"
    ]


def _claim_cells(claim: dict, *, spreadsheet: bool = False) -> tuple[str, str, str, str]:
    """The single source of truth for claim columns (same across formats).

    Columns: claim_id | status | statement | amount+unit. The amount falls back
    to ``amount_decimal`` (the reviewed snapshot's field) so a real delivery —
    whose content comes from ClaimSnapshot — renders its actual money value
    instead of an empty cell.
    """
    claim_id = _sanitize(str(claim.get("claim_id", "")), spreadsheet=spreadsheet)
    status = _sanitize(str(claim.get("status", "")), spreadsheet=spreadsheet)
    statement = _sanitize(str(claim.get("statement", "")), spreadsheet=spreadsheet)
    amount_value = claim.get("amount")
    if amount_value in (None, ""):
        amount_value = claim.get("amount_decimal")
    amount = _sanitize(
        str(amount_value if amount_value is not None else ""), spreadsheet=spreadsheet
    )
    if claim.get("unit"):
        amount += _sanitize(str(claim.get("unit")), spreadsheet=spreadsheet)
    return claim_id, status, statement, amount


def _claim_evidence_text(claim: dict, *, spreadsheet: bool = False) -> str:
    """Evidence column: the anchors, their locators and the grounding excerpt.

    10 §5 requires the report to carry "证据及定位" — an anchor id alone is not
    traceable for a reader who does not hold the anchor dictionary, so the
    locator and a bounded excerpt travel with it.
    """
    parts: list[str] = []
    for ref in claim.get("evidence_refs") or []:
        if not isinstance(ref, dict):
            if isinstance(ref, str):
                parts.append(ref)
            continue
        anchor_id = ref.get("anchor_id") or ""
        locator = ref.get("locator")
        where = ""
        if isinstance(locator, dict) and locator:
            where = json.dumps(locator, ensure_ascii=False, sort_keys=True)
        elif ref.get("relative_path"):
            where = str(ref["relative_path"])
        excerpt = str(ref.get("excerpt") or "")[:EVIDENCE_EXCERPT_CHARS]
        piece = f"{anchor_id} ({where})" if where else str(anchor_id)
        if excerpt:
            piece += f" 「{excerpt}」"
        parts.append(piece)
    return _sanitize("; ".join(parts), spreadsheet=spreadsheet)


def _claim_note_text(claim: dict, *, spreadsheet: bool = False) -> str:
    """Limitations / recommendation / review note — never the statement."""
    parts: list[str] = []
    for item in claim.get("limitations") or []:
        parts.append(str(item))
    if claim.get("recommendation"):
        parts.append(str(claim["recommendation"]))
    if claim.get("corroborated_by"):
        # Fusion merged the same claim from other candidates into this row; the
        # corroboration must be visible in every format, not only in the JSON.
        parts.append(
            "其他候选相同主张(已合并): "
            + "、".join(str(slot) for slot in claim["corroborated_by"])
        )
    decision = claim.get("decision") or {}
    if isinstance(decision, dict) and decision.get("reason"):
        parts.append(f"复核理由: {decision['reason']}")
    return _sanitize("; ".join(parts), spreadsheet=spreadsheet)


def _zip_bytes(entries: list[tuple[str, bytes | str]]) -> bytes:
    """Deterministic OOXML container: fixed ZIP timestamps.

    ``ZipFile.writestr`` stamps each member with the current wall clock, so two
    exports of identical content produced different bytes (and hashes) on every
    run. A delivery hash must be reproducible from its content; the DOS epoch
    is the stable value every ZIP reader accepts.
    """
    import io

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in entries:
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.external_attr = 0o600 << 16
            archive.writestr(info, data)
    return buffer.getvalue()


def _render_docx(doc: dict) -> bytes:
    """A minimal but VALID WordprocessingML package.

    The previous writer emitted an ``ns0:``-prefixed body with no section
    properties and no document relationships; readers such as pandoc refused
    the file outright (S23 requires a parseable Word document). The body is
    built explicitly with the canonical ``w:`` prefix plus ``sectPr`` so Word,
    LibreOffice and pandoc all accept it.
    """
    import io
    from xml.sax.saxutils import escape

    def paragraph(text: str) -> str:
        return (
            '<w:p><w:r><w:t xml:space="preserve">'
            f"{escape(_sanitize(text))}"
            "</w:t></w:r></w:p>"
        )

    body: list[str] = [
        paragraph(_sanitize(str(doc.get("delivery_id", ""))) + f" (v{doc.get('version', 1)})")
    ]
    for claim in body_claims(doc):
        claim_id, status, statement, amount = _claim_cells(claim)
        body.append(paragraph(f"{claim_id} | {status} | {statement} | {amount}"))
        evidence = _claim_evidence_text(claim)
        note = _claim_note_text(claim)
        if evidence or note:
            body.append(paragraph(
                " | ".join(part for part in (
                    f"证据: {evidence}" if evidence else "",
                    f"限制/建议: {note}" if note else "",
                ) if part)
            ))
    body.append(
        '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
        '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/></w:sectPr>'
    )
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>" + "".join(body) + "</w:body></w:document>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml" />'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml" />'
        "</Relationships>"
    )
    document_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"></Relationships>'
    )
    return _zip_bytes([
        ("[Content_Types].xml", content_types),
        ("_rels/.rels", rels),
        ("word/document.xml", document),
        ("word/_rels/document.xml.rels", document_rels),
    ])


def _render_xlsx(doc: dict) -> bytes:
    import io
    import xml.etree.ElementTree as ET

    NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    worksheet = ET.Element(f"{{{NS}}}worksheet")
    sheet_data = ET.SubElement(worksheet, f"{{{NS}}}sheetData")
    rows = [("claim_id", "status", "statement", "amount", "evidence", "limitations_recommendation")]
    for claim in body_claims(doc):
        rows.append(_claim_cells(claim, spreadsheet=True) + (
            _claim_evidence_text(claim, spreadsheet=True),
            _claim_note_text(claim, spreadsheet=True),
        ))
    for index, row_values in enumerate(rows, start=1):
        row = ET.SubElement(sheet_data, f"{{{NS}}}row", {"r": str(index)})
        for column, value in zip(("A", "B", "C", "D", "E", "F"), row_values):
            cell = ET.SubElement(row, f"{{{NS}}}c", {"r": f"{column}{index}", "t": "inlineStr"})
            is_node = ET.SubElement(cell, f"{{{NS}}}is")
            ET.SubElement(is_node, f"{{{NS}}}t").text = _sanitize(value, spreadsheet=True)
    data = ET.tostring(worksheet, encoding="utf-8")
    content_types = (
        '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml" />'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml" />'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml" />'
        "</Relationships>"
    )
    workbook = (
        '<?xml version="1.0"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
        '<sheet name="claims" sheetId="1" r:id="rId2"/></sheets></workbook>'
    )
    wb_rels = (
        '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml" />'
        "</Relationships>"
    )
    return _zip_bytes([
        ("[Content_Types].xml", content_types),
        ("_rels/.rels", rels),
        ("xl/workbook.xml", workbook),
        ("xl/_rels/workbook.xml.rels", wb_rels),
        ("xl/worksheets/sheet1.xml", b'<?xml version="1.0"?>' + data),
    ])


PDF_FONT = "STSong-Light"
PDF_LINE_CHARS = 42
PDF_LINES_PER_PAGE = 46


def _pdf_lines(doc: dict) -> list[str]:
    """The PDF body, derived from the SAME document model as Word/Excel."""
    lines = [
        _sanitize(str(doc.get("delivery_id", ""))) + f" (v{doc.get('version', 1)})",
        "",
    ]
    for claim in body_claims(doc):
        claim_id, status, statement, amount = _claim_cells(claim)
        lines.append(f"{claim_id} | {status}")
        lines.append(f"事实: {statement}")
        if amount:
            lines.append(f"金额: {amount}")
        evidence = _claim_evidence_text(claim)
        if evidence:
            lines.append(f"证据: {evidence}")
        note = _claim_note_text(claim)
        if note:
            lines.append(f"限制/建议: {note}")
        lines.append("")
    unresolved = [str(item) for item in doc.get("unresolved_claims") or []]
    if unresolved:
        lines.append("未决项（未进入正文）: " + "、".join(unresolved))
    return lines


def _wrap_pdf_lines(lines: list[str]) -> list[str]:
    wrapped: list[str] = []
    for line in lines:
        text = line
        while len(text) > PDF_LINE_CHARS:
            cut = text.rfind(" ", 0, PDF_LINE_CHARS + 1)
            if cut < PDF_LINE_CHARS // 2:
                cut = PDF_LINE_CHARS
            wrapped.append(text[:cut].rstrip())
            text = text[cut:].lstrip()
        wrapped.append(text)
    return wrapped


def _pdf_stream(data: bytes) -> bytes:
    return b"<< /Length %d >>\nstream\n" % len(data) + data + b"\nendstream"


def _pdf_text_to_hex(text: str) -> str:
    """UCS-2 (UniGB-UCS2-H) text as a PDF hex string; non-BMP becomes '?'."""
    safe = "".join(char if ord(char) <= 0xFFFF else "?" for char in text)
    return safe.encode("utf-16-be").hex().upper()


def _render_pdf(doc: dict) -> bytes:
    """A valid text PDF carrying the same claims as Word/Excel.

    The content stream uses a standard Adobe-GB1 CID font (STSong-Light,
    UniGB-UCS2-H) with a ToUnicode CMap covering every character used, so the
    business text extracts in source order (verified with pdftotext). The font
    is NOT embedded — viewers substitute a CJK font. That limitation is
    recorded on the export; the text layer, not visual styling, is the
    deliverable.
    """
    lines = _wrap_pdf_lines(_pdf_lines(doc))
    pages: list[list[str]] = [
        lines[index:index + PDF_LINES_PER_PAGE]
        for index in range(0, max(len(lines), 1), PDF_LINES_PER_PAGE)
    ] or [[]]
    chars = sorted({ord(char) for line in lines for char in line if ord(char) <= 0xFFFF})

    objects: list[bytes] = [b"", b""]  # 1 catalog, 2 pages (filled below)
    page_numbers: list[int] = []
    for page_lines in pages:
        content = "BT /F1 11 Tf 50 792 Td 16 TL\n" + "".join(
            f"<{_pdf_text_to_hex(line)}> Tj T*\n" for line in page_lines
        ) + "ET\n"
        content_number = len(objects) + 2  # page object is allocated first
        page_number = len(objects) + 1
        page_numbers.append(page_number)
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            f"/Resources << /Font << /F1 {len(pages) * 2 + 3} 0 R >> >> "
            f"/Contents {content_number} 0 R >>".encode()
        )
        objects.append(_pdf_stream(content.encode("utf-8")))

    font_number = len(pages) * 2 + 3
    tounicode_number = font_number + 3
    descriptor_number = font_number + 2
    cid_number = font_number + 1
    # CR-027: the PDF spec caps ONE beginbfchar block at 100 entries; a
    # delivery citing more distinct characters wrote a single oversized block
    # that strict CMap parsers reject. Emit chunks of at most 100.
    bfchar_blocks: list[str] = []
    for start in range(0, len(chars), 100):
        chunk = chars[start:start + 100]
        bfchar_blocks.append(
            f"{len(chunk)} beginbfchar\n"
            + "".join(f"<{code:04X}> <{code:04X}>\n" for code in chunk)
            + "endbfchar\n"
        )
    tounicode = (
        "/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n"
        "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n"
        "/CMapName /Adobe-Identity-UCS def\n/CMapType 2 def\n"
        "1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n"
        + "".join(bfchar_blocks)
        + "endcmap\nCMapName currentdict /CMap defineresource pop\nend\nend\n"
    ).encode("utf-8")
    objects.append(
        f"<< /Type /Font /Subtype /Type0 /BaseFont /{PDF_FONT} "
        f"/Encoding /UniGB-UCS2-H /DescendantFonts [{cid_number} 0 R] "
        f"/ToUnicode {tounicode_number} 0 R >>".encode()
    )
    objects.append(
        f"<< /Type /Font /Subtype /CIDFontType0 /BaseFont /{PDF_FONT} "
        f"/CIDSystemInfo << /Registry (Adobe) /Ordering (GB1) /Supplement 5 >> "
        f"/FontDescriptor {descriptor_number} 0 R /DW 1000 >>".encode()
    )
    objects.append(
        f"<< /Type /FontDescriptor /FontName /{PDF_FONT} /Flags 4 "
        f"/FontBBox [-25 -254 1000 880] /ItalicAngle 0 /Ascent 880 /Descent -120 "
        f"/CapHeight 700 /StemV 80 >>".encode()
    )
    objects.append(_pdf_stream(tounicode))
    kids = " ".join(f"{number} 0 R" for number in page_numbers)
    objects[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objects[1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_numbers)} >>".encode()

    out = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"
    offsets = []
    for number, payload in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + payload + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref}\n%%EOF\n"
    ).encode()
    return out
