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
#: How much of an anchor's grounded excerpt a delivery cell may quote.
EVIDENCE_EXCERPT_CHARS = 120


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


def _claim_cells(claim: dict) -> tuple[str, str, str, str]:
    """The single source of truth for claim columns (same across formats).

    Columns: claim_id | status | statement | amount+unit. The amount falls back
    to ``amount_decimal`` (the reviewed snapshot's field) so a real delivery —
    whose content comes from ClaimSnapshot — renders its actual money value
    instead of an empty cell.
    """
    claim_id = _sanitize(str(claim.get("claim_id", "")))
    status = _sanitize(str(claim.get("status", "")))
    statement = _sanitize(str(claim.get("statement", "")))
    amount_value = claim.get("amount")
    if amount_value in (None, ""):
        amount_value = claim.get("amount_decimal")
    amount = _sanitize(str(amount_value if amount_value is not None else ""))
    if claim.get("unit"):
        amount += _sanitize(str(claim.get("unit")))
    return claim_id, status, statement, amount


def _claim_evidence_text(claim: dict) -> str:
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
    return _sanitize("; ".join(parts))


def _claim_note_text(claim: dict) -> str:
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
    return _sanitize("; ".join(parts))


def _render_docx(doc: dict) -> bytes:
    import io
    import xml.etree.ElementTree as ET

    W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    root = ET.Element(f"{{{W_NS}}}document")
    body = ET.SubElement(root, f"{{{W_NS}}}body")
    ET.SubElement(ET.SubElement(body, f"{{{W_NS}}}p"), f"{{{W_NS}}}r").append(
        _w_t(ET, _sanitize(str(doc.get("delivery_id", ""))) + f" (v{doc.get('version', 1)})")
    )
    for claim in body_claims(doc):
        claim_id, status, statement, amount = _claim_cells(claim)
        para = ET.SubElement(body, f"{{{W_NS}}}p")
        ET.SubElement(ET.SubElement(para, f"{{{W_NS}}}r"), f"{{{W_NS}}}t").text = _sanitize(
            f"{claim_id} | {status} | {statement} | {amount}"
        )
        evidence = _claim_evidence_text(claim)
        note = _claim_note_text(claim)
        if evidence or note:
            detail = ET.SubElement(body, f"{{{W_NS}}}p")
            ET.SubElement(ET.SubElement(detail, f"{{{W_NS}}}r"), f"{{{W_NS}}}t").text = _sanitize(
                " | ".join(part for part in (f"证据: {evidence}" if evidence else "",
                                             f"限制/建议: {note}" if note else "") if part)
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
    rows = [("claim_id", "status", "statement", "amount", "evidence", "limitations_recommendation")]
    for claim in body_claims(doc):
        rows.append(_claim_cells(claim) + (_claim_evidence_text(claim), _claim_note_text(claim)))
    for index, row_values in enumerate(rows, start=1):
        row = ET.SubElement(sheet_data, f"{{{NS}}}row", {"r": str(index)})
        for column, value in zip(("A", "B", "C", "D", "E", "F"), row_values):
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
    for claim in body_claims(doc):
        claim_id, status, statement, amount = _claim_cells(claim)
        cells.append(
            "<tr>"
            f"<td>{esc(claim_id)}</td>"
            f"<td>{esc(status)}</td>"
            f"<td>{esc(statement)}</td>"
            f"<td>{esc(amount)}</td>"
            f"<td>{esc(_claim_evidence_text(claim))}</td>"
            f"<td>{esc(_claim_note_text(claim))}</td>"
            "</tr>"
        )
    html = (
        "<html><head><meta charset='utf-8'><title>Delivery</title></head><body>"
        f"<h1>{delivery_title}</h1>"
        "<table border='1'><tr><th>claim_id</th><th>status</th>"
        "<th>statement</th><th>amount</th><th>evidence</th><th>limitations/recommendation</th></tr>"
        + "".join(cells)
        + "</table></body></html>"
    )
    return html.encode("utf-8")
