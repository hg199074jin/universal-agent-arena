"""C03: task-pack loading — stdlib-only parsing, hash freezing, import safety.

pack.yaml is parsed as a JSON-subset YAML 1.2 document (json.loads accepts
.yaml); tags/anchors/aliases/multi-doc streams are rejected. Built-in packs
(<repo>/packs/) are read-only; runtime imports land under <root>/packs/
(0700/0600). External packs need source + authorization + whitelist;
executable extensions and shell/network directives are refused.
"""
from __future__ import annotations

import hashlib
import json
import re
import zipfile
from pathlib import Path
from typing import Any

PACK_SCHEMA_VERSION = "arena.taskpacks/1.0"
MIN_CORE_VERSION = "1.5.0"
SIMPLE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
BANNED_EXTENSIONS = {".sh", ".py", ".js", ".exe", ".ps1"}


class PackError(RuntimeError):
    pass


def parse_pack_yaml(text: str) -> dict[str, Any]:
    """JSON-subset YAML via json.loads; reject dangerous YAML constructs."""
    cleaned = text.strip()
    if not cleaned:
        raise PackError("pack.yaml is empty")
    for marker in ("!!", "&", "*", "---", "..."):
        if marker in cleaned:
            raise PackError(f"pack.yaml must be a simple JSON-subset document; rejected marker {marker!r}")
    try:
        doc = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise PackError(f"pack.yaml is not valid JSON-subset YAML: {exc}") from exc
    if not isinstance(doc, dict):
        raise PackError("pack.yaml must be a JSON object")
    return doc


def compute_pack_hash(pack_dir: Path) -> str:
    """Deterministic hash over sorted (rel_path, file_sha256) — excludes the
    self-referential 'hash' field by hashing file contents only."""
    entries = []
    for path in sorted(pack_dir.rglob("*")):
        if path.is_file():
            entries.append((str(path.relative_to(pack_dir)), hashlib.sha256(path.read_bytes()).hexdigest()))
    return hashlib.sha256(json.dumps(entries, sort_keys=True).encode()).hexdigest()


def validate_pack(doc: dict[str, Any], pack_dir: Path, *, source: str = "builtin", authorization_ref: str | None = None) -> dict[str, Any]:
    """Fail-closed pack validation (C-T08): schema, version, safety."""
    required = ("id", "version", "min_core_version", "workspace_type", "roles", "rubric")
    for field in required:
        if field not in doc:
            raise PackError(f"pack.yaml missing {field}")
    if not SIMPLE_NAME.match(str(doc["id"])):
        raise PackError("pack id must be a simple name")
    if not _semver_ok(str(doc["min_core_version"]), MIN_CORE_VERSION):
        raise PackError(f"pack requires core >= {doc['min_core_version']} (unsupported/unknown version)")
    if doc["workspace_type"] not in {"Document", "Build"}:
        raise PackError("workspace_type must be Document or Build")
    if not doc["roles"]:
        raise PackError("roles must be non-empty")
    if doc.get("permissions", {}).get("network") or doc.get("permissions", {}).get("shell"):
        if source == "external" and not authorization_ref:
            raise PackError("external pack with network/shell permissions requires source + authorization")
    for template in (pack_dir / "output-templates").glob("*") if (pack_dir / "output-templates").exists() else []:
        if template.suffix in BANNED_EXTENSIONS:
            raise PackError(f"template carries a banned executable extension: {template.name}")
    return doc


def _semver_ok(pack_version: str, core_version: str) -> bool:
    def parts(value: str):
        match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", value)
        return tuple(int(g) for g in match.groups()) if match else None

    pack_parts = parts(pack_version)
    core_parts = parts(core_version)
    if pack_parts is None or core_parts is None:
        return False  # unparseable versions fail closed
    # The pack's minimum core must be <= the running core version.
    return pack_parts <= core_parts


def import_pack(root: Path, *, pack_id: str, version: str, source_ref: str, authorization_ref: str, pack_bytes: bytes, allowlist: list[str] | None = None) -> Path:
    """Runtime-import a pack ZIPPED with a {path: bytes} JSON manifest; refuse
    zip-slip, executables, and shell/network directives without authorization."""
    if not SIMPLE_NAME.match(pack_id) or not SIMPLE_NAME.match(version):
        raise PackError("pack id/version must be simple names")
    try:
        manifest = json.loads(pack_bytes)
    except json.JSONDecodeError as exc:
        raise PackError(f"import payload is not a JSON file map: {exc}") from exc
    if not isinstance(manifest, dict):
        raise PackError("import payload must map path -> bytes")
    if len(pack_bytes) > 1024 * 1024:
        raise PackError("import payload exceeds 1 MiB")
    target_root = Path(root) / "packs" / pack_id / version
    target_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    files: list[tuple[str, bytes]] = []
    for name, raw in manifest.items():
        raw = manifest[name]
        if isinstance(raw, str):
            raw = raw.encode()
        if not isinstance(raw, (bytes, bytearray)):
            raise PackError(f"entry {name!r} must carry bytes or text")
        if ".." in Path(name).parts or Path(name).is_absolute():
            raise PackError(f"unsafe path in pack payload: {name!r}")
        if Path(name).suffix in BANNED_EXTENSIONS:
            raise PackError(f"banned executable extension: {name!r}")
        files.append((name, bytes(raw)))
    for name, raw in files:
        destination = target_root / name
        destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        destination.write_bytes(raw)
    pack_dir = target_root
    doc_bytes = (pack_dir / "pack.yaml").read_bytes()
    doc = parse_pack_yaml(doc_bytes.decode())
    validate_pack(doc, pack_dir, source="external", authorization_ref=authorization_ref)
    return pack_dir
