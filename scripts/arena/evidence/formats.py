"""Bounded, honest format readers for evidence verification (BA02/ADR D16).

Stdlib only (zipfile + ElementTree for XLSX, zlib Flate for text PDFs). Anything
we cannot parse honestly (encrypted, scanned without ToUnicode, CID fonts,
ObjStm/xref streams, over-cap archives) returns ``parse_status=unsupported`` with
coverage_limitations — never fabricated text. Any reader change MUST bump the
extractor version that produced the anchors.
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
import subprocess
import zipfile
import zlib
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

MAX_READ_BYTES = 64 * 1024
MAX_READ_LINES = 500
MAX_CSV_BYTES = 8 * 1024 * 1024
MAX_PDF_PAGES = 200
PDF_MAX_INPUT_BYTES = 128 * 1024 * 1024
PDF_MAX_PAGE_CHARS = 2 * 1024 * 1024
XLSX_MAX_MEMBERS = 2000
XLSX_MAX_MEMBER_BYTES = 32 * 1024 * 1024
XLSX_MAX_TOTAL_BYTES = 128 * 1024 * 1024
XLSX_MAX_RATIO = 100
PDF_MAX_STREAM_BYTES = 32 * 1024 * 1024
PDF_MAX_TOTAL_BYTES = 128 * 1024 * 1024

RULE_VERSION = "arena.evidence.formats/1.0"


@dataclass
class ParsedRange:
    ok: bool
    parse_status: str = "parsed"
    text: str = ""
    excerpt_or_value: str | None = None
    locator_payload: dict = field(default_factory=dict)
    coverage_limitations: list[str] = field(default_factory=list)
    truncated: bool = False

    @property
    def locator_type(self) -> str:
        return self.locator_payload.get("locator_type", "text")


def _fail(reason: str, **payload: Any) -> ParsedRange:
    return ParsedRange(ok=False, parse_status="unsupported", coverage_limitations=[reason], **payload)


def _read_bytes(path: Path, limit: int) -> tuple[bytes, bool]:
    """Stat first, then read at most limit+1 bytes (never the whole file)."""
    try:
        if path.stat().st_size > limit:
            with path.open("rb") as handle:
                return handle.read(limit), True
    except OSError:
        return b"", True
    with path.open("rb") as handle:
        data = handle.read(limit + 1)
    return data[:limit], len(data) > limit


def read_text(path: Path | str, *, line_start: int | None = None, line_end: int | None = None) -> ParsedRange:
    """Read a UTF-8 text file within byte/line caps; ranges are 1-based inclusive."""
    path = Path(path)
    if not path.is_file():
        return _fail(f"file does not exist: {path}")
    data, over_bytes = _read_bytes(path, MAX_READ_BYTES)
    if over_bytes:
        return ParsedRange(
            ok=True,
            parse_status="parsed",
            text=data[:MAX_READ_BYTES].decode("utf-8", errors="replace"),
            locator_payload={"path": path.name, "byte_cap": MAX_READ_BYTES},
            coverage_limitations=[f"read_range truncated at byte cap {MAX_READ_BYTES}"],
            truncated=True,
        )
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return _fail("file is not UTF-8 text")
    lines = text.splitlines()
    truncated = len(lines) > MAX_READ_LINES or len(data) > MAX_READ_BYTES
    if line_start is not None or line_end is not None:
        start = max(1, line_start or 1)
        end = min(len(lines), line_end or len(lines), start + MAX_READ_LINES - 1)
        if start > len(lines):
            return _fail(f"line range {start} beyond file end")
        excerpt = "\n".join(lines[start - 1 : end])
        char_start = sum(len(line) + 1 for line in lines[: start - 1])
        locator_payload = {
            "path": str(path),
            "line_start": start,
            "line_end": end,
            "char_start": char_start,
            "char_end": char_start + len(excerpt),
            "section": None,
        }
        # CR-027: truncation means the REQUESTED range extended past the
        # capped end — not merely that the FILE is large. A bounded read of
        # lines 2-4 inside a huge file is complete: recompute truncation for
        # the served range instead of inheriting the whole-file flag.
        truncated = (line_end or len(lines)) > end
        if truncated:
            locator_payload["line_end"] = end
        return ParsedRange(
            ok=True,
            text=excerpt,
            excerpt_or_value=excerpt,
            locator_payload=locator_payload,
            truncated=truncated,
            coverage_limitations=["read_range truncated at line cap"] if truncated else [],
        )
    excerpt = "\n".join(lines[:MAX_READ_LINES])
    return ParsedRange(
        ok=True,
        text=excerpt,
        excerpt_or_value=excerpt,
        locator_payload={"path": str(path), "line_start": 1, "line_end": min(len(lines), MAX_READ_LINES)},
        truncated=len(lines) > MAX_READ_LINES,
        coverage_limitations=["read_range truncated at line cap"] if len(lines) > MAX_READ_LINES else [],
    )


def read_markdown(path: Path | str, *, section: str | None = None) -> ParsedRange:
    """Read a markdown file, optionally narrowed to one heading section."""
    path = Path(path)
    base = read_text(path)
    if not base.ok:
        return base
    lines = base.text.splitlines()
    if section is None:
        base.locator_payload["section"] = None
        return base
    target = section.strip().lower()
    picked: list[str] = []
    capture = False
    for line in lines:
        heading = re.match(r"^#{1,6}\s+(.*)$", line)
        if heading:
            capture = heading.group(1).strip().lower() == target
            continue
        if capture:
            picked.append(line)
    if not picked:
        return _fail(f"markdown section not found: {section}")
    excerpt = "\n".join(picked)
    base.text = excerpt
    base.excerpt_or_value = excerpt
    base.locator_payload["section"] = section
    return base


def csv_reader(
    path: Path | str,
    *,
    row_id: str | None = None,
    column_name: str | None = None,
) -> ParsedRange:
    """Resolve one CSV row (row_id like ``r3``) or one column value."""
    path = Path(path)
    if not path.is_file():
        return _fail(f"file does not exist: {path}")
    try:
        if path.stat().st_size > MAX_CSV_BYTES:
            return _fail(f"csv exceeds the {MAX_CSV_BYTES}-byte input cap")
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.reader(handle)
            rows = []
            for index, row in enumerate(reader):
                rows.append(row)
                if index > MAX_READ_LINES:
                    break
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        return _fail(f"csv parse failed: {exc}")
    if not rows:
        return _fail("csv has no rows")
    if row_id is None and column_name is None:
        excerpt = "\n".join(",".join(row) for row in rows[:MAX_READ_LINES])
        locator_payload = {"path": str(path), "row_start": 1, "row_end": min(len(rows), MAX_READ_LINES)}
        truncated = len(rows) > MAX_READ_LINES
        return ParsedRange(
            ok=True,
            text=excerpt,
            excerpt_or_value=None,
            locator_payload=locator_payload,
            truncated=truncated,
            coverage_limitations=["read_range truncated at row cap"] if truncated else [],
        )
    index = None
    if row_id is not None:
        try:
            # row_id is a DATA-row ordinal: r1 is the first data row (header is
            # never addressable), matching evidence anchor row_id semantics.
            index = int(str(row_id).lstrip("rR"))
        except ValueError:
            return _fail(f"invalid row_id: {row_id}")
        if index < 1 or index >= len(rows):
            return _fail(f"row_id {row_id} out of range (data rows: {len(rows) - 1})")
        row = rows[index]
    else:
        header = rows[0]
        # CR-027: a column-only lookup resolves against the HEADER. The old
        # code scanned DATA rows for any row whose cells contained the name
        # and reported that arbitrary row — business prose containing the
        # column name silently shadowed the real column.
        if column_name not in header:
            return _fail(f"column not found: {column_name}")
        if len(rows) < 2:
            return _fail("csv has no data rows")
        index = 1
        row = rows[1]
    excerpt = ",".join(row)
    locator_payload = {
        "path": str(path),
        "row_id": f"r{index}",
        "column_name": column_name,
        "row_hash": hashlib.sha256(excerpt.encode("utf-8")).hexdigest(),
    }
    if column_name:
        column_index = _header_index(rows[0], column_name)
        excerpt = row[column_index] if column_index is not None and column_index < len(row) else ""
    return ParsedRange(
        ok=True,
        text=excerpt,
        excerpt_or_value=excerpt,
        locator_payload=locator_payload,
    )


def _header_index(header: list[str], column_name: str) -> int | None:
    lowered = [name.strip().lower() for name in header]
    return lowered.index(column_name.lower()) if column_name.lower() in lowered else None


def read_xlsx(
    path: Path | str,
    *,
    sheet: str | None = None,
    a1_range: str | None = None,
    cell_kind: str | None = None,
) -> ParsedRange:
    """Minimal XLSX reader: shared strings, raw values, cached formula results.

    ``cell_kind`` selects formula cells (``<f>`` with cached ``<v>``) vs raw
    values. Encrypted or over-cap archives are unsupported, never partial.
    """
    path = Path(path)
    if not path.is_file():
        return _fail(f"file does not exist: {path}")
    members, problem = _load_xlsx_members(path)
    if problem is not None:
        return problem
    try:
        shared = _xlsx_shared(members)
        sheet_xml = _select_sheet_xml(members, sheet)
        if sheet_xml is None:
            return _fail(f"sheet not found: {sheet}")
        cells = _parse_sheet_cells(sheet_xml, shared)
    except (OSError, ValueError, SyntaxError) as exc:
        return _fail(f"xlsx parse failed: {exc}")
    selected: list[str] = []
    for cell in cells:
        if a1_range and not _cell_in_range(cell["ref"], a1_range):
            continue
        kind = cell["kind"]
        if cell_kind == "formula":
            if kind != "formula":
                continue
        elif cell_kind == "cached":
            # cached values are the formula cells' stored <v> results
            if kind != "formula":
                continue
        elif cell_kind == "raw":
            if kind == "formula":
                continue
        elif cell_kind is not None and kind != cell_kind:
            continue
        if kind == "formula" and cell_kind != "cached":
            marker = f"[formula:={cell['formula']}]"
        else:
            marker = ""
        selected.append(f"{cell['ref']}={cell['value']}{marker}")
    if not selected:
        return _fail(f"no cells resolved for sheet {sheet} range {a1_range} kind {cell_kind}")
    excerpt = "\n".join(selected)
    return ParsedRange(
        ok=True,
        text=excerpt,
        excerpt_or_value=excerpt,
        locator_payload={
            "path": str(path),
            "sheet": sheet,
            "a1_range": a1_range,
            "cell_kind": cell_kind,
        },
    )


def load_bounded_zip_members(
    path: Path,
    *,
    max_members: int,
    max_member: int,
    max_total: int,
    max_ratio: int,
    label: str = "zip",
) -> tuple[dict[str, bytes], str | None]:
    """CR-017: one bounded streaming loader shared by the DOCX and XLSX readers.

    Every cap is enforced on archive METADATA before a member is opened: member
    count, the encryption flag, header-declared member size, compression ratio,
    and the header-declared total. Each member is then opened with
    ``archive.open`` and read through a bounded read of at most
    ``min(max_member, remaining_total) + 1`` bytes, and the ACTUAL decompressed
    byte count is accumulated against ``max_total`` — so a spoofed small
    ``info.file_size`` can never smuggle more bytes than the total budget and a
    zip bomb is never materialised before the caps refuse it. Corrupt archives
    (``BadZipFile``, ``zlib.error``, OS/zipfile runtime failures) return a
    failure reason instead of crashing the caller.

    Returns ``(members, None)`` on success, ``({}, reason)`` on refusal.
    """
    try:
        if path.stat().st_size > max_total:
            return {}, f"{label} input exceeds the {max_total}-byte cap"
        archive = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError, RuntimeError, zlib.error) as exc:
        return {}, f"{label} is not a readable zip archive: {exc}"
    try:
        with archive:
            infos = archive.infolist()
            if len(infos) > max_members:
                return {}, f"{label} member count {len(infos)} exceeds cap {max_members}"
            for info in infos:
                name = info.filename
                if info.flag_bits & 0x1:
                    return {}, f"{label} member {name} is encrypted"
                if info.file_size > max_member:
                    return {}, f"{label} member {name} exceeds {max_member} bytes"
                if info.compress_size > 0 and info.file_size > max_ratio * info.compress_size:
                    return {}, f"{label} member {name} compression ratio exceeds {max_ratio}:1"
            if sum(info.file_size for info in infos) > max_total:
                return {}, f"{label} total decompressed size exceeds {max_total} bytes"
            members: dict[str, bytes] = {}
            total = 0
            for info in infos:
                budget = min(max_member, max_total - total)
                if budget <= 0:
                    return {}, f"{label} total decompressed size exceeds {max_total} bytes"
                try:
                    with archive.open(info) as handle:
                        raw = handle.read(budget + 1)
                except (zipfile.BadZipFile, OSError, RuntimeError, zlib.error) as exc:
                    return {}, f"{label} member unreadable: {info.filename}: {exc}"
                total += len(raw)
                if total > max_total:
                    return {}, f"{label} total decompressed size exceeds {max_total} bytes"
                if len(raw) > max_member:
                    return {}, f"{label} member {info.filename} exceeds {max_member} bytes"
                if raw:
                    members[info.filename] = raw
    except (zipfile.BadZipFile, OSError, RuntimeError, zlib.error) as exc:
        return {}, f"{label} is not a readable zip archive: {exc}"
    return members, None


def _load_xlsx_members(path: Path) -> tuple[dict[str, bytes], ParsedRange | None]:
    """Bound every archive member BEFORE reading/decompressing it.

    RC06/CR-017: metadata (uncompressed size, ratio, encryption, count, total)
    is checked first; each member is then read through the shared bounded
    streaming loader, so a zip bomb is never decompressed before the cap
    refuses it.
    """
    members, reason = load_bounded_zip_members(
        path,
        max_members=XLSX_MAX_MEMBERS,
        max_member=XLSX_MAX_MEMBER_BYTES,
        max_total=XLSX_MAX_TOTAL_BYTES,
        max_ratio=XLSX_MAX_RATIO,
        label="xlsx",
    )
    if reason is not None:
        return {}, _fail(reason)
    return members, None


def _xlsx_shared(members: dict[str, bytes]) -> list[str]:
    if "xl/sharedStrings.xml" not in members:
        return []
    return _parse_shared_strings(members["xl/sharedStrings.xml"])


def xlsx_sheets(path: Path | str) -> ParsedRange:
    """List sheet names (bounded archive pre-checks, no cell parsing)."""
    path = Path(path)
    if not path.is_file():
        return ParsedRange(ok=False, parse_status="unsupported",
                           coverage_limitations=[f"file does not exist: {path}"])
    members, problem = _load_xlsx_members(path)
    if problem is not None:
        return problem
    try:
        import xml.etree.ElementTree as ET

        names: list[str] = []
        if "xl/workbook.xml" in members:
            root = ET.fromstring(members["xl/workbook.xml"])
            for node in root.iter():
                if node.tag.endswith("}sheet"):
                    name = node.get("name")
                    if isinstance(name, str) and name:
                        names.append(name)
        if not names:
            names = sorted(
                name for name in members
                if name.startswith("xl/worksheets/") and name.endswith(".xml")
            )
    except (ValueError, SyntaxError) as exc:
        return _fail(f"xlsx workbook parse failed: {exc}")
    if not names:
        return _fail("xlsx contains no sheets")
    return ParsedRange(
        ok=True,
        text="\n".join(names),
        excerpt_or_value="\n".join(names),
        locator_payload={"path": str(path), "sheets": names},
    )


def xlsx_cells(path: Path | str, *, sheet: str | None = None) -> ParsedRange:
    """Structured cells for one sheet (ref/kind/value/formula), bounded."""
    path = Path(path)
    if not path.is_file():
        return ParsedRange(ok=False, parse_status="unsupported",
                           coverage_limitations=[f"file does not exist: {path}"])
    members, problem = _load_xlsx_members(path)
    if problem is not None:
        return problem
    try:
        shared = _xlsx_shared(members)
        sheet_xml = _select_sheet_xml(members, sheet)
        if sheet_xml is None:
            return _fail(f"sheet not found: {sheet}")
        cells = _parse_sheet_cells(sheet_xml, shared)
    except (OSError, ValueError, SyntaxError) as exc:
        return _fail(f"xlsx parse failed: {exc}")
    return ParsedRange(
        ok=True,
        text="\n".join(f"{cell['ref']}={cell['value']}" for cell in cells),
        excerpt_or_value=None,
        locator_payload={"path": str(path), "sheet": sheet, "cells": cells},
    )


def _parse_shared_strings(data: bytes) -> list[str]:
    import xml.etree.ElementTree as ET

    root = ET.fromstring(data)
    values: list[str] = []
    for si in root:
        text = "".join(node.text or "" for node in si.iter() if node.tag.endswith("}t") or node.tag == "t")
        values.append(text)
    return values


def _select_sheet_xml(members: dict[str, bytes], sheet: str | None) -> bytes | None:
    if "xl/workbook.xml" not in members:
        worksheets = sorted(name for name in members if name.startswith("xl/worksheets/") and name.endswith(".xml"))
        if not worksheets:
            worksheets = sorted(name for name in members if name.endswith(".xml") and "sheet" in name.lower())
        return members[worksheets[0]] if worksheets else None
    import xml.etree.ElementTree as ET

    root = ET.fromstring(members["xl/workbook.xml"])
    rels = members.get("xl/_rels/workbook.xml.rels")
    rel_map: dict[str, str] = {}
    if rels:
        rel_root = ET.fromstring(rels)
        for rel in rel_root:
            rel_map[rel.get("Id")] = rel.get("Target")
    for node in root.iter():
        if not node.tag.endswith("}sheet"):
            continue
        if sheet is None or node.get("name") == sheet:
            target = rel_map.get(node.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"))
            if target:
                return members.get("xl/" + target.lstrip("/")) or members.get(target.lstrip("/"))
    return None


def _parse_sheet_cells(data: bytes, shared: list[str]) -> list[dict]:
    import xml.etree.ElementTree as ET

    root = ET.fromstring(data)
    cells: list[dict] = []
    for row in root.iter():
        if not row.tag.endswith("}row"):
            continue
        for cell in row:
            if not cell.tag.endswith("}c"):
                continue
            ref = cell.get("r", "?")
            formula = cell.find("{*}f".replace("{*}", "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"))
            value_node = cell.find("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}v")
            kind = "formula" if formula is not None else "raw"
            raw_value = value_node.text if value_node is not None else ""
            if cell.get("t") == "s" and raw_value:
                try:
                    value = shared[int(raw_value)]
                except (ValueError, IndexError):
                    value = raw_value
            elif cell.get("t") == "inlineStr":
                value = "".join(node.text or "" for node in cell.iter() if node.tag.endswith("}t"))
            else:
                value = raw_value or ""
            cells.append({"ref": ref, "kind": kind, "value": value, "formula": formula.text if formula is not None else None})
    return cells


def _cell_in_range(ref: str, a1_range: str) -> bool:
    match = re.match(r"([A-Z]+)(\d+)", ref)
    if not match:
        return False
    col_start, row_start = _a1_to_indices(a1_range.split(":")[0])
    second = a1_range.split(":")[1] if ":" in a1_range else a1_range.split(":")[0]
    col_end, row_end = _a1_to_indices(second)
    col, row = _a1_to_indices(match.group(1) + match.group(2))
    return col_start <= col <= col_end and row_start <= row <= row_end


def _a1_to_indices(a1: str) -> tuple[int, int]:
    match = re.match(r"([A-Z]+)(\d+)", a1)
    if not match:
        return (0, 0)
    col = 0
    for char in match.group(1):
        col = col * 26 + (ord(char) - 64)
    return (col, int(match.group(2)))


def _pdf_page_count(path: Path, data: bytes) -> tuple[int, str, list[str]]:
    """Page count from a real parser (pypdf/pdfinfo), else the minimal scan."""
    try:
        import pypdf  # type: ignore

        reader = pypdf.PdfReader(str(path))
        if reader.is_encrypted:
            return 0, "pypdf", ["encrypted PDF"]
        return len(reader.pages), "pypdf", []
    except Exception:
        pass
    import shutil
    import subprocess

    binary = shutil.which("pdfinfo")
    if binary:
        try:
            proc = subprocess.run(
                [binary, str(path)], capture_output=True, text=True, timeout=30, check=False
            )
            if proc.returncode == 0:
                match = re.search(r"^Pages:\s+(\d+)$", proc.stdout, re.MULTILINE)
                if match:
                    return int(match.group(1)), "pdfinfo", []
        except (OSError, subprocess.TimeoutExpired):
            pass
    return len(re.findall(rb"/Type\s*/Page(?![s])", data)), "minimal", []


def _pdf_page_via_pypdf(path: Path, page: int) -> tuple[str | None, list[str]]:
    try:
        import pypdf  # type: ignore

        reader = pypdf.PdfReader(str(path))
        if reader.is_encrypted:
            return None, ["encrypted PDF: text extraction unsupported"]
        text = reader.pages[page - 1].extract_text() or ""
    except Exception as exc:
        return None, [f"pypdf page extraction unavailable: {type(exc).__name__}"]
    if len(text) > PDF_MAX_PAGE_CHARS:
        text = text[:PDF_MAX_PAGE_CHARS]
        return text, [f"page text truncated at {PDF_MAX_PAGE_CHARS} characters"]
    return text, []


def _pdf_page_via_pdftotext(path: Path, page: int) -> tuple[str | None, list[str]]:
    import shutil
    import subprocess

    binary = shutil.which("pdftotext")
    if not binary:
        return None, []
    try:
        proc = subprocess.run(
            [binary, "-q", "-enc", "UTF-8", "-f", str(page), "-l", str(page), "-layout",
             str(path), "-"],
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, [f"pdftotext failed: {type(exc).__name__}"]
    if proc.returncode != 0:
        return None, [f"pdftotext rejected the PDF (exit {proc.returncode})"]
    try:
        text = proc.stdout.decode("utf-8")
    except UnicodeDecodeError:
        return None, ["pdftotext output was not UTF-8"]
    limitations: list[str] = []
    if len(text) > PDF_MAX_PAGE_CHARS:
        text = text[:PDF_MAX_PAGE_CHARS]
        limitations.append(f"page text truncated at {PDF_MAX_PAGE_CHARS} characters")
    return text, limitations


def _inflate_bounded(raw: bytes, limit: int) -> bytes | None:
    """Decompress a zlib stream with a hard output cap (RC06)."""
    try:
        inflater = zlib.decompressobj()
        output = inflater.decompress(raw, limit + 1)
        if len(output) > limit or inflater.unconsumed_tail:
            return None
        tail = inflater.flush()
        if len(output) + len(tail) > limit:
            return None
        return output + tail
    except zlib.error:
        return None


def pdf_text(path: Path | str, *, page: int = 1) -> ParsedRange:
    """Extract one PDF page with a real page parser when available.

    Order: pypdf (project dependency when installed) -> poppler ``pdftotext``
    (real page scope on this machine) -> the historical minimal document-wide
    parser, which is explicitly reported as document-level. Encrypted/scanned/
    damaged inputs are unsupported; no OCR is attempted and no text is invented.
    """
    path = Path(path)
    if not path.is_file():
        return _fail(f"file does not exist: {path}")
    try:
        size = path.stat().st_size
    except OSError as exc:
        return _fail(f"pdf is unreadable: {exc}")
    if size > PDF_MAX_INPUT_BYTES:
        return _fail(f"pdf input exceeds the {PDF_MAX_INPUT_BYTES}-byte cap")
    data = path.read_bytes()
    if b"/Encrypt" in data:
        return _fail("encrypted PDF: text extraction unsupported")
    page_count, counter, count_limitations = _pdf_page_count(path, data)
    if any("encrypted" in item.lower() for item in count_limitations):
        return _fail("encrypted PDF: text extraction unsupported")
    if page_count > MAX_PDF_PAGES:
        return _fail(f"pdf page count exceeds cap {MAX_PDF_PAGES}")
    if page < 1 or page > max(page_count, 1):
        return _fail(f"page {page} outside document (pages: {page_count})")

    text: str | None = None
    limitations: list[str] = []
    parser = None
    text, limitations = _pdf_page_via_pypdf(path, page)
    if text is not None:
        parser = "pypdf"
    else:
        text, pdftotext_limitations = _pdf_page_via_pdftotext(path, page)
        if text is not None:
            parser = "pdftotext"
            limitations = pdftotext_limitations
        else:
            limitations = limitations + pdftotext_limitations

    if text is None:
        # Last resort: the minimal parser (document-wide, page not verified).
        texts: list[str] = []
        skipped_literals = 0
        total = 0
        for match in re.finditer(rb"stream\r?\n", data):
            start = match.end()
            end = data.find(b"endstream", start)
            if end < 0:
                continue
            raw = data[start:end]
            if len(raw) > PDF_MAX_STREAM_BYTES:
                limitations.append("a PDF stream exceeded the compressed-stream cap and was skipped")
                continue
            total += len(raw)
            if total > PDF_MAX_TOTAL_BYTES:
                return _fail("pdf stream total exceeds the compressed-stream cap")
            decompressed = _inflate_bounded(raw, PDF_MAX_STREAM_BYTES)
            if decompressed is None:
                limitations.append("a PDF stream exceeded the decompressed cap and was skipped")
                continue
            extracted, skipped = _extract_literal_strings(decompressed)
            texts.extend(extracted)
            skipped_literals += skipped
        if not texts:
            reason = (
                "no text layer found (encrypted, scanned, CID-without-ToUnicode or damaged) — "
                "text extraction unsupported; OCR is not attempted"
            )
            if skipped_literals:
                reason = (
                    "literal strings found but none decode as UTF-8 (CID font without ToUnicode) — "
                    "text extraction unsupported; no mojibake is emitted"
                )
            return ParsedRange(
                ok=False,
                parse_status="unsupported",
                locator_payload={"path": str(path), "page": page},
                coverage_limitations=[reason],
            )
        text = "\n".join(texts)
        parser = "minimal"
        limitations.append(
            "minimal parser extracts document-wide text; page-scoped mapping is unavailable, "
            f"so page={page} is the requested scope only"
        )
        if skipped_literals:
            limitations.append(
                f"{skipped_literals} non-UTF-8 literal(s) skipped (CID font without ToUnicode)"
            )
    if text and len(text) > PDF_MAX_PAGE_CHARS:
        text = text[:PDF_MAX_PAGE_CHARS]
        limitations.append(f"page text truncated at {PDF_MAX_PAGE_CHARS} characters")
    if not text or not text.strip():
        return ParsedRange(
            ok=False,
            parse_status="unsupported",
            locator_payload={"path": str(path), "page": page, "parser": parser},
            coverage_limitations=["page has no extractable text layer; OCR is not attempted"],
        )
    return ParsedRange(
        ok=True,
        text=text,
        excerpt_or_value=text,
        locator_payload={
            "path": str(path),
            "page": page,
            "page_count": page_count,
            "parser": parser,
            "text_span": None,
            "char_start": 0,
            "char_end": len(text),
        },
        coverage_limitations=limitations,
    )


def _extract_literal_strings(data: bytes) -> tuple[list[str], int]:
    import re as _re

    found: list[str] = []
    skipped = 0
    for match in _re.finditer(rb"\((?:[^()\\]|\\.)*\)", data):
        raw = match.group(0)[1:-1]
        raw = raw.replace(b"\\(", b"(").replace(b"\\)", b")").replace(b"\\\\", b"\\")
        try:
            found.append(raw.decode("utf-8"))
        except UnicodeDecodeError:
            skipped += 1
    return found, skipped


def git_blob(
    repo: Path | str,
    commit: str,
    relative_path: str,
    *,
    line_start: int | None = None,
    line_end: int | None = None,
) -> ParsedRange:
    """Read one file blob at a frozen commit (content-bound locator)."""
    repo = Path(repo)
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), "show", f"{commit}:{relative_path}"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return _fail(f"git show failed: {exc}")
    if proc.returncode != 0:
        return _fail(f"git blob not found: {relative_path}@{commit[:12]}")
    lines = proc.stdout.splitlines()
    start = max(1, line_start or 1)
    end = min(len(lines), line_end or len(lines))
    if start > len(lines):
        return _fail(f"line range {start} beyond blob end")
    excerpt = "\n".join(lines[start - 1 : end])
    char_start = sum(len(line) + 1 for line in lines[: start - 1])
    locator_payload = {
        "locator_type": "git",
        "commit": commit,
        "relative_path": relative_path,
        "line_start": start,
        "line_end": end,
        "diff_hunk": None,
        "char_start": char_start,
        "char_end": char_start + len(excerpt),
    }
    return ParsedRange(
        ok=True,
        text=excerpt,
        excerpt_or_value=excerpt,
        locator_payload=locator_payload,
    )


def test_ref(
    *,
    fixture_hash: str,
    argv_id: str,
    exit_code: int,
    stdout: str,
) -> dict:
    """Build a test locator payload without embedding absolute paths."""
    stdout_hash = hashlib.sha256(stdout.encode("utf-8")).hexdigest()
    return {
        "locator_type": "test",
        "locator_payload": {
            "fixture_hash": fixture_hash,
            "argv_id": argv_id,
            "exit_code": exit_code,
            "stdout_hash": stdout_hash,
        },
        "excerpt_or_value": None,
    }


def parse_decimal(value: Any) -> Decimal | None:
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
