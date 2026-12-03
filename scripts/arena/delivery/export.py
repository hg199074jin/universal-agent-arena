"""BB04: Office export PoC — MD/JSON single source of truth.

Stdlib-only writers (docx/xlsx zip constructs, HTML for the PDF print PoC).
Conclusions, amounts and caveats render identically across formats; export
files are new; overwrite is refused without explicit confirmation; formula
injection and path escapes are rejected. The chosen render path locks its
dependencies only after Mac measurement (B-b plan M-8); PDF is not_supported
until the browser-print path is measured.
"""
from __future__ import annotations

import hashlib
import json
import re
import zipfile
from pathlib import Path
from typing import Any

MAX_EXPORT_RATIO = 3
FORMAT_EXTENSIONS = {"word": ".docx", "excel": ".xlsx", "pdf": ".pdf"}


class ExportError(RuntimeError):
    pass


def _sanitize(text: str) -> str:
    # No cell may begin with a formula character (formula injection refusal).
    stripped = (text or "").lstrip()
    if stripped.startswith(("=", "+", "-", "@")):
        raise ExportError(f"formula injection refused: {(text or '')[:40]!r}")
    if "\x00" in text or any(ord(char) < 32 and char not in "\n\t" for char in text):
        raise ExportError("control characters are refused")
    return text


def _check_ratio(source_bytes: int, exported_bytes: int) -> None:
    if source_bytes > 0 and exported_bytes > MAX_EXPORT_RATIO * source_bytes:
        raise ExportError(
            f"ratio exceeded: exported file exceeds {MAX_EXPORT_RATIO}x the source size (runaway export refused)"
        )


def export_delivery(delivery_doc: dict, *, output_dir: Path, fmt: str, source_bytes: int = 0) -> dict:
    """Render one delivery document in the requested format (new file only)."""
    if fmt not in FORMAT_EXTENSIONS:
        raise ExportError(f"unsupported format: {fmt}")
    delivery_id = str(delivery_doc.get("delivery_id", "delivery"))
    if "/" in delivery_id or "\\" in delivery_id or delivery_id.startswith("."):
        raise ExportError("export refused: delivery_id must be a simple name")
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    version = int(delivery_doc.get("version", 1))
    target_name = f"{delivery_id}-v{version}{FORMAT_EXTENSIONS[fmt]}"
    target = output_dir / target_name
    if not target.resolve().is_relative_to(output_dir):
        raise ExportError("export refused: target escapes the export directory")
    if target.exists():
        raise ExportError("export refused: file exists (overwrite needs explicit confirmation)")
    if fmt == "word":
        payload = _render_docx(delivery_doc)
    elif fmt == "excel":
        payload = _render_xlsx(delivery_doc)
    else:
        payload = _render_pdf(delivery_doc)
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
        # Office rendering measurement is BLOCKED (D18/D06): until Mac
        # measurement runs, word/excel stay honestly "unmeasured_poc".
        "render_status": "unmeasured_poc" if fmt != "pdf" else "not_supported (html print PoC)",
    }
    return record


def _claim_cells(claim: dict) -> tuple[str, str, str, str]:
    """The single source of truth for claim columns (same across formats)."""
    claim_id = _sanitize(str(claim.get("claim_id", "")))
    status = _sanitize(str(claim.get("status", "")))
    statement = _sanitize(str(claim.get("statement", "")))
    amount = _sanitize(str(claim.get("amount", ""))) + (_sanitize(str(claim.get("unit") or "")) if claim.get("unit") else "")
    return claim_id, status, statement, amount


def _render_docx(doc: dict) -> bytes:
    import io
    import xml.etree.ElementTree as ET

    W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    root = ET.Element(f"{{{W_NS}}}document")
    body = ET.SubElement(root, f"{{{W_NS}}}body")
    ET.SubElement(ET.SubElement(body, f"{{{W_NS}}}p"), f"{{{W_NS}}}r").append(
        _w_t(ET, _sanitize(str(doc.get("delivery_id", ""))) + f" (v{doc.get('version', 1)})")
    )
    for claim in doc.get("claims", []):
        claim_id, status, statement, amount = _claim_cells(claim)
        para = ET.SubElement(body, f"{{{W_NS}}}p")
        ET.SubElement(ET.SubElement(para, f"{{{W_NS}}}r"), f"{{{W_NS}}}t").text = _sanitize(
            f"{claim_id} | {status} | {statement} | {amount}"
        )
    data = ET.tostring(root, encoding="utf-8")
    content_types = (
        '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" /><Default Extension="xml" />'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml" />'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml" />'
        "</Relationships>"
    )
    document = b'<?xml version="1.0"?>' + data
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", rels)
        archive.writestr("word/document.xml", document)
    return buffer.getvalue()


def _w_t(ET, text):
    node = ET.Element(f"{{{'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}}}t")
    node.text = text
    return node


def _render_xlsx(doc: dict) -> bytes:
    import io
    import xml.etree.ElementTree as ET

    NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    worksheet = ET.Element(f"{{{NS}}}worksheet")
    sheet_data = ET.SubElement(worksheet, f"{{{NS}}}sheetData")
    rows = [("claim_id", "status", "statement", "amount")]
    for claim in doc.get("claims", []):
        rows.append(_claim_cells(claim))
    for index, row_values in enumerate(rows, start=1):
        row = ET.SubElement(sheet_data, f"{{{NS}}}row", {"r": str(index)})
        for column, value in zip(("A", "B", "C", "D"), row_values):
            cell = ET.SubElement(row, f"{{{NS}}}c", {"r": f"{column}{index}", "t": "inlineStr"})
            is_node = ET.SubElement(cell, f"{{{NS}}}is")
            ET.SubElement(is_node, f"{{{NS}}}t").text = _sanitize(value)
    data = ET.tostring(worksheet, encoding="utf-8")
    content_types = (
        '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" /><Default Extension="xml" />'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml" />'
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
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", rels)
        archive.writestr("xl/workbook.xml", workbook)
        archive.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        archive.writestr("xl/worksheets/sheet1.xml", b'<?xml version="1.0"?>' + data)
    return buffer.getvalue()


def _render_pdf(doc: dict) -> bytes:
    """HTML print PoC (browser-print path; not_supported until measured).

    Shares the same claim columns as Word/Excel (single source of truth);
    values are formula-injection refused by _claim_cells and HTML-escaped.
    """
    import html as html_mod

    def esc(value: str) -> str:
        return html_mod.escape(value)

    delivery_title = esc(_sanitize(str(doc.get("delivery_id", ""))) + f" (v{doc.get('version', 1)})")
    cells = []
    for claim in doc.get("claims", []):
        claim_id, status, statement, amount = _claim_cells(claim)
        cells.append(
            "<tr>"
            f"<td>{esc(claim_id)}</td>"
            f"<td>{esc(status)}</td>"
            f"<td>{esc(statement)}</td>"
            f"<td>{esc(amount)}</td>"
            "</tr>"
        )
    html = (
        "<html><head><meta charset='utf-8'><title>Delivery</title></head><body>"
        f"<h1>{delivery_title}</h1>"
        "<table border='1'><tr><th>claim_id</th><th>status</th>"
        "<th>statement</th><th>amount</th></tr>"
        + "".join(cells)
        + "</table></body></html>"
    )
    return html.encode("utf-8")
