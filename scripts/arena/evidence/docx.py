"""Minimal DOCX reader (BB01): zipfile + ElementTree, honest about limits.

Paragraphs map to ``block_index`` ordinals; tables map to ``table_id`` +
row/col ordinals. Tracked revisions (``w:ins``/``w:del``), content controls,
or over-cap members make the whole file ``unsupported`` — never partial text,
never fabricated values (ADR D16). Member caps mirror the XLSX caps.
"""
from __future__ import annotations

import re
import zipfile
from pathlib import Path

from .formats import (
    ParsedRange,
    XLSX_MAX_MEMBER_BYTES,
    XLSX_MAX_MEMBERS,
    XLSX_MAX_RATIO,
    XLSX_MAX_TOTAL_BYTES,
    _fail,
)

W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def read_docx(path: Path | str, *, section: str | None = None, table_id: str | None = None) -> ParsedRange:
    """Read one DOCX; returns ParsedRange with docx locator payload."""
    path = Path(path)
    if not path.is_file():
        return _fail(f"file does not exist: {path}")
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            if len(names) > XLSX_MAX_MEMBERS:
                return _fail(f"docx member count {len(names)} exceeds cap {XLSX_MAX_MEMBERS}")
            members: dict[str, bytes] = {}
            total = 0
            for name in names:
                try:
                    info = archive.getinfo(name)
                    raw = archive.read(name)
                except (zipfile.BadZipFile, OSError) as exc:
                    return _fail(f"docx member unreadable: {name}: {exc}")
                if info.file_size > XLSX_MAX_MEMBER_BYTES:
                    return _fail(f"docx member {name} exceeds {XLSX_MAX_MEMBER_BYTES} bytes (unsupported, not truncated)")
                if info.compress_size > 0 and info.file_size > XLSX_MAX_RATIO * info.compress_size:
                    return _fail(f"docx member {name} compression ratio exceeds {XLSX_MAX_RATIO}:1")
                if len(raw) == 0:
                    continue
                total += len(raw)
                if total > XLSX_MAX_TOTAL_BYTES:
                    return _fail(f"docx total decompressed size exceeds {XLSX_MAX_TOTAL_BYTES}")
                members[name] = raw
    except (zipfile.BadZipFile, OSError) as exc:
        return _fail(f"docx is not a readable zip archive: {exc}")
    document = members.get("word/document.xml")
    if document is None:
        return _fail("docx has no word/document.xml part")
    if b"<w:ins" in document or b"<w:del" in document:
        return ParsedRange(
            ok=False,
            parse_status="unsupported",
            locator_payload={"path": str(path)},
            coverage_limitations=[
                "tracked revisions (w:ins/w:del) present — paragraph text cannot be honestly "
                "reconstructed; whole file unsupported (never partial text)"
            ],
        )
    if re.search(rb"<w:sdt[ >]", document) or re.search(rb"<w:sdtContent", document):
        return ParsedRange(
            ok=False,
            parse_status="unsupported",
            locator_payload={"path": str(path)},
            coverage_limitations=[
                "content controls (structured document tags) present — text extraction unsupported"
            ],
        )
    try:
        blocks = _parse_blocks(document)
    except (ValueError, SyntaxError) as exc:
        return _fail(f"docx parse failed: {exc}")
    if not blocks:
        return _fail("docx has no readable paragraphs or tables")

    selected: list[str] = []
    selected_blocks: list[int] = []
    for index, block in enumerate(blocks):
        if block["kind"] == "paragraph":
            if table_id is not None:
                continue
            if section is not None:
                heading = blocks[index - 1] if index > 0 and blocks[index - 1]["kind"] == "paragraph" else None
                under_heading = bool(
                    heading and heading.get("is_heading") and section.lower() in heading["text"].lower()
                )
                contains_section = section.lower() in block["text"].lower()
                if not (under_heading or contains_section):
                    continue
            selected_blocks.append(index)
            selected.append(f"[{index}] {block['text']}")
        elif block["kind"] == "table":
            if table_id is not None and block["table_id"] != table_id:
                continue
            if section is not None:
                continue
            selected_blocks.append(index)
            selected.append(f"<table {block['table_id']}>")
            for row in block["rows"]:
                selected.append(f"{block['table_id']}|" + "|".join(row))
            selected.append("</table>")
    if not selected:
        return _fail(f"no blocks resolved for section={section} table_id={table_id}")
    excerpt = "\n".join(selected)
    payload: dict = {
        "path": str(path),
        "block_start": selected_blocks[0],
        "block_end": selected_blocks[-1],
        "block_count": len(selected_blocks),
    }
    if section is not None:
        payload["section"] = section
    if table_id is not None:
        payload["table_id"] = table_id
    return ParsedRange(
        ok=True,
        text=excerpt,
        excerpt_or_value=excerpt,
        locator_payload=payload,
    )


def _parse_blocks(document: bytes) -> list[dict]:
    import xml.etree.ElementTree as ET

    root = ET.fromstring(document)
    blocks: list[dict] = []
    table_number = 0
    body = root.find(W_NS + "body")
    if body is None:
        return blocks
    for child in body:
        tag = child.tag
        if tag == W_NS + "p":
            text = "".join(node.text or "" for node in child.iter(W_NS + "t"))
            style = child.find(f"{W_NS}pPr/{W_NS}pStyle")
            style_val = (style.get(W_NS + "val") or "") if style is not None else ""
            is_heading = bool(style_val) and "heading" in style_val.lower() or style_val.lower() in {"1", "2", "3"}
            blocks.append(
                {
                    "kind": "paragraph",
                    "text": text,
                    "is_heading": is_heading,
                }
            )
        elif tag == W_NS + "tbl":
            table_number += 1
            rows = []
            for row in child.findall(W_NS + "tr"):
                    cells = [
                        "".join(node.text or "" for node in cell.iter(W_NS + "t"))
                        for cell in row.findall(W_NS + "tc")
                    ]
                    rows.append(cells)
            blocks.append(
                {
                    "kind": "table",
                    "table_id": f"t{table_number}",
                    "rows": rows,
                }
            )
    return blocks
