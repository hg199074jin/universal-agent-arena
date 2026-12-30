"""S05/F-R03: the production read-only evidence tools for judge models.

The contract (10 §3) allows exactly four tools, each bound to the evaluator's
authorized run:

- ``get_manifest({run_id})`` — the frozen input summary;
- ``get_anchor({run_id, anchor_id})`` — locator, excerpt/value and content hash;
- ``read_range({run_id, file_id, locator_type, locator_payload})`` — a bounded
  range actually parsed from the frozen prepared copy;
- ``get_check_result({run_id, check_id})`` — a deterministic check's real
  layer/status/reason/actual.

Security is server-side and fail-closed: the model cannot widen its own scope.
Every argument is allow-listed, ``run_id`` must equal the evaluator's run,
paths are never accepted (the file is resolved from ``file_id`` and its sha256
must still match the frozen manifest), out-of-range reads are refused, and a
result is bounded before it ever reaches the model. Write/Shell/network/oracle
tools do not exist here; an unknown tool name aborts the role instead of being
silently ignored.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

MAX_RESULT_BYTES = 16 * 1024
MAX_RANGE_CHARS = 4000
MAX_READ_LINES = 500
MAX_TRACKED_CALLS = 32

TOOL_NAMES = ("get_manifest", "get_anchor", "read_range", "get_check_result")

_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_ROW_ID = re.compile(r"^[rR][1-9][0-9]{0,5}$")
_LOCATOR_TYPES = {"text", "markdown", "csv", "docx", "git", "xlsx", "pdf"}

_MANIFEST_SCHEMA = {
    "type": "object",
    "properties": {"run_id": {"type": "string", "description": "the authorized run id"}},
    "required": ["run_id"],
    "additionalProperties": False,
}
_ANCHOR_SCHEMA = {
    "type": "object",
    "properties": {
        "run_id": {"type": "string"},
        "anchor_id": {"type": "string", "description": "an anchor id from the evidence context"},
    },
    "required": ["run_id", "anchor_id"],
    "additionalProperties": False,
}
_RANGE_SCHEMA = {
    "type": "object",
    "properties": {
        "run_id": {"type": "string"},
        "file_id": {"type": "string", "description": "a file id from get_manifest"},
        "locator_type": {"type": "string", "enum": sorted(_LOCATOR_TYPES)},
        "locator_payload": {
            "type": "object",
            "description": (
                "range fields only; never a path. text/markdown: line_start/line_end/section; "
                "csv: row_id/column_name; docx: block_index/section/table_id/row; git: commit/"
                "relative_path/line_start/line_end; xlsx: sheet/cell/cell_kind; pdf: page"
            ),
        },
    },
    "required": ["run_id", "file_id", "locator_type", "locator_payload"],
    "additionalProperties": False,
}
_CHECK_SCHEMA = {
    "type": "object",
    "properties": {"run_id": {"type": "string"}, "check_id": {"type": "string"}},
    "required": ["run_id", "check_id"],
    "additionalProperties": False,
}

_DESCRIPTIONS = {
    "get_manifest": "Read the frozen input manifest (files, hashes, parse status) for this run.",
    "get_anchor": "Read one frozen evidence anchor: locator, excerpt/value and content hash.",
    "read_range": "Read a bounded range from the frozen input; paths are never accepted.",
    "get_check_result": "Read one deterministic evidence check's layer, status, reason and actual value.",
}

_ALLOWED_LOCATOR_KEYS = {
    "text": {"line_start", "line_end", "section"},
    "markdown": {"section", "line_start", "line_end"},
    "csv": {"row_id", "column_name"},
    "docx": {"block_index", "section", "table_id", "row"},
    "git": {"commit", "relative_path", "line_start", "line_end"},
    "xlsx": {"sheet", "cell", "cell_kind"},
    "pdf": {"page"},
}


class ToolError(RuntimeError):
    """The requested tool call is unauthorized, out of range or unparseable."""


class ToolInputError(ToolError):
    """A well-scoped call with invalid arguments; the model may correct it.

    RC13: a malformed anchor id / row id / range is a model mistake, not an
    attempt to widen scope. Returning an error result lets the bounded tool
    loop continue; authorization, path-escape and integrity failures still
    raise plain ``ToolError`` and abort the role.
    """


def tools_for_provider(provider: str) -> list[dict[str, Any]]:
    """Provider-accurate tool declarations (OpenAI functions / Anthropic tools)."""
    specs = [
        ("get_manifest", _MANIFEST_SCHEMA),
        ("get_anchor", _ANCHOR_SCHEMA),
        ("read_range", _RANGE_SCHEMA),
        ("get_check_result", _CHECK_SCHEMA),
    ]
    if provider == "anthropic-compatible":
        return [
            {"name": name, "description": _DESCRIPTIONS[name], "input_schema": schema}
            for name, schema in specs
        ]
    return [
        {
            "type": "function",
            "function": {
                "name": name,
                "description": _DESCRIPTIONS[name],
                "parameters": schema,
            },
        }
        for name, schema in specs
    ]


def _clip(text: str, limit: int = MAX_RANGE_CHARS) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    return text[:limit], True


def _json_size(payload: Any) -> int:
    return len(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8"))


def _bounded(payload: dict[str, Any], *, text_key: str | None = None,
             max_bytes: int = MAX_RESULT_BYTES) -> dict[str, Any]:
    """Bound a tool result; trim the large text field before anything else."""
    result = dict(payload)
    if _json_size(result) <= max_bytes:
        return result
    if text_key and isinstance(result.get(text_key), str):
        text = result[text_key]
        # Binary-search the largest prefix that still fits.
        low, high = 0, len(text)
        while low < high:
            middle = (low + high + 1) // 2
            candidate = dict(result)
            candidate[text_key] = text[:middle]
            candidate["truncated"] = True
            if _json_size(candidate) <= max_bytes:
                low = middle
            else:
                high = middle - 1
        result[text_key] = text[:low]
        result["truncated"] = True
    # List-shaped results (a large manifest/check list) are trimmed by halves
    # until they fit; the model can still page through the bounded anchors.
    for key in ("files", "checks", "coverage_limitations"):
        values = result.get(key)
        if not isinstance(values, list):
            continue
        while values and _json_size(result) > max_bytes:
            values = values[: len(values) // 2]
            result[key] = values
            result["truncated"] = True
    if _json_size(result) > max_bytes:
        raise ToolError("tool result exceeds the configured byte limit")
    return result


def _read_json(path: Path) -> Any:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ToolError(f"evidence artifact is unreadable: {path.name}") from exc
    if len(raw) > 8 * 1024 * 1024:
        raise ToolError(f"evidence artifact is too large: {path.name}")
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ToolError(f"evidence artifact is not valid JSON: {path.name}") from exc


def _validated_id(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not _SAFE_ID.fullmatch(value):
        raise ToolInputError(f"{field_name} must be a simple identifier")
    return value


def _run_id_from(run_dir: Path) -> str:
    try:
        manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return run_dir.name
    value = manifest.get("run_id")
    return value if isinstance(value, str) and value else run_dir.name


@dataclass
class EvidenceToolScope:
    """One evaluator call's read-only scope, bound to exactly one run."""

    run_dir: Path
    run_id: str
    max_result_bytes: int = MAX_RESULT_BYTES
    max_range_chars: int = MAX_RANGE_CHARS
    calls: int = 0
    _manifest: dict[str, Any] | None = field(default=None, repr=False)
    _anchors: dict[str, Any] | None = field(default=None, repr=False)

    @classmethod
    def for_run(cls, run_dir: Path, *, run_id: str | None = None,
                max_result_bytes: int = MAX_RESULT_BYTES,
                max_range_chars: int = MAX_RANGE_CHARS) -> "EvidenceToolScope":
        run_dir = Path(run_dir)
        expected = run_id or _run_id_from(run_dir)
        return cls(
            run_dir=run_dir,
            run_id=expected,
            max_result_bytes=max_result_bytes,
            max_range_chars=max_range_chars,
        )

    # --- artifact readers ---------------------------------------------------
    def _summary(self) -> dict[str, Any]:
        if self._manifest is None:
            data = _read_json(Path(self.run_dir) / "evidence" / "manifest-summary.json")
            self._manifest = data if isinstance(data, dict) else {}
        return self._manifest

    def _anchor_doc(self) -> dict[str, Any]:
        if self._anchors is None:
            data = _read_json(Path(self.run_dir) / "evidence" / "anchors.json")
            self._anchors = data if isinstance(data, dict) else {}
        return self._anchors

    def _file_record(self, file_id: str) -> dict[str, Any]:
        for record in self._summary().get("files") or []:
            if isinstance(record, dict) and record.get("file_id") == file_id:
                return record
        raise ToolInputError(f"unknown file_id: {file_id}")

    def _relative_path(self, file_id: str) -> str:
        relative = self._file_record(file_id).get("relative_path")
        if not isinstance(relative, str) or not relative:
            raise ToolError(f"file {file_id} has no frozen relative path")
        return relative

    # --- tool entry point ---------------------------------------------------
    def call(self, name: Any, arguments: Any) -> dict[str, Any]:
        if name not in TOOL_NAMES:
            raise ToolError(f"tool {name!r} is not in the read-only allow-list")
        if not isinstance(arguments, dict):
            raise ToolError("tool arguments must be an object")
        self.calls += 1
        if self.calls > MAX_TRACKED_CALLS:
            raise ToolError("tool-call limit exceeded")
        run_id = arguments.get("run_id")
        if run_id != self.run_id:
            # The model may not name another run; the evaluator's run is the
            # only authorized scope.
            raise ToolError("run_id does not match the evaluator's authorized run")
        if name == "get_manifest":
            self._only_keys(arguments, {"run_id"})
            return self._get_manifest()
        if name == "get_anchor":
            self._only_keys(arguments, {"run_id", "anchor_id"})
            return self._get_anchor(_validated_id(arguments.get("anchor_id"), "anchor_id"))
        if name == "get_check_result":
            self._only_keys(arguments, {"run_id", "check_id"})
            return self._get_check(_validated_id(arguments.get("check_id"), "check_id"))
        self._only_keys(arguments, {"run_id", "file_id", "locator_type", "locator_payload"})
        return self._read_range(
            _validated_id(arguments.get("file_id"), "file_id"),
            arguments.get("locator_type"),
            arguments.get("locator_payload"),
        )

    @staticmethod
    def _only_keys(arguments: dict[str, Any], allowed: set[str]) -> None:
        extra = set(arguments) - allowed
        if extra:
            raise ToolError(f"unexpected tool argument(s): {sorted(extra)}")

    # --- implementations ----------------------------------------------------
    def _get_manifest(self) -> dict[str, Any]:
        summary = self._summary()
        files = []
        for record in summary.get("files") or []:
            if not isinstance(record, dict):
                continue
            files.append({
                "file_id": record.get("file_id"),
                "relative_path": record.get("relative_path"),
                "type": record.get("type"),
                "size": record.get("size"),
                "sha256": record.get("sha256"),
                "parse_status": record.get("parse_status"),
                "coverage_limitations": record.get("coverage_limitations") or [],
                "columns": record.get("columns") or [],
                "rows": record.get("rows"),
            })
        checks = [
            {
                "check_id": check.get("check_id"),
                "claim_id": check.get("claim_id"),
                "layer": check.get("layer"),
                "status": check.get("status"),
            }
            for check in (summary.get("checks") or [])
            if isinstance(check, dict)
        ]
        payload = {
            "run_id": self.run_id,
            "input_snapshot_id": summary.get("input_snapshot_id"),
            "extractor_version": summary.get("extractor_version"),
            "file_count": summary.get("file_count", len(files)),
            "files": files,
            "checks": checks,
            "coverage_limitations": summary.get("coverage_limitations") or [],
        }
        return _bounded(payload, max_bytes=self.max_result_bytes)

    def _sanitized_locator(self, file_id: str, anchor: dict[str, Any]) -> dict[str, Any]:
        raw = anchor.get("locator_payload")
        if not isinstance(raw, dict):
            raw = anchor.get("locator") if isinstance(anchor.get("locator"), dict) else {}
        locator = {
            key: value
            for key, value in raw.items()
            if key not in {"path", "file_path", "absolute_path", "source_root"}
        }
        # The model never sees an absolute host path; the frozen relative path
        # is the only path-shaped field it may receive.
        locator["relative_path"] = self._relative_path(file_id)
        return locator

    def _get_anchor(self, anchor_id: str) -> dict[str, Any]:
        anchor = self._anchor_doc().get(anchor_id)
        if not isinstance(anchor, dict):
            raise ToolInputError(f"unknown anchor_id: {anchor_id}")
        file_id = anchor.get("file_id")
        if not isinstance(file_id, str) or not file_id:
            raise ToolError(f"anchor {anchor_id} has no file binding")
        excerpt = anchor.get("excerpt_or_value")
        if isinstance(excerpt, str):
            excerpt, clipped = _clip(excerpt, min(MAX_RANGE_CHARS, self.max_range_chars))
        elif excerpt is None:
            excerpt, clipped = None, False
        else:
            excerpt, clipped = str(excerpt), False
            excerpt, clipped = _clip(excerpt, min(MAX_RANGE_CHARS, self.max_range_chars))
        payload = {
            "run_id": self.run_id,
            "anchor_id": anchor_id,
            "file_id": file_id,
            "relative_path": self._relative_path(file_id),
            "locator_type": anchor.get("locator_type"),
            "locator_payload": self._sanitized_locator(file_id, anchor),
            "excerpt_or_value": excerpt,
            "content_hash": anchor.get("content_hash"),
            "source_hash": anchor.get("source_hash"),
            "input_snapshot_id": anchor.get("input_snapshot_id"),
            "extractor_version": anchor.get("extractor_version"),
            "truncated": clipped,
        }
        return _bounded(payload, text_key="excerpt_or_value", max_bytes=self.max_result_bytes)

    def _safe_relative(self, relative_path: str) -> PurePosixPath:
        if not isinstance(relative_path, str) or not relative_path:
            raise ToolError("frozen file has no relative path")
        path = PurePosixPath(relative_path)
        if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
            raise ToolError("frozen relative path is unsafe")
        return path

    def _prepared_roots(self) -> list[Path]:
        """Roots that may hold the frozen prepared copy of an input file.

        RC13: production prepares Document workspaces under the configured
        ``workspace_root`` (outside the run dir), recorded as each worker's
        ``cwd`` in worker-runtime.json. The tool previously searched only
        run_dir/workspaces and run_dir/attempts, so every real ``read_range``
        failed with "the frozen copy is not available". A workspace root is
        trusted ONLY when it comes from the run's own runtime record; the
        candidate is still hash-verified against the frozen manifest.
        """
        roots: list[Path] = []
        for base in (Path(self.run_dir) / "workspaces", Path(self.run_dir) / "attempts"):
            for root in sorted(base.glob("*")):
                if root.is_dir() and not root.is_symlink():
                    roots.append(root)
        try:
            runtime = json.loads((Path(self.run_dir) / "worker-runtime.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            runtime = {}
        workers = runtime.get("workers") if isinstance(runtime, dict) else None
        for worker in workers or []:
            if not isinstance(worker, dict):
                continue
            cwd = worker.get("cwd")
            if not isinstance(cwd, str) or not cwd:
                continue
            root = Path(cwd)
            if root.is_absolute() and root.is_dir() and not root.is_symlink():
                roots.append(root)
        return list(dict.fromkeys(roots))

    def _resolve_prepared_file(self, record: dict[str, Any]) -> Path:
        relative = self._safe_relative(str(record.get("relative_path") or ""))
        expected_hash = record.get("sha256")
        if not isinstance(expected_hash, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", expected_hash):
            # A frozen file without its content hash is not hash-bound: it is
            # not trustworthy evidence, so refuse rather than read it.
            raise ToolError("the frozen file record has no sha256 binding")
        candidates: list[tuple[Path, Path]] = []
        for root in self._prepared_roots():
            candidates.append((root, root / "input" / Path(*relative.parts)))
            candidates.append((root, root / Path(*relative.parts)))
        mismatched = False
        for root, candidate in candidates:
            if not candidate.is_file() or candidate.is_symlink():
                continue
            if not _is_within(candidate, root):
                continue
            try:
                digest = hashlib.sha256(candidate.read_bytes()).hexdigest()
            except OSError:
                continue
            if digest == expected_hash.lower():
                return candidate
            mismatched = True
        if mismatched:
            raise ToolError("the frozen copy no longer matches its recorded sha256")
        raise ToolError("the frozen copy is not available for this file")

    def _read_range(self, file_id: str, locator_type: Any, locator_payload: Any) -> dict[str, Any]:
        if locator_type not in _LOCATOR_TYPES:
            raise ToolInputError(f"unsupported locator_type: {locator_type!r}")
        if not isinstance(locator_payload, dict):
            raise ToolInputError("locator_payload must be an object")
        # get_anchor exposes the frozen relative_path inside the locator (the
        # model has no host paths). It is redundant with file_id, so accept it
        # only when it equals the frozen record — never as a path input.
        locator_payload = dict(locator_payload)
        supplied_relative = locator_payload.pop("relative_path", None)
        allowed = _ALLOWED_LOCATOR_KEYS[locator_type]
        extra = set(locator_payload) - allowed
        if extra:
            # This is the path/Shell/escape gate: only known range fields pass.
            raise ToolError(f"locator_payload field(s) are not allowed: {sorted(extra)}")
        for value in locator_payload.values():
            if isinstance(value, str) and ("\x00" in value or "\n" in value or "\r" in value):
                raise ToolError("locator_payload contains control characters")
        record = self._file_record(file_id)
        if supplied_relative is not None:
            if not isinstance(supplied_relative, str) or supplied_relative != record.get("relative_path"):
                raise ToolInputError("relative_path does not match the frozen file")
            if locator_type == "git":
                locator_payload["relative_path"] = supplied_relative
        file_type = record.get("type")
        if locator_type == "git":
            pass  # a git locator addresses the frozen worktree, not the parser type
        elif locator_type in {"text", "markdown"}:
            if file_type not in {"text", "markdown"}:
                raise ToolInputError("locator_type does not match the frozen file type")
        elif locator_type != file_type:
            raise ToolInputError("locator_type does not match the frozen file type")
        path = self._resolve_prepared_file(record)
        if locator_type in {"text", "markdown"}:
            from ..evidence.formats import read_markdown, read_text

            section = locator_payload.get("section")
            if section is not None:
                if not isinstance(section, str) or len(section) > 200:
                    raise ToolInputError("section must be a bounded string")
                parsed = read_markdown(path, section=section)
            else:
                line_start = _bounded_int(locator_payload, "line_start", 1, 10_000_000)
                line_end = _bounded_int(locator_payload, "line_end", 1, 10_000_000)
                if line_start is not None and line_end is not None:
                    if line_end < line_start:
                        raise ToolInputError("line_end must be >= line_start")
                    if line_end - line_start + 1 > MAX_READ_LINES:
                        raise ToolInputError(f"line range exceeds {MAX_READ_LINES} lines")
                parsed = read_text(path, line_start=line_start, line_end=line_end)
        elif locator_type == "csv":
            from ..evidence.formats import csv_reader

            row_id = locator_payload.get("row_id")
            column_name = locator_payload.get("column_name")
            if row_id is not None and (not isinstance(row_id, str) or not _ROW_ID.fullmatch(row_id)):
                raise ToolInputError("row_id must look like r1")
            if column_name is not None and (not isinstance(column_name, str) or len(column_name) > 128):
                raise ToolInputError("column_name must be a bounded string")
            if row_id is None and column_name is None:
                raise ToolInputError("csv read_range requires row_id or column_name")
            parsed = csv_reader(path, row_id=row_id, column_name=column_name)
        elif locator_type == "docx":
            from ..evidence.docx import _parse_blocks, read_docx

            parsed = read_docx(path)
            if parsed.ok:
                excerpt, parsed_locator = _docx_range(path, locator_payload)
                if excerpt is None:
                    raise ToolInputError("docx block/table range was not found")
                parsed.text = excerpt
                parsed.excerpt_or_value = excerpt
                parsed.locator_payload = parsed_locator
        elif locator_type == "xlsx":
            from ..evidence.formats import xlsx_cells

            sheet = locator_payload.get("sheet")
            cell_ref = locator_payload.get("cell")
            cell_kind = locator_payload.get("cell_kind") or "raw"
            if not isinstance(sheet, str) or not sheet or len(sheet) > 128:
                raise ToolInputError("xlsx sheet must be a bounded string")
            if not isinstance(cell_ref, str) or not re.fullmatch(r"[A-Z]{1,3}[1-9][0-9]{0,6}", cell_ref):
                raise ToolInputError("xlsx cell must look like A1")
            if cell_kind not in {"raw", "formula", "cached"}:
                raise ToolInputError("xlsx cell_kind must be raw/formula/cached")
            parsed = xlsx_cells(path, sheet=sheet)
            if not parsed.ok:
                raise ToolInputError("; ".join(parsed.coverage_limitations) or "xlsx sheet unreadable")
            cells = parsed.locator_payload.get("cells") or []
            chosen = None
            for cell in cells:
                if cell.get("ref") != cell_ref:
                    continue
                if cell_kind == "formula" and cell.get("kind") != "formula":
                    continue
                if cell_kind == "cached" and cell.get("kind") != "formula":
                    continue
                if cell_kind == "raw" and cell.get("kind") == "formula":
                    continue
                chosen = cell
                break
            if chosen is None:
                raise ToolInputError(f"xlsx cell {sheet}!{cell_ref} ({cell_kind}) was not found")
            value = str(chosen.get("value") or "")
            formula = chosen.get("formula")
            excerpt = value if value else (f"={formula}" if formula else "")
            parsed.text = excerpt
            parsed.excerpt_or_value = excerpt
            parsed.locator_payload = {
                "path": str(path),
                "sheet": sheet,
                "cell": cell_ref,
                "cell_kind": chosen.get("kind") or "raw",
            }
            if chosen.get("kind") == "formula" and formula:
                parsed.coverage_limitations = list(parsed.coverage_limitations) + [
                    f"formula cell cached value used; formula: ={formula}"
                ]
        elif locator_type == "pdf":
            from ..evidence.formats import pdf_text

            page = _bounded_int(locator_payload, "page", 1, 200)
            if page is None:
                raise ToolInputError("pdf read_range requires page")
            parsed = pdf_text(path, page=page)
        else:  # git
            from ..evidence.formats import git_blob

            commit = locator_payload.get("commit")
            relative = locator_payload.get("relative_path")
            if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-fA-F]{7,64}", commit):
                raise ToolInputError("git commit must be a hex revision")
            if not isinstance(relative, str) or relative != record.get("relative_path"):
                raise ToolError("git relative_path must equal the frozen file path")
            # 10 §3 says CONTROLLED snapshot: only the run's frozen source head
            # (or a commit already cited by that file's frozen anchors) may be
            # read, never arbitrary history of the operator's repository.
            if commit.lower() not in self._allowed_git_commits(file_id):
                raise ToolError("git commit is not part of this run's frozen source")
            line_start = _bounded_int(locator_payload, "line_start", 1, 10_000_000)
            line_end = _bounded_int(locator_payload, "line_end", 1, 10_000_000)
            if line_start is not None and line_end is not None:
                if line_end < line_start or line_end - line_start + 1 > MAX_READ_LINES:
                    raise ToolInputError("git line range is invalid or too large")
            parsed = git_blob(self._git_root(record), commit, relative,
                              line_start=line_start, line_end=line_end)
        if not parsed.ok:
            raise ToolInputError("; ".join(parsed.coverage_limitations) or "range could not be parsed")
        text = parsed.excerpt_or_value if parsed.excerpt_or_value is not None else parsed.text
        text, clipped = _clip(str(text), min(MAX_RANGE_CHARS, self.max_range_chars))
        payload = {
            "run_id": self.run_id,
            "file_id": file_id,
            "relative_path": record.get("relative_path"),
            "locator_type": locator_type,
            "locator_payload": {
                key: value
                for key, value in (parsed.locator_payload or {}).items()
                if key not in {"path", "file_path", "absolute_path", "source_root"}
            },
            "excerpt": text,
            "excerpt_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            "range_chars": len(text),
            "truncated": bool(clipped or parsed.truncated),
            "coverage_limitations": parsed.coverage_limitations,
            "source_sha256": record.get("sha256"),
        }
        return _bounded(payload, text_key="excerpt", max_bytes=self.max_result_bytes)

    def _git_root(self, record: dict[str, Any]) -> Path:
        path = self._resolve_prepared_file(record)
        for candidate in (path.parent, *path.parents):
            if (candidate / ".git").exists():
                return candidate
        raise ToolError("no frozen git worktree is available for this file")

    def _allowed_git_commits(self, file_id: str) -> set[str]:
        allowed: set[str] = set()
        runtime_path = Path(self.run_dir) / "worker-runtime.json"
        try:
            runtime = json.loads(runtime_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            runtime = {}
        if isinstance(runtime, dict):
            for item in runtime.get("workers") or []:
                head = item.get("source_head") if isinstance(item, dict) else None
                if isinstance(head, str) and head.lower() in {"", "unknown"}:
                    continue
                if isinstance(head, str) and head.strip():
                    allowed.add(head.strip().lower())
        for anchor in self._anchor_doc().values():
            if not isinstance(anchor, dict) or anchor.get("file_id") != file_id:
                continue
            locator = anchor.get("locator_payload")
            commit = locator.get("commit") if isinstance(locator, dict) else None
            if isinstance(commit, str) and commit.strip():
                allowed.add(commit.strip().lower())
        return allowed

    def _get_check(self, check_id: str) -> dict[str, Any]:
        candidates: list[dict[str, Any]] = []
        checks_path = Path(self.run_dir) / "evidence" / "checks.jsonl"
        try:
            for line in checks_path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                item = json.loads(line)
                if isinstance(item, dict):
                    candidates.append(item)
        except (OSError, json.JSONDecodeError):
            pass
        for item in self._summary().get("checks") or []:
            if isinstance(item, dict):
                candidates.append(item)
        for item in reversed(candidates):
            if item.get("check_id") != check_id:
                continue
            payload = {
                "run_id": self.run_id,
                "check_id": check_id,
                "claim_id": item.get("claim_id"),
                "layer": item.get("layer"),
                "rule_version": item.get("rule_version"),
                "inputs_hash": item.get("inputs_hash"),
                "status": item.get("status"),
                "expected": item.get("expected"),
                "actual": item.get("actual"),
                "reason": item.get("reason"),
                "refs": item.get("refs") or item.get("evidence_refs") or [],
            }
            return _bounded(payload, text_key="actual", max_bytes=self.max_result_bytes)
        raise ToolInputError(f"unknown check_id: {check_id}")


def _bounded_int(payload: dict[str, Any], key: str, low: int, high: int) -> int | None:
    value = payload.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ToolInputError(f"{key} must be an integer")
    if value < low or value > high:
        raise ToolInputError(f"{key} is out of the allowed range")
    return value


def _docx_range(path: Path, locator: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    from ..evidence.docx import _parse_blocks
    from ..evidence.ingest import _document_bytes

    blocks = _parse_blocks(_document_bytes(path))
    section = locator.get("section")
    table_id = locator.get("table_id")
    row = _bounded_int(locator, "row", 0, 10_000)
    block_index = _bounded_int(locator, "block_index", 0, 100_000)
    selected: list[str] = []
    selected_blocks: list[int] = []
    for index, block in enumerate(blocks):
        if block["kind"] == "paragraph":
            if table_id is not None or row is not None:
                continue
            if block_index is not None and index != block_index:
                continue
            if section is not None:
                if not isinstance(section, str) or len(section) > 200:
                    raise ToolInputError("section must be a bounded string")
                if section.lower() not in block["text"].lower():
                    continue
            selected_blocks.append(index)
            selected.append(block["text"])
        else:
            if block_index is not None and index != block_index:
                continue
            if table_id is not None and block["table_id"] != table_id:
                continue
            if section is not None:
                continue
            if row is not None:
                if row >= len(block["rows"]):
                    raise ToolError("docx table row is out of range")
                selected_blocks.append(index)
                selected.append("|".join(block["rows"][row]))
            else:
                selected_blocks.append(index)
                for table_row in block["rows"]:
                    selected.append(f"{block['table_id']}|" + "|".join(table_row))
    if not selected:
        return None, {}
    return "\n".join(selected), {
        "block_start": selected_blocks[0],
        "block_end": selected_blocks[-1],
        "block_count": len(selected_blocks),
    }


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
    except ValueError:
        return False
    return True


def execute_tool_calls(calls: list[dict[str, Any]], *, prior: list[dict[str, Any]],
                       provider: str, scope: EvidenceToolScope) -> list[dict[str, Any]]:
    """Execute one round of tool calls and append protocol-correct replies.

    OpenAI: the assistant tool_calls turn is already in ``prior``; append one
    ``role=tool`` message per call. Anthropic: append one user turn carrying
    ``tool_result`` blocks. Any unauthorized call raises ``ToolError`` — the
    role fails closed rather than letting the model probe its way around the
    allow-list.

    RC13: a model may legally batch many calls in one assistant turn (e.g. one
    anchor lookup per claim). Volume alone never aborts the role: calls beyond
    the role's total budget get an explicit error result and the model must
    answer with what it has. The TOTAL executed calls stay bounded by
    ``MAX_TRACKED_CALLS``; authorization failures still fail closed.
    """
    if not isinstance(calls, list) or not calls:
        raise ToolError("tool call list must be non-empty")
    results: list[tuple[str, dict[str, Any]]] = []
    for call in calls:
        if not isinstance(call, dict):
            raise ToolError("each tool call must be an object")
        call_id = call.get("id")
        if not isinstance(call_id, str) or not call_id:
            raise ToolError("tool call id is missing")
        if scope.calls >= MAX_TRACKED_CALLS:
            results.append((call_id, {
                "error": "tool-call limit reached for this role; answer with the evidence already returned",
                "executed": False,
            }))
            continue
        try:
            payload = scope.call(call.get("name"), call.get("arguments"))
        except ToolInputError as exc:
            # Invalid arguments are a model mistake, not a scope violation:
            # return the bounded error and let the model correct itself.
            payload = {"error": str(exc), "executed": False}
        results.append((call_id, payload))
    messages = list(prior)
    if provider == "anthropic-compatible":
        messages.append({
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": call_id,
                    "content": json.dumps(payload, ensure_ascii=False, sort_keys=True),
                }
                for call_id, payload in results
            ],
        })
    else:
        for call_id, payload in results:
            messages.append({
                "role": "tool",
                "tool_call_id": call_id,
                "content": json.dumps(payload, ensure_ascii=False, sort_keys=True),
            })
    return messages
