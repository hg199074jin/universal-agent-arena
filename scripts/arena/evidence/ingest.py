"""Evidence ingest: from prepared copies to frozen per-run evidence artifacts.

Reads ONLY from prepared copies (Document ``workspace/input/``, Build worktree
roots); the live source root is never re-walked here. Writes
``runs/<id>/evidence/{manifest-summary.json,anchors.json,view/}`` with 0600
modes, plus the anchor dictionary consumed by judges/review (BA02 adds
structured re-parsers; this extractor version covers text/markdown/csv).
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import stat
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .anchors import (
    build_anchor_dictionary,
    content_hash,
    file_id,
    render_readable_view,
    resolve_anchor,
    make_evidence_ref,
)

EXTRACTOR_VERSION = "arena.evidence/1.2"  # 1.2: XLSX/PDF structured evidence (RC06)

DEFAULT_LIMITS: dict[str, Any] = {
    "max_files": 2000,
    "max_bytes_per_file": 64 * 1024 * 1024,
    "max_view_bytes": 2 * 1024 * 1024,
    "max_anchors_per_file": 20000,
    "max_csv_rows": 2000,
    "ingest_timeout_seconds": 300,
}

CSV_TYPE = "csv"
DOCX_TYPE = "docx"
XLSX_TYPE = "xlsx"
PDF_TYPE = "pdf"
BINARY_TYPE = "binary"
TEXT_TYPES = {"text", "markdown"}


def canonical(payload: dict) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


_BINARY_SUFFIXES = {
    ".zip", ".tar", ".gz", ".tgz", ".bz2", ".7z", ".rar", ".exe", ".dll", ".so",
    ".dylib", ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tiff", ".webp", ".mp3",
    ".mp4", ".mov", ".avi", ".bin", ".dat", ".doc", ".xls", ".ppt", ".pptx",
}


def _detect_type(path: Path) -> str:
    name = path.name.lower()
    if name.endswith(".csv") or name.endswith(".tsv"):
        return CSV_TYPE
    if name.endswith(".md") or name.endswith(".markdown"):
        return "markdown"
    if name.endswith(".docx"):
        return DOCX_TYPE
    if name.endswith((".xlsx", ".xlsm")):
        return XLSX_TYPE
    if name.endswith(".pdf"):
        return PDF_TYPE
    if path.suffix.lower() in _BINARY_SUFFIXES:
        return BINARY_TYPE
    return "text"


class IngestError(RuntimeError):
    """Ingest cannot complete safely (limits exceeded / binary content)."""


@dataclass
class EvidenceSnapshot:
    run_dir: Path
    input_snapshot_id: str
    snapshot_hash: str
    extractor_version: str
    manifest: dict
    anchors: dict[str, dict]
    summary_path: Path
    anchors_path: Path
    view_dir: Path
    _sources: list[dict] = field(default_factory=list)

    def __getitem__(self, key: str):
        if hasattr(self, key):
            return getattr(self, key)
        if key in self.manifest:
            return self.manifest[key]
        if key in self.anchors:
            return self.anchors[key]
        raise KeyError(key)

    def resolve_anchor(self, anchor_id_: str) -> dict | None:
        return resolve_anchor(self.anchors, anchor_id_)

    def make_evidence_ref(self, anchor_id_: str, *, excerpt: str | None = None, artifact_id: str | None = None) -> dict:
        anchor = self.resolve_anchor(anchor_id_)
        if anchor is None:
            raise KeyError(f"unknown anchor id: {anchor_id_}")
        return make_evidence_ref(
            anchor,
            input_snapshot_id=self.input_snapshot_id,
            excerpt=excerpt,
            artifact_id=artifact_id,
        )

    def legacy_ref(self, worker_ref: dict) -> dict:
        """V1 worker-result compatibility: locators stay unverified, no anchor."""
        if not isinstance(worker_ref, dict):
            raise TypeError("legacy worker evidence refs must be objects")
        locator = worker_ref.get("locator")
        if not isinstance(locator, str) or not locator:
            raise ValueError("legacy worker evidence requires a locator string")
        destination = canonical(
            {
                "input_snapshot_id": self.input_snapshot_id,
                "relative_path": worker_ref.get("relative_path"),
                "locator": locator,
            }
        )
        return {
            "ref_id": "E" + hashlib.sha256(destination.encode("utf-8")).hexdigest()[:16],
            "anchor_id": None,
            "artifact_id": worker_ref.get("relative_path"),
            "input_snapshot_id": self.input_snapshot_id,
            "source_hash": None,
            "locator_type": "legacy",
            "locator_payload": {"raw": locator},
            "excerpt_or_value": worker_ref.get("excerpt_or_value"),
            "extractor_version": self.extractor_version,
            "verification": "unverified",
        }

    def snapshot_meta(self) -> dict:
        return {
            "input_snapshot_id": self.input_snapshot_id,
            "snapshot_hash": self.snapshot_hash,
            "extractor_version": self.extractor_version,
            "file_count": self.manifest["file_count"],
            "anchor_count": len(self.anchors),
        }


def _walk_prepared(root: Path) -> list[tuple[str, Path]]:
    found: list[tuple[str, Path]] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(dirpath)
        for dirname in list(dirnames):
            path = current / dirname
            if path.is_symlink():
                raise IngestError(f"symlink inside prepared copy is not allowed: {path}")
            if path.name == ".git":
                dirnames.remove(dirname)
        for filename in filenames:
            if filename == ".git":
                # Linked worktrees carry .git as a FILE whose content differs
                # per worktree; git metadata is never evidence.
                continue
            path = current / filename
            if path.is_symlink():
                raise IngestError(f"symlink inside prepared copy is not allowed: {path}")
            found.append((path.relative_to(root).as_posix(), path))
    found.sort()
    return found


def _normalize_roots(prepared_roots: Iterable[Path] | Path | str) -> list[Path]:
    if isinstance(prepared_roots, (str, Path)):
        return [Path(prepared_roots)]
    return [Path(root) for root in prepared_roots]


def _line_start_offset(lines: list[str], index: int) -> int:
    return sum(len(line) + 1 for line in lines[: index - 1])


def _extract_text_anchors(path: Path, record: dict, sources: list[dict], limits: dict) -> None:
    # G05: bound the file BEFORE reading it into memory. The frozen copy is
    # read-only, and the post-read length check stays as a second guard.
    try:
        size = path.stat().st_size
    except OSError as exc:
        record["parse_status"] = "unsupported"
        record["coverage_limitations"].append(f"file is unreadable: {exc}")
        return
    if size > limits["max_bytes_per_file"]:
        record["parse_status"] = "unsupported"
        record["coverage_limitations"].append("file exceeds the text extractor byte cap")
        return
    data = path.read_bytes()
    if len(data) > limits["max_bytes_per_file"]:
        record["parse_status"] = "unsupported"
        record["coverage_limitations"].append("file exceeds the text extractor byte cap")
        return
    try:
        text = data.decode("utf-8")
        lines = text.splitlines()
    except UnicodeDecodeError:
        record["parse_status"] = "unsupported"
        record["coverage_limitations"].append("file is not UTF-8 text")
        return
    record["parse_status"] = "parsed"
    record["rows"] = len(lines)
    section: str | None = None
    emitted = 0
    for index, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        emitted += 1
        if emitted > limits["max_anchors_per_file"]:
            record["coverage_limitations"].append(
                f"anchor coverage truncated at {limits['max_anchors_per_file']} lines"
            )
            break
        if line.startswith("#"):
            section = line.lstrip("#").strip() or None
        sources.append(
            {
                "file_id": record["file_id"],
                "relative_path": record["relative_path"],
                "view_kind": record["type"],
                "text": text,
                "locator_type": "text",
                "locator_payload": {
                    "path": record["relative_path"],
                    "line_start": index,
                    "line_end": index,
                    "char_start": _line_start_offset(lines, index),
                    "char_end": _line_start_offset(lines, index) + len(line),
                    "section": section,
                },
                "excerpt_or_value": line,
                "source_hash": record["sha256"],
            }
        )


def _extract_csv_anchors(path: Path, record: dict, sources: list[dict], limits: dict) -> None:
    # G05: bound the file BEFORE reading, then stream rows so a wide/long CSV
    # is never materialised as one list. Parsing stops at max_csv_rows; the
    # limitation states that further rows were not parsed (never a silent cut).
    try:
        size = path.stat().st_size
    except OSError as exc:
        record["parse_status"] = "unsupported"
        record["coverage_limitations"].append(f"csv parse failed: {exc}")
        return
    if size > limits["max_bytes_per_file"]:
        record["parse_status"] = "unsupported"
        record["coverage_limitations"].append("file exceeds the csv extractor byte cap")
        return
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.reader(handle)
            header = next(reader, [])
            rows: list[list[str]] = []
            truncated = False
            for row in reader:
                if len(rows) >= limits["max_csv_rows"]:
                    truncated = True
                    break
                rows.append(row)
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        record["parse_status"] = "unsupported"
        record["coverage_limitations"].append(f"csv parse failed: {exc}")
        return
    record["parse_status"] = "parsed"
    record["columns"] = header
    record["rows"] = len(rows)
    if truncated:
        record["coverage_limitations"].append(
            f"csv anchor coverage truncated at {limits['max_csv_rows']} rows; "
            "further rows were not parsed"
        )
    text = "\n".join([",".join(header)] + [",".join(row) for row in rows])
    for index, row in enumerate(rows, start=1):
        # CR-027: serialize the anchor row with csv.writer, not a naive join —
        # a cell containing a comma must be quoted, or every downstream
        # csv.reader parse (baseline payment mapping, L2 row checks) splits at
        # the wrong positions and misaligns the columns.
        row_buffer = io.StringIO()
        csv.writer(row_buffer).writerow(row)
        row_text = row_buffer.getvalue().rstrip("\r\n")
        sources.append(
            {
                "file_id": record["file_id"],
                "relative_path": record["relative_path"],
                "view_kind": "csv",
                "text": text,
                "locator_type": "csv",
                "locator_payload": {
                    "path": record["relative_path"],
                    "row_id": f"r{index}",
                    "column_name": None,
                    "row_hash": content_hash(row_text),
                },
                "excerpt_or_value": row_text,
                "source_hash": record["sha256"],
            }
        )


MAX_ANCHOR_EXCERPT_CHARS = 64 * 1024


def _extract_xlsx_anchors(path: Path, record: dict, sources: list[dict], limits: dict) -> None:
    """One anchor per real cell: sheet/cell ref, raw/formula/cached value."""
    from .formats import xlsx_cells, xlsx_sheets

    sheets = xlsx_sheets(path)
    if not sheets.ok:
        record["parse_status"] = "unsupported"
        record["coverage_limitations"].extend(sheets.coverage_limitations)
        return
    names = [str(name) for name in sheets.locator_payload.get("sheets") or []]
    record["sheets"] = names
    emitted = 0
    rows = 0
    limitations: list[str] = []
    for name in names[:200]:
        parsed = xlsx_cells(path, sheet=name)
        if not parsed.ok:
            limitations.extend(f"{name}: {item}" for item in parsed.coverage_limitations)
            continue
        cells = parsed.locator_payload.get("cells") or []
        rows += len(cells)
        for cell in cells:
            if emitted >= limits["max_anchors_per_file"]:
                limitations.append(
                    f"xlsx anchor coverage truncated at {limits['max_anchors_per_file']} cells"
                )
                break
            ref = str(cell.get("ref") or "")
            kind = str(cell.get("kind") or "raw")
            value = str(cell.get("value") or "")
            formula = cell.get("formula")
            excerpt = value if value else (f"={formula}" if formula else "")
            if len(excerpt) > 4096:
                excerpt = excerpt[:4096]
                limitations.append(f"{name}!{ref}: cell value truncated at 4096 characters")
            locator = {
                "path": record["relative_path"],
                "sheet": name,
                "cell": ref,
                "cell_kind": kind,
            }
            display = f"{name}!{ref}={value}"
            if kind == "formula" and formula:
                display += f" [formula:={formula}]"
            sources.append(
                {
                    "file_id": record["file_id"],
                    "relative_path": record["relative_path"],
                    "view_kind": "xlsx",
                    "text": parsed.text,
                    "locator_type": "xlsx",
                    "locator_payload": locator,
                    "excerpt_or_value": excerpt,
                    "source_hash": record["sha256"],
                }
            )
            emitted += 1
        if emitted >= limits["max_anchors_per_file"]:
            break
    record["rows"] = rows
    record["parse_status"] = "parsed" if emitted else "unsupported"
    record["coverage_limitations"].extend(dict.fromkeys(limitations))


def _extract_pdf_anchors(path: Path, record: dict, sources: list[dict], limits: dict) -> None:
    """One anchor per REAL page when a page parser is available."""
    from .formats import pdf_text

    first = pdf_text(path, page=1)
    page_count = int((first.locator_payload or {}).get("page_count") or 0)
    if not first.ok:
        record["parse_status"] = "unsupported"
        record["coverage_limitations"].extend(first.coverage_limitations)
        return
    record["page_count"] = page_count
    emitted = 0
    limitations: list[str] = []
    page = 1
    while page <= max(page_count, 1) and emitted < limits["max_anchors_per_file"]:
        parsed = first if page == 1 else pdf_text(path, page=page)
        if not parsed.ok:
            limitations.extend(f"page {page}: {item}" for item in parsed.coverage_limitations)
            page += 1
            continue
        parser = str((parsed.locator_payload or {}).get("parser") or "unknown")
        excerpt = str(parsed.excerpt_or_value or "")
        if len(excerpt) > MAX_ANCHOR_EXCERPT_CHARS:
            excerpt = excerpt[:MAX_ANCHOR_EXCERPT_CHARS]
            limitations.append(
                f"page {page}: anchor excerpt truncated at {MAX_ANCHOR_EXCERPT_CHARS} characters"
            )
        locator = {
            "path": record["relative_path"],
            "page": page,
            "page_count": page_count,
            "parser": parser,
        }
        sources.append(
            {
                "file_id": record["file_id"],
                "relative_path": record["relative_path"],
                "view_kind": "pdf",
                "text": parsed.text,
                "locator_type": "pdf",
                "locator_payload": locator,
                "excerpt_or_value": excerpt,
                "source_hash": record["sha256"],
            }
        )
        limitations.extend(parsed.coverage_limitations)
        emitted += 1
        page += 1
    if page <= max(page_count, 1):
        limitations.append(
            f"pdf anchor coverage truncated at {limits['max_anchors_per_file']} pages of {page_count}"
        )
    record["parse_status"] = "parsed" if emitted else "unsupported"
    record["coverage_limitations"].extend(dict.fromkeys(limitations))


def ingest_snapshot(
    run_dir: Path | str,
    prepared_roots: Iterable[Path] | Path | str,
    *,
    limits: dict[str, Any] | None = None,
) -> EvidenceSnapshot:
    """Ingest one evidence snapshot from prepared copies.

    ``prepared_roots`` are the prepared copies of ONE workspace (Document
    ``input/`` dir, Build worktree root). Several roots are deduplicated with
    an identical-hash requirement; divergence fails closed.
    """
    run_dir = Path(run_dir)
    limits = {**DEFAULT_LIMITS, **(limits or {})}
    started = time.monotonic()
    roots = _normalize_roots(prepared_roots)
    if not roots:
        raise IngestError("ingest_snapshot requires at least one prepared copy")
    for root in roots:
        if not root.is_dir():
            raise IngestError(f"prepared copy is not a directory: {root}")

    files: dict[str, dict] = {}
    sources: list[dict] = []
    per_root_files: list[set[str]] = []
    for root in roots:
        # CR-030: track each root's file SET — the per-file hash check below
        # only catches a file present in SEVERAL roots; a root with an extra
        # or missing file used to be silently unioned into the manifest while
        # the run's workspaces actually disagreed.
        seen_this_root: set[str] = set()
        per_root_files.append(seen_this_root)
        for relative, path in _walk_prepared(root):
            seen_this_root.add(relative)
            stat_result = path.stat()
            if not stat.S_ISREG(stat_result.st_mode):
                raise IngestError(f"special file inside prepared copy: {relative}")
            digest = hashlib.sha256()
            with path.open("rb") as handle:
                for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                    digest.update(chunk)
            sha = digest.hexdigest()
            if relative in files:
                if files[relative]["sha256"] != sha or files[relative]["size"] != stat_result.st_size:
                    raise IngestError(f"prepared copies diverge on {relative!r}")
                continue
            files[relative] = {
                "file_id": file_id(relative),
                "relative_path": relative,
                "type": _detect_type(path),
                "size": stat_result.st_size,
                "sha256": sha,
                "parse_status": "unsupported",
                "coverage_limitations": [],
            }
            if len(files) > limits["max_files"]:
                raise IngestError(f"evidence manifest exceeds file limit {limits['max_files']}")

    if len(per_root_files) > 1:
        first_set = per_root_files[0]
        for root, seen in zip(roots[1:], per_root_files[1:]):
            if seen != first_set:
                only_here = sorted(seen - first_set)[:5]
                only_first = sorted(first_set - seen)[:5]
                raise IngestError(
                    "prepared copies diverge on file set "
                    f"({root.name}: extra={only_here} missing={only_first})"
                )

    for relative, record in sorted(files.items()):
        path = roots[0] / relative
        if record["type"] == CSV_TYPE:
            _extract_csv_anchors(path, record, sources, limits)
        elif record["type"] in TEXT_TYPES:
            _extract_text_anchors(path, record, sources, limits)
        elif record["type"] == DOCX_TYPE:
            _extract_docx_anchors(path, record, sources, limits)
        elif record["type"] == XLSX_TYPE:
            _extract_xlsx_anchors(path, record, sources, limits)
        elif record["type"] == PDF_TYPE:
            _extract_pdf_anchors(path, record, sources, limits)
        else:
            record["parse_status"] = "unsupported"
            record["coverage_limitations"].append(
                f"binary/unsupported file type is not parsed: {record['type']}"
            )
        if time.monotonic() - started > limits["ingest_timeout_seconds"]:
            raise IngestError("evidence ingest exceeded the time budget")

    files_list = []
    for record in (files[k] for k in sorted(files)):
        files_list.append(
            {
                "file_id": record["file_id"],
                "relative_path": record["relative_path"],
                "type": record["type"],
                "size": record["size"],
                "sha256": record["sha256"],
                "page_count": record.get("page_count"),
                "sheets": (
                    record.get("sheets")
                    if record["type"] in {XLSX_TYPE, CSV_TYPE}
                    else []
                ),
                "columns": record.get("columns", []),
                "rows": record.get("rows"),
                "parse_status": record["parse_status"],
                "coverage_limitations": record["coverage_limitations"],
            }
        )

    input_snapshot_id = hashlib.sha256(
        canonical(
            {
                "extractor_version": EXTRACTOR_VERSION,
                "files": [
                    {
                        "file_id": r["file_id"],
                        "relative_path": r["relative_path"],
                        "sha256": r["sha256"],
                        "size": r["size"],
                        "type": r["type"],
                    }
                    for r in files_list
                ],
            }
        ).encode("utf-8")
    ).hexdigest()
    anchors = build_anchor_dictionary(sources, input_snapshot_id=input_snapshot_id, extractor_version=EXTRACTOR_VERSION)

    evidence_dir = run_dir / "evidence"
    evidence_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    view_dir = evidence_dir / "view"
    written_views = render_readable_view(view_dir, sources)

    manifest = {
        "input_snapshot_id": input_snapshot_id,
        "file_count": len(files_list),
        "files": files_list,
        "extractor_version": EXTRACTOR_VERSION,
        "limits": limits,
        "ingest_seconds": round(time.monotonic() - started, 3),
    }

    def _write_private(path: Path, payload: Any) -> None:
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)

    summary_path = evidence_dir / "manifest-summary.json"
    anchors_path = evidence_dir / "anchors.json"
    _write_private(summary_path, manifest)
    _write_private(anchors_path, anchors)

    snapshot_hash = hashlib.sha256(
        canonical(
            {
                "input_snapshot_id": input_snapshot_id,
                "extractor_version": EXTRACTOR_VERSION,
                "files": sorted((f["file_id"], f["sha256"]) for f in files_list),
                "anchors": sorted((k, a["content_hash"]) for k, a in anchors.items()),
            }
        ).encode("utf-8")
    ).hexdigest()

    return EvidenceSnapshot(
        run_dir=run_dir,
        input_snapshot_id=input_snapshot_id,
        snapshot_hash=snapshot_hash,
        extractor_version=EXTRACTOR_VERSION,
        manifest=manifest,
        anchors=anchors,
        summary_path=summary_path,
        anchors_path=anchors_path,
        view_dir=view_dir,
        _sources=sources,
    )


def _extract_docx_anchors(path: Path, record: dict, sources: list[dict], limits: dict) -> None:
    """DOCX anchors: one per paragraph, one per table row (BB01)."""
    from .docx import _parse_blocks, read_docx

    parsed = read_docx(path)
    record["parse_status"] = parsed.parse_status
    record["coverage_limitations"] = parsed.coverage_limitations
    record["rows"] = parsed.locator_payload.get("block_end", 0)
    if not parsed.ok:
        return
    try:
        document = _document_bytes(path)
    except IngestError as exc:
        record["parse_status"] = "unsupported"
        record["coverage_limitations"].append(str(exc))
        return
    blocks = _parse_blocks(document)
    emitted = 0
    limitations: list[str] = []

    def _truncated() -> str:
        return f"docx anchor coverage truncated at {limits['max_anchors_per_file']} blocks"

    for index, block in enumerate(blocks):
        if emitted >= limits["max_anchors_per_file"]:
            limitations.append(_truncated())
            break
        if block["kind"] == "paragraph":
            locator = {
                "path": record["relative_path"],
                "block_index": index,
                "section": None,
            }
            sources.append(
                {
                    "file_id": record["file_id"],
                    "relative_path": record["relative_path"],
                    "view_kind": "docx",
                    "text": parsed.text,
                    "locator_type": "docx",
                    "locator_payload": locator,
                    "excerpt_or_value": block["text"],
                    "source_hash": record["sha256"],
                }
            )
            emitted += 1
        elif block["kind"] == "table":
            for row_index, row in enumerate(block["rows"]):
                if emitted >= limits["max_anchors_per_file"]:
                    limitations.append(_truncated())
                    break
                locator = {
                    "path": record["relative_path"],
                    "block_index": index,
                    "section": None,
                    "table_id": block["table_id"],
                    "row": row_index,
                }
                sources.append(
                    {
                        "file_id": record["file_id"],
                        "relative_path": record["relative_path"],
                        "view_kind": "docx",
                        "text": parsed.text,
                        "locator_type": "docx",
                        "locator_payload": locator,
                        "excerpt_or_value": "|".join(row),
                        "source_hash": record["sha256"],
                    }
                )
                emitted += 1
    record["coverage_limitations"].extend(dict.fromkeys(limitations))


def _document_bytes(path: Path) -> bytes:
    """CR-017: the DOCX body is read through the SAME bounded ZIP loader as
    ``read_docx`` — never a raw ``zipfile.read`` that decompresses unbounded."""
    from .formats import (
        XLSX_MAX_MEMBER_BYTES,
        XLSX_MAX_MEMBERS,
        XLSX_MAX_RATIO,
        XLSX_MAX_TOTAL_BYTES,
        load_bounded_zip_members,
    )

    members, reason = load_bounded_zip_members(
        path,
        max_members=XLSX_MAX_MEMBERS,
        max_member=XLSX_MAX_MEMBER_BYTES,
        max_total=XLSX_MAX_TOTAL_BYTES,
        max_ratio=XLSX_MAX_RATIO,
        label="docx",
    )
    if reason is not None:
        raise IngestError(f"docx body unreadable: {reason}")
    document = members.get("word/document.xml")
    if document is None:
        raise IngestError("docx has no word/document.xml part")
    return document
