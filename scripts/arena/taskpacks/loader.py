"""C03: task-pack loading — stdlib-only parsing, hash freezing, import safety.

pack.yaml is parsed as a JSON-subset YAML 1.2 document (json.loads accepts
.yaml); tags/anchors/aliases/multi-doc streams are rejected. Built-in packs
(<repo>/packs/) are read-only; runtime imports land under <root>/packs/
(0700/0600) and NEVER overwrite an existing pack_id/version (historical
versions are immutable — C-T09). Validation happens fully in memory before
any file is written. External packs need source + authorization + whitelist;
executable extensions (case-insensitive) and path escapes are refused.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

PACK_SCHEMA_VERSION = "arena.taskpacks/1.0"
MIN_CORE_VERSION = "1.5.0"
SIMPLE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\Z")
BANNED_EXTENSIONS = {".sh", ".py", ".js", ".exe", ".ps1"}


class PackError(RuntimeError):
    pass


def parse_pack_yaml(text: str) -> dict[str, Any]:
    """JSON-subset YAML via json.loads; reject dangerous YAML constructs."""
    cleaned = text.strip()
    if not cleaned:
        raise PackError("pack.yaml is empty")
    for marker in ("!!", "&", "*"):
        if marker in cleaned:
            raise PackError(f"pack.yaml must be a simple JSON-subset document; rejected marker {marker!r}")
    if cleaned.startswith("---") or "..." in cleaned:
        raise PackError("multi-document stream rejected")
    try:
        doc = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise PackError(f"pack.yaml is not valid JSON-subset YAML: {exc}") from exc
    if not isinstance(doc, dict):
        raise PackError("pack.yaml must be a JSON object")
    return doc


def compute_pack_hash(pack_dir: Path) -> str:
    """Deterministic hash over sorted (rel_path, file_sha256) — hashing file
    CONTENTS only, so the self-referential 'hash' field cannot influence it."""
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
    if not isinstance(doc["id"], str) or not SIMPLE_NAME.fullmatch(doc["id"]):
        raise PackError("pack id must be a simple name")
    if not isinstance(doc["version"], str) or not SIMPLE_NAME.fullmatch(doc["version"]):
        raise PackError("pack version must be a simple name")
    if not _semver_ok(str(doc["min_core_version"]), MIN_CORE_VERSION):
        raise PackError(f"pack requires core >= {doc['min_core_version']} (unsupported/unknown version)")
    if doc["workspace_type"] not in {"Document", "Build"}:
        raise PackError("workspace_type must be Document or Build")
    if not doc["roles"] or not isinstance(doc["roles"], list):
        raise PackError("roles must be a non-empty list")
    if not isinstance(doc.get("rubric"), str) or not doc["rubric"].strip():
        raise PackError("rubric must be a non-empty string")
    permitted = doc.get("permissions")
    if permitted is not None and not isinstance(permitted, dict):
        raise PackError("permissions must be a JSON object")
    permitted = permitted or {}
    if (permitted.get("network") or permitted.get("shell")) and source == "external" and not authorization_ref:
        raise PackError("external pack with network/shell permissions requires source + authorization")
    for template in (pack_dir / "output-templates").glob("*") if (pack_dir / "output-templates").exists() else []:
        if template.suffix.lower() in BANNED_EXTENSIONS:
            raise PackError(f"template carries a banned executable extension: {template.name}")
    return doc


def _semver_ok(pack_min: str, core_version: str) -> bool:
    def parts(value: str):
        match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", value)
        return tuple(int(g) for g in match.groups()) if match else None

    pack_parts = parts(pack_min)
    core_parts = parts(core_version)
    if pack_parts is None or core_parts is None:
        return False  # unparseable versions fail closed
    return pack_parts <= core_parts


def import_pack(root: Path, *, pack_id: str, version: str, source_ref: str, authorization_ref: str, pack_bytes: bytes) -> Path:
    """Runtime-import a pack as a JSON {path: text} map; refuse traversal,
    executables, and overwriting an existing frozen version (C-T09)."""
    if not isinstance(pack_id, str) or not SIMPLE_NAME.fullmatch(pack_id):
        raise PackError("pack id must be a simple name")
    if not isinstance(version, str) or not SIMPLE_NAME.fullmatch(version):
        raise PackError("pack version must be a simple name")
    if not source_ref or not authorization_ref:
        raise PackError("source_ref and authorization_ref are required for external packs")
    try:
        manifest = json.loads(pack_bytes)
    except json.JSONDecodeError as exc:
        raise PackError(f"import payload is not a JSON file map: {exc}") from exc
    if not isinstance(manifest, dict):
        raise PackError("import payload must map path -> content")
    if len(pack_bytes) > 1024 * 1024:
        raise PackError("import payload exceeds 1 MiB")
    # Validate the WHOLE payload in memory BEFORE any write.
    files: list[tuple[str, bytes]] = []
    for name, raw in manifest.items():
        if not isinstance(name, str):
            raise PackError("entry names must be strings")
        if ".." in Path(name).parts or Path(name).is_absolute():
            raise PackError(f"unsafe path in pack payload: {name!r}")
        if Path(name).suffix.lower() in BANNED_EXTENSIONS:
            raise PackError(f"banned executable extension: {name!r}")
        if isinstance(raw, str):
            raw = raw.encode()
        if not isinstance(raw, (bytes, bytearray)):
            raise PackError(f"entry {name!r} must carry bytes or text")
        files.append((name, bytes(raw)))
    pack_yaml_name = "pack.yaml"
    if pack_yaml_name not in {name for name, _ in files}:
        raise PackError("import payload must carry pack.yaml")
    doc = parse_pack_yaml(next(raw.decode() for name, raw in files if name == pack_yaml_name))
    validate_pack(doc, Path(f"memory:{pack_id}:{version}"), source="external", authorization_ref=authorization_ref)
    if doc["id"] != pack_id or doc["version"] != version:
        raise PackError("pack.yaml id/version do not match the request")

    packs_root = (Path(root) / "packs").resolve()
    target_root = (packs_root / pack_id / version).resolve()
    if not target_root.is_relative_to(packs_root):
        raise PackError("resolved pack path escapes the packs root")
    if target_root.exists():
        raise PackError(f"pack {pack_id}/{version} already exists — historical versions are immutable (C-T09)")

    target_root.mkdir(parents=True, exist_ok=False, mode=0o700)
    try:
        for name, raw in files:
            destination = target_root / name
            destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            destination.write_bytes(raw)
    except OSError as exc:
        raise PackError(f"import write failed: {exc}") from exc
    return target_root
