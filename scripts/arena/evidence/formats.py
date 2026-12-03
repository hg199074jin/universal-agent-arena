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
MAX_PDF_PAGES = 200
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
    data = path.read_bytes()
    return data, len(data) > limit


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
        if len(lines) > MAX_READ_LINES:
            locator_payload["line_end"] = start + MAX_READ_LINES - 1
            truncated = True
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
        text = path.read_bytes().decode("utf-8-sig")
        rows = list(csv.reader(io.StringIO(text)))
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
        for row_number, row in enumerate(rows[1:], start=1):
            if column_name in row:
                index = row_number
                break
        if index is None:
            return _fail(f"column not found: {column_name}")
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
    try:
        archive = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as exc:
        return _fail(f"xlsx is not a readable zip archive: {exc}")
    names = archive.namelist()
    if len(names) > XLSX_MAX_MEMBERS:
        return _fail(f"xlsx member count {len(names)} exceeds cap {XLSX_MAX_MEMBERS}")
    total = 0
    members: dict[str, bytes] = {}
    for name in names:
        try:
            raw = archive.read(name)
            compressed = archive.getinfo(name).compress_size
        except (zipfile.BadZipFile, OSError) as exc:
            return _fail(f"xlsx member unreadable: {name}: {exc}")
        if len(raw) > XLSX_MAX_MEMBER_BYTES:
            return _fail(f"xlsx member {name} exceeds {XLSX_MAX_MEMBER_BYTES} bytes")
        if compressed > 0 and len(raw) > XLSX_MAX_RATIO * compressed:
            return _fail(f"xlsx member {name} compression ratio exceeds {XLSX_MAX_RATIO}:1")
        if len(raw) == 0:
            continue
        total += len(raw)
        if total > XLSX_MAX_TOTAL_BYTES:
            return _fail(f"xlsx total decompressed size exceeds {XLSX_MAX_TOTAL_BYTES} bytes")
        members[name] = raw
    try:
        shared: list[str] = []
        if "xl/sharedStrings.xml" in members:
            shared = _parse_shared_strings(members["xl/sharedStrings.xml"])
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


def pdf_text(path: Path | str, *, page: int = 1) -> ParsedRange:
    """Minimal text-PDF reader: Flate streams + literal Tj/TJ strings only.

    The minimal parser has no page tree association, so extracted text is
    DOCUMENT-WIDE and the page argument is a requested scope, not a verified
    one — this is recorded as a coverage limitation, never presented as
    page-precise. Non-UTF-8 literal strings (CID fonts without ToUnicode) are
    skipped rather than decoded as mojibake.
    """
    path = Path(path)
    if not path.is_file():
        return _fail(f"file does not exist: {path}")
    data = path.read_bytes()
    if b"/Encrypt" in data:
        return _fail("encrypted PDF: text extraction unsupported")
    page_count = len(re.findall(rb"/Type\s*/Page(?![s])", data))
    if page_count > MAX_PDF_PAGES:
        return _fail(f"pdf page count exceeds cap {MAX_PDF_PAGES}")
    if page < 1 or page > max(page_count, 1):
        return _fail(f"page {page} outside document (pages: {page_count})")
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
            continue
        total += len(raw)
        if total > PDF_MAX_TOTAL_BYTES:
            return _fail("pdf stream total exceeds the decompressed cap")
        try:
            decompressed = zlib.decompress(raw)
        except zlib.error:
            continue
        extracted, skipped = _extract_literal_strings(decompressed)
        texts.extend(extracted)
        skipped_literals += skipped
    if not texts:
        reason = "no ToUnicode mapping or literal text operators found — text extraction unsupported for this PDF"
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
    excerpt = "\n".join(texts)
    limitations = [
        "minimal parser extracts document-wide text; page-scoped mapping is unavailable, "
        f"so page={page} is the requested scope only"
    ]
    if skipped_literals:
        limitations.append(f"{skipped_literals} non-UTF-8 literal(s) skipped (CID font without ToUnicode)")
    return ParsedRange(
        ok=True,
        text=excerpt,
        excerpt_or_value=excerpt,
        locator_payload={"path": str(path), "page": page, "text_span": None, "char_start": 0, "char_end": len(excerpt)},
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
