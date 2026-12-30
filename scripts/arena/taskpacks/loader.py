"""C03 / S20-S21: task-pack loading — stdlib-only parsing, two-phase import,
hash-freezing and atomic publication.

The import protocol is deliberately two-step, and the Web API refuses anything
else:

1. ``preview_pack`` validates the WHOLE payload in memory (size/file/limit,
   path and extension allowlists, duplicate keys, case-fold collisions,
   Windows device names, strict schema, version/rubric/permissions) and returns
   a normalized manifest, ``pack_hash``, requested permissions, warnings and a
   ONE-TIME confirm token bound to (instance, session, exact payload hash,
   permissions, TTL).
2. ``confirm_pack`` re-verifies that token (tamper, expiry, replay, different
   session/instance) and only then publishes the pack atomically: a staging
   directory on the same filesystem, per-file fsync, hash re-verification,
   ``os.replace`` under a companion lock, then event registration. A failure
   leaves no usable half-pack; an existing pack_id/version is never overwritten.

``pack.yaml`` is a JSON-subset YAML 1.2 document (``json.loads`` accepts .yaml);
tags/anchors/aliases/multi-doc streams cannot be expressed and are rejected.
Built-in packs (<repo>/packs/) are read-only. Runtime packs live under
``<root>/packs/`` (0700/0600) and are hash-verified against their registration
event when read back.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import time
import unicodedata
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from ..version import __version__

PACK_SCHEMA_VERSION = "arena.taskpacks/1.0"
# CR-023: the minimum core version a pack may require is the CURRENT core
# version — a pack that demands a newer core than this build must fail closed
# here, not against a stale hardcoded floor.
MIN_CORE_VERSION = __version__
SIMPLE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\Z")

# Hard caps. The Web body cap is 1 MiB (base64 inflates by ~4/3), so the pack
# payload itself is capped well below that.
MAX_FILES = 64
MAX_FILE_BYTES = 256 * 1024
MAX_TOTAL_BYTES = 512 * 1024
MAX_PATH_LENGTH = 200
MAX_PATH_DEPTH = 6
MAX_ROLES = 16
MAX_RUBRIC_CHARS = 20_000
MAX_TEXT_FIELD_CHARS = 500
CONFIRM_TTL_SECONDS = 300

# External packs may carry text/data templates only: no executables, no
# binaries (Office/PDF templates would reintroduce formula/macro surface).
ALLOWED_EXTENSIONS = {".md", ".txt", ".json", ".yaml", ".yml", ".csv", ".tsv"}
BANNED_EXTENSIONS = {".sh", ".py", ".js", ".exe", ".ps1"}  # kept for messages
SEALED_DIRS = {"oracle", "golden-cases"}
RESERVED_NAMES = {
    "con", "prn", "aux", "nul", "conin$", "conout$",
    *{f"com{i}" for i in range(1, 10)},
    *{f"lpt{i}" for i in range(1, 10)},
}
PACK_DOC_KEYS = {
    "id", "version", "min_core_version", "workspace_type", "roles", "rubric",
    "evidence_rules", "assertions", "permissions", "acceptance_refs", "license",
    "title", "description", "tags", "limits",
    "delivery_strategy",
}
PERMISSION_KEYS = {"network", "shell"}
LIMIT_KEYS = {"max_files", "max_file_bytes", "max_total_bytes", "timeout_seconds"}


class PackError(RuntimeError):
    pass


# --------------------------------------------------------------------------- #
# Parsing, hashing, schema
# --------------------------------------------------------------------------- #
def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    doc: dict[str, Any] = {}
    for key, value in pairs:
        if key in doc:
            raise PackError(f"duplicate key rejected: {key!r}")
        doc[key] = value
    return doc


def parse_pack_yaml(text: str) -> dict[str, Any]:
    """JSON-subset YAML via json.loads; duplicate keys and multi-doc rejected."""
    cleaned = text.strip()
    if not cleaned:
        raise PackError("pack.yaml is empty")
    if cleaned.startswith("---"):
        raise PackError("multi-document stream rejected")
    try:
        doc = json.loads(cleaned, object_pairs_hook=_no_duplicate_keys)
    except json.JSONDecodeError as exc:
        raise PackError(f"pack.yaml is not valid JSON-subset YAML: {exc}") from exc
    if not isinstance(doc, dict):
        raise PackError("pack.yaml must be a JSON object")
    return doc


def _path_parts(rel: str) -> tuple[str, ...]:
    return tuple(rel.split("/"))


def _manifest_digest(rows: list[tuple[str, str]]) -> str:
    """sha256 over (rel_path, file_sha256) pairs sorted by path parts.

    Sorting by parts (not by the plain string) matches ``Path`` ordering, so a
    digest computed from an in-memory manifest equals one computed from the
    published directory — the preview hash is the published hash.
    """
    ordered = sorted(((_path_parts(rel), rel, digest) for rel, digest in rows),
                     key=lambda item: item[0])
    payload = json.dumps([[rel, digest] for _, rel, digest in ordered], sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()


def compute_pack_hash(pack_dir: Path) -> str:
    """Deterministic hash over sorted (rel_path, file_sha256) — hashing file
    CONTENTS only, so the self-referential 'hash' field cannot influence it.

    Paths go in as POSIX (``as_posix``): the in-memory manifest is built from
    payload names that always use ``/``, so a directory walk on Windows must
    normalize its ``\\`` separators or the published hash can never match the
    preview hash.

    CR-008: symlinks are refused and every walked path is containment-checked,
    so a link planted inside a published pack can neither redirect the hash
    input nor smuggle out-of-pack content into it.
    """
    pack_dir = Path(pack_dir)
    resolved_root = pack_dir.resolve()
    rows: list[tuple[str, str]] = []
    for path in sorted(pack_dir.rglob("*")):
        if path.is_symlink():
            raise PackError(f"symlink inside pack is not allowed: {path}")
        if path.is_file():
            if not path.resolve().is_relative_to(resolved_root):
                raise PackError(f"pack path escapes the pack directory: {path}")
            rows.append((path.relative_to(pack_dir).as_posix(),
                         hashlib.sha256(path.read_bytes()).hexdigest()))
    return _manifest_digest(rows)


def _semver_ok(pack_min: str, core_version: str) -> bool:
    def parts(value: str):
        match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", value)
        return tuple(int(g) for g in match.groups()) if match else None

    pack_parts = parts(pack_min)
    core_parts = parts(core_version)
    if pack_parts is None or core_parts is None:
        return False  # unparseable versions fail closed
    return pack_parts <= core_parts


def _check_text_field(value: Any, name: str, *, required: bool = False) -> str:
    if value is None:
        if required:
            raise PackError(f"{name} is required")
        return ""
    if not isinstance(value, str):
        raise PackError(f"{name} must be a string")
    if len(value) > MAX_TEXT_FIELD_CHARS:
        raise PackError(f"{name} exceeds {MAX_TEXT_FIELD_CHARS} characters")
    return value


def _check_permissions(permitted: Any, *, source: str) -> dict[str, bool]:
    if permitted is None:
        return {}
    if not isinstance(permitted, dict):
        raise PackError("permissions must be a JSON object")
    unknown = set(permitted) - PERMISSION_KEYS
    if unknown:
        raise PackError(f"unknown permission keys rejected: {sorted(unknown)}")
    clean: dict[str, bool] = {}
    for key, value in permitted.items():
        if not isinstance(value, bool):
            raise PackError(f"permission {key!r} must be boolean")
        clean[key] = value
    if source in {"external", "runtime"}:
        # CR-008: the ban covers BOTH sources. Runtime packs are imported via
        # the external path, but a hand-copied pack.yaml with network/shell
        # granted would otherwise slip past the import gate at read time
        # (validate_pack is called with source="runtime" by resolve_pack).
        granted = [key for key, value in clean.items() if value]
        if granted:
            # An authorization_ref is an audit reference, never a grant.
            raise PackError(
                "external packs may not request " + "/".join(sorted(granted))
                + " permissions; authorization_ref is not an authorization"
            )
    return clean


def _check_limits(limits: Any) -> dict[str, int]:
    if limits is None:
        return {}
    if not isinstance(limits, dict):
        raise PackError("limits must be a JSON object")
    unknown = set(limits) - LIMIT_KEYS
    if unknown:
        raise PackError(f"unknown limit keys rejected: {sorted(unknown)}")
    caps = {
        "max_files": MAX_FILES,
        "max_file_bytes": MAX_FILE_BYTES,
        "max_total_bytes": MAX_TOTAL_BYTES,
        "timeout_seconds": 3600,
    }
    clean: dict[str, int] = {}
    for key, value in limits.items():
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise PackError(f"limit {key!r} must be a non-negative integer")
        if value > caps[key]:
            raise PackError(f"limit {key!r} exceeds the hard cap {caps[key]}")
        clean[key] = value
    return clean


def validate_pack(
    doc: dict[str, Any],
    pack_dir: Path,
    *,
    source: str = "builtin",
    authorization_ref: str | None = None,
) -> dict[str, Any]:
    """Fail-closed pack validation (C-T08): schema, version, safety."""
    if not isinstance(doc, dict):
        raise PackError("pack.yaml must be a JSON object")
    unknown = set(doc) - PACK_DOC_KEYS
    if unknown:
        raise PackError(f"unknown pack.yaml fields rejected: {sorted(unknown)}")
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
    if doc.get("delivery_strategy") not in {None, "winner", "fusion"}:
        raise PackError("delivery_strategy must be winner or fusion")
    roles = doc["roles"]
    if not roles or not isinstance(roles, list):
        raise PackError("roles must be a non-empty list")
    if len(roles) > MAX_ROLES:
        raise PackError(f"roles exceed {MAX_ROLES} entries")
    for role in roles:
        if not isinstance(role, str) or not SIMPLE_NAME.fullmatch(role):
            raise PackError("each role must be a simple name")
    if not isinstance(doc.get("rubric"), str) or not doc["rubric"].strip():
        raise PackError("rubric must be a non-empty string")
    if len(doc["rubric"]) > MAX_RUBRIC_CHARS:
        raise PackError(f"rubric exceeds {MAX_RUBRIC_CHARS} characters")
    for key in ("evidence_rules", "license", "title", "description"):
        _check_text_field(doc.get(key), key)
    assertions = doc.get("assertions")
    if assertions is not None:
        if not isinstance(assertions, list) or not all(isinstance(item, str) for item in assertions):
            raise PackError("assertions must be a list of strings")
        if len(assertions) > MAX_FILES:
            raise PackError("assertions list is too long")
    refs = doc.get("acceptance_refs")
    if refs is not None and (not isinstance(refs, list) or not all(isinstance(item, str) for item in refs)):
        raise PackError("acceptance_refs must be a list of strings")
    tags = doc.get("tags")
    if tags is not None and (not isinstance(tags, list) or not all(isinstance(item, str) for item in tags)):
        raise PackError("tags must be a list of strings")
    _check_limits(doc.get("limits"))
    _check_permissions(doc.get("permissions"), source=source)
    if source == "external" and not authorization_ref:
        raise PackError("external pack requires an authorization_ref audit reference")
    for template in (pack_dir / "output-templates").glob("*") if (pack_dir / "output-templates").exists() else []:
        if template.suffix.lower() in BANNED_EXTENSIONS:
            raise PackError(f"template carries a banned executable extension: {template.name}")
    return doc


def load_acceptance_refs(pack_dir: Path, refs: Any) -> dict[str, Any]:
    """Read host-only acceptance criteria and freeze their content hashes.

    Acceptance files are never part of ``pack_worker_files``. Paths use the
    same fail-closed rules as imported pack entries, and sealed oracle /
    golden-case directories are rejected explicitly.
    """
    if refs is None:
        return {"hash": None, "files": []}
    if not isinstance(refs, list) or not all(isinstance(item, str) for item in refs):
        raise PackError("acceptance_refs must be a list of strings")
    pack_dir = Path(pack_dir)
    rows: list[dict[str, Any]] = []
    for ref in refs:
        name = _check_entry_name(ref)
        if any(part.casefold() in SEALED_DIRS for part in _path_parts(name)):
            raise PackError(f"acceptance_refs may not expose sealed content: {name!r}")
        path = pack_dir.joinpath(*_path_parts(name))
        if not path.resolve().is_relative_to(pack_dir.resolve()):
            raise PackError(f"acceptance_ref escapes the pack: {name!r}")
        if not path.is_file():
            raise PackError(f"acceptance_ref is missing: {name!r}")
        raw = path.read_bytes()
        if len(raw) > MAX_FILE_BYTES:
            raise PackError(f"acceptance_ref is too large: {name!r}")
        try:
            content = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise PackError(f"acceptance_ref is not UTF-8: {name!r}") from exc
        rows.append({
            "path": name,
            "content": content,
            "bytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
        })
    rows.sort(key=lambda row: _path_parts(row["path"]))
    digest = hashlib.sha256(json.dumps(
        [[row["path"], row["sha256"]] for row in rows], sort_keys=True
    ).encode("utf-8")).hexdigest()
    return {"hash": digest, "files": rows}


def _validate_acceptance_files(files: list[tuple[str, bytes]], refs: Any) -> None:
    if refs is None:
        return
    if not isinstance(refs, list) or not all(isinstance(item, str) for item in refs):
        raise PackError("acceptance_refs must be a list of strings")
    by_name = {name: raw for name, raw in files}
    for ref in refs:
        name = _check_entry_name(ref)
        if any(part.casefold() in SEALED_DIRS for part in _path_parts(name)):
            raise PackError(f"acceptance_refs may not expose sealed content: {name!r}")
        if name not in by_name:
            raise PackError(f"acceptance_ref is missing: {name!r}")
        raw = by_name[name]
        if len(raw) > MAX_FILE_BYTES:
            raise PackError(f"acceptance_ref is too large: {name!r}")
        try:
            raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise PackError(f"acceptance_ref is not UTF-8: {name!r}") from exc


# --------------------------------------------------------------------------- #
# Payload normalization (the preview contract)
# --------------------------------------------------------------------------- #
def _check_entry_name(name: Any) -> str:
    if not isinstance(name, str):
        raise PackError("entry names must be strings")
    if not name:
        raise PackError("entry names must not be empty")
    if len(name) > MAX_PATH_LENGTH:
        raise PackError(f"entry path exceeds {MAX_PATH_LENGTH} characters: {name[:40]!r}...")
    if unicodedata.normalize("NFC", name) != name:
        raise PackError(f"entry path must be NFC-normalized: {name!r}")
    if any(ord(char) < 32 or ord(char) == 127 for char in name):
        raise PackError(f"entry path carries control characters: {name!r}")
    if "\\" in name:
        raise PackError(f"entry path must use '/' separators: {name!r}")
    if name.startswith("/"):
        raise PackError(f"absolute path rejected: {name!r}")
    if ":" in name:
        raise PackError(f"drive or alternate-stream path rejected: {name!r}")
    parts = name.split("/")
    if len(parts) > MAX_PATH_DEPTH:
        raise PackError(f"entry path exceeds {MAX_PATH_DEPTH} levels: {name!r}")
    for part in parts:
        if part in {"", ".", ".."}:
            raise PackError(f"entry path has an empty/dot segment: {name!r}")
        if part.endswith((" ", ".")):
            raise PackError(f"entry path segment ends with space/dot: {name!r}")
        base = part.split(".")[0].rstrip(" .").casefold()
        if base in RESERVED_NAMES or part.casefold() in RESERVED_NAMES:
            raise PackError(f"reserved device name rejected: {name!r}")
        if part.casefold() in SEALED_DIRS:
            raise PackError(f"sealed directory rejected in an external pack: {name!r}")
    suffix = Path(name).suffix.lower()
    if suffix not in ALLOWED_EXTENSIONS:
        raise PackError(f"extension not allowed: {suffix or '(none)'} in {name!r}")
    return name


def _decode_payload(pack_bytes: bytes) -> list[tuple[str, bytes]]:
    """Decode a JSON {path: text} map and validate every entry in memory."""
    if not isinstance(pack_bytes, (bytes, bytearray)):
        raise PackError("pack payload must be bytes")
    if len(pack_bytes) > MAX_TOTAL_BYTES:
        raise PackError(f"import payload exceeds {MAX_TOTAL_BYTES} bytes")
    if not pack_bytes:
        raise PackError("import payload is empty")
    try:
        text = bytes(pack_bytes).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise PackError(f"import payload is not UTF-8: {exc}") from exc
    try:
        manifest = json.loads(text, object_pairs_hook=_no_duplicate_keys)
    except json.JSONDecodeError as exc:
        raise PackError(f"import payload is not a JSON file map: {exc}") from exc
    if not isinstance(manifest, dict):
        raise PackError("import payload must map path -> content")
    files: list[tuple[str, bytes]] = []
    for name, raw in manifest.items():
        checked = _check_entry_name(name)
        if not isinstance(raw, str):
            raise PackError(f"entry {name!r} must be text (binary payloads are not accepted)")
        files.append((checked, raw.encode("utf-8")))
    return files


def _normalized_manifest(files: list[tuple[str, bytes]]) -> list[dict[str, Any]]:
    if len(files) > MAX_FILES:
        raise PackError(f"pack carries more than {MAX_FILES} files")
    seen: set[str] = set()
    folded: dict[str, str] = {}
    rows: list[dict[str, Any]] = []
    total = 0
    for name, raw in files:
        if len(raw) > MAX_FILE_BYTES:
            raise PackError(f"entry {name!r} exceeds {MAX_FILE_BYTES} bytes")
        total += len(raw)
        if total > MAX_TOTAL_BYTES:
            raise PackError("uncompressed pack payload exceeds the total size cap")
        if name in seen:
            raise PackError(f"duplicate entry rejected: {name!r}")
        key = name.casefold()
        if key in folded:
            raise PackError(
                f"case-insensitive path collision: {folded[key]!r} vs {name!r}"
            )
        seen.add(name)
        folded[key] = name
        rows.append({"path": name, "bytes": len(raw),
                     "sha256": hashlib.sha256(raw).hexdigest()})
    rows.sort(key=lambda row: _path_parts(row["path"]))
    return rows


def _pack_doc(files: list[tuple[str, bytes]], *, authorization_ref: str) -> dict[str, Any]:
    names = {name for name, _ in files}
    if "pack.yaml" not in names:
        raise PackError("import payload must carry pack.yaml")
    doc = parse_pack_yaml(next(raw.decode("utf-8") for name, raw in files if name == "pack.yaml"))
    return validate_pack(doc, Path("memory:pack"), source="external",
                         authorization_ref=authorization_ref)


def _preview_warnings(doc: dict[str, Any], files: list[tuple[str, bytes]]) -> list[str]:
    warnings: list[str] = []
    names = {name for name, _ in files}
    if "task-template.md" not in names:
        warnings.append("no task-template.md: workers receive instructions from the run task only")
    if "worker-instructions.md" not in names:
        warnings.append("no worker-instructions.md: the pack ships no worker guidance")
    if any(name.startswith("fixtures/") for name in names):
        warnings.append("fixtures/ is copied into worker workspaces; keep oracle material out")
    if not (doc.get("permissions") or {}):
        warnings.append("pack requests no permissions (network/shell remain disabled)")
    return warnings


# --------------------------------------------------------------------------- #
# Confirm-token store (bound to instance, session, payload, permissions, TTL)
# --------------------------------------------------------------------------- #
def _tokens_dir(root: Path) -> Path:
    return Path(root) / "packs" / ".import-tokens"


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _write_private_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temp = path.with_name(path.name + f".tmp-{uuid.uuid4().hex[:8]}")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        handle = os.fdopen(fd, "w", encoding="utf-8")
    except Exception:
        os.close(fd)
        raise
    with handle:
        handle.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _sweep_expired_tokens(root: Path, now: float) -> None:
    base = _tokens_dir(root)
    if not base.is_dir():
        return
    for entry in list(base.glob("*.json")) + list(base.glob("*.json.used")):
        try:
            record = json.loads(entry.read_text(encoding="utf-8"))
            expires = float(record.get("expires_at_epoch", 0))
        except (OSError, ValueError, json.JSONDecodeError):
            entry.unlink(missing_ok=True)
            continue
        if expires <= now:
            entry.unlink(missing_ok=True)


def preview_pack(
    root: Path,
    *,
    pack_bytes: bytes,
    source_ref: str,
    authorization_ref: str,
    session_token: str,
    instance_id: str,
    pack_id: str | None = None,
    version: str | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Read-only validation + one-time confirm token. No pack is written."""
    source_ref = _check_text_field(source_ref, "source_ref", required=True)
    authorization_ref = _check_text_field(authorization_ref, "authorization_ref", required=True)
    if not isinstance(session_token, str) or not session_token:
        raise PackError("a session is required to preview a pack")
    now = time.time() if now is None else float(now)

    files = _decode_payload(pack_bytes)
    manifest = _normalized_manifest(files)
    doc = _pack_doc(files, authorization_ref=authorization_ref)
    _validate_acceptance_files(files, doc.get("acceptance_refs"))
    if pack_id is not None and doc["id"] != pack_id:
        raise PackError("pack.yaml id does not match the requested pack_id")
    if version is not None and doc["version"] != version:
        raise PackError("pack.yaml version does not match the requested version")

    pack_hash = _manifest_digest([(row["path"], row["sha256"]) for row in manifest])
    token = secrets.token_urlsafe(32)
    record = {
        "schema": "arena.pack-confirm/1.0",
        "token_sha256": _sha256_text(token),
        "instance_id": str(instance_id),
        "session_sha256": _sha256_text(session_token),
        "scope": "instance-write",
        "payload_sha256": hashlib.sha256(bytes(pack_bytes)).hexdigest(),
        "pack_hash": pack_hash,
        "pack_id": doc["id"],
        "version": doc["version"],
        "workspace_type": doc["workspace_type"],
        "permissions": doc.get("permissions") or {},
        "source_ref": source_ref,
        "authorization_ref": authorization_ref,
        "manifest": manifest,
        "created_at_epoch": now,
        "expires_at_epoch": now + CONFIRM_TTL_SECONDS,
    }
    _sweep_expired_tokens(root, now)
    _write_private_json(_tokens_dir(root) / f"{record['token_sha256']}.json", record)

    return {
        "mode": "preview",
        "pack_id": doc["id"],
        "version": doc["version"],
        "workspace_type": doc["workspace_type"],
        "source": "external",
        "source_ref": source_ref,
        "pack_hash": pack_hash,
        "payload_sha256": record["payload_sha256"],
        "manifest": manifest,
        "files": len(manifest),
        "bytes": sum(row["bytes"] for row in manifest),
        "permissions": record["permissions"],
        "warnings": _preview_warnings(doc, files),
        "confirm_token": token,
        "expires_at_epoch": record["expires_at_epoch"],
        "ttl_seconds": CONFIRM_TTL_SECONDS,
    }


# --------------------------------------------------------------------------- #
# Atomic publication
# --------------------------------------------------------------------------- #
@contextmanager
def _exclusive_lock(path: Path, *, timeout: float = 10.0) -> Iterator[None]:
    """Companion lock so two imports cannot race the same pack_id/version.

    Uses POSIX flock where available and msvcrt.locking on Windows (the same
    two-platform scheme as arena.runtime.locks), so pack import works on both.
    """
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)

    def _try_lock() -> bool:
        if os.name == "nt":
            import msvcrt

            try:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                return True
            except OSError:
                return False
        import fcntl

        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            return False

    def _unlock() -> None:
        if os.name == "nt":
            import msvcrt

            try:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
            return
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_UN)

    try:
        deadline = time.monotonic() + timeout
        while not _try_lock():
            if time.monotonic() >= deadline:
                raise PackError("pack import lock timeout")
            time.sleep(0.05)
        yield
    finally:
        try:
            _unlock()
        except Exception:
            pass
        os.close(fd)


def _fsync_dir(path: Path) -> None:
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _write_file_durable(path: Path, raw: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        handle = os.fdopen(fd, "wb")
    except Exception:
        os.close(fd)
        raise
    with handle:
        handle.write(raw)
        handle.flush()
        os.fsync(handle.fileno())
    _fsync_dir(path.parent)


def _casefold_child(base: Path, want: str) -> Path | None:
    if not base.is_dir():
        return None
    folded = want.casefold()
    for child in base.iterdir():
        if child.is_dir() and not child.name.startswith(".") and child.name.casefold() == folded:
            return child
    return None


def _rollback_published(target_root: Path) -> None:
    """Remove a published pack after a failed registration; leave no empty id."""
    shutil.rmtree(target_root, ignore_errors=True)
    try:
        target_root.parent.rmdir()
    except OSError:
        pass  # a sibling version still exists: the id directory is legitimate


def import_pack(
    root: Path,
    *,
    pack_id: str,
    version: str,
    source_ref: str,
    authorization_ref: str,
    pack_bytes: bytes,
    expected_hash: str | None = None,
    confirm_idempotency_key: str | None = None,
) -> Path:
    """Validate and publish a pack atomically; never overwrite an existing one.

    This is the CONFIRMED import primitive (``confirm_pack`` calls it). The Web
    API has no unconfirmed route to it.
    """
    if not isinstance(pack_id, str) or not SIMPLE_NAME.fullmatch(pack_id):
        raise PackError("pack id must be a simple name")
    if not isinstance(version, str) or not SIMPLE_NAME.fullmatch(version):
        raise PackError("pack version must be a simple name")
    source_ref = _check_text_field(source_ref, "source_ref", required=True)
    authorization_ref = _check_text_field(authorization_ref, "authorization_ref", required=True)

    files = _decode_payload(pack_bytes)
    manifest = _normalized_manifest(files)
    doc = _pack_doc(files, authorization_ref=authorization_ref)
    _validate_acceptance_files(files, doc.get("acceptance_refs"))
    if doc["id"] != pack_id or doc["version"] != version:
        raise PackError("pack.yaml id/version do not match the request")
    pack_hash = _manifest_digest([(row["path"], row["sha256"]) for row in manifest])
    if expected_hash is not None and expected_hash != pack_hash:
        raise PackError("pack hash does not match the confirmed preview (payload changed)")

    packs_root = Path(root) / "packs"
    packs_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    target_root = packs_root / pack_id / version
    staging = packs_root / f".staging-{uuid.uuid4().hex}"
    with _exclusive_lock(packs_root / ".import.lock"):
        id_path = packs_root / pack_id
        if id_path.exists() and not id_path.is_dir():
            raise PackError(f"pack id collides with a registry file: {pack_id!r}")
        existing_id = _casefold_child(packs_root, pack_id)
        if existing_id is not None and existing_id.name != pack_id:
            raise PackError(f"case-insensitive pack id collision: {existing_id.name!r}")
        if existing_id is not None:
            existing_version = _casefold_child(existing_id, version)
            if existing_version is not None:
                if existing_version.name == version:
                    raise PackError(
                        f"pack {pack_id}/{version} already exists — historical versions are immutable (C-T09)"
                    )
                raise PackError(f"case-insensitive version collision: {existing_version.name!r}")
        if target_root.exists():
            raise PackError(f"pack {pack_id}/{version} already exists — historical versions are immutable (C-T09)")

        staging.mkdir(mode=0o700)
        published = False
        try:
            for row in manifest:
                raw = next(data for name, data in files if name == row["path"])
                _write_file_durable(staging / row["path"], raw)
            _fsync_dir(staging)
            if compute_pack_hash(staging) != pack_hash:
                raise PackError("staged pack hash differs from the confirmed preview")
            target_root.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            os.replace(staging, target_root)
            published = True
            _fsync_dir(target_root.parent)
            try:
                _register_import(
                    root, pack_id=pack_id, version=version, pack_hash=pack_hash,
                    source_ref=source_ref, authorization_ref=authorization_ref,
                    permissions=doc.get("permissions") or {}, manifest=manifest,
                    confirm_idempotency_key=confirm_idempotency_key,
                )
            except Exception as exc:
                # Registration is part of the publication: no usable orphan.
                raise PackError(f"pack registration failed; import rolled back: {exc}") from exc
        except Exception:
            if published:
                _rollback_published(target_root)
            raise
        finally:
            shutil.rmtree(staging, ignore_errors=True)
    return target_root


def _register_import(
    root: Path,
    *,
    pack_id: str,
    version: str,
    pack_hash: str,
    source_ref: str,
    authorization_ref: str,
    permissions: dict[str, bool],
    manifest: list[dict[str, Any]],
    confirm_idempotency_key: str | None,
) -> None:
    from ..runtime.events import append as append_event

    payload = {
        "pack_id": pack_id,
        "version": version,
        "pack_hash": pack_hash,
        "source": "external",
        "source_ref": source_ref[:MAX_TEXT_FIELD_CHARS],
        "authorization_ref": authorization_ref[:MAX_TEXT_FIELD_CHARS],
        "permissions": permissions,
        "files": manifest,
        "confirm_idempotency_key": (confirm_idempotency_key or "")[:200],
    }
    append_event(
        Path(root) / "packs" / "events.jsonl",
        "PACK_IMPORTED",
        payload,
        idempotency_key=f"pack-import:{pack_id}:{version}",
        stream_id="packs",
        run_id=pack_id,
    )


def confirm_pack(
    root: Path,
    *,
    confirm_token: str,
    pack_bytes: bytes,
    idempotency_key: str,
    session_token: str,
    instance_id: str,
    now: float | None = None,
) -> dict[str, Any]:
    """Consume the one-time token and publish. Replay/tamper/expiry are refused."""
    if not isinstance(confirm_token, str) or not confirm_token:
        raise PackError("confirm_token is required")
    if not isinstance(idempotency_key, str) or not idempotency_key.strip():
        raise PackError("idempotency_key is required")
    now = time.time() if now is None else float(now)

    token_path = _tokens_dir(root) / f"{_sha256_text(confirm_token)}.json"
    try:
        record = json.loads(token_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PackError("confirm token is unknown, expired or already used") from exc
    if record.get("schema") != "arena.pack-confirm/1.0":
        raise PackError("confirm token schema is not supported")
    if record.get("instance_id") != str(instance_id):
        raise PackError("confirm token belongs to another instance")
    if record.get("session_sha256") != _sha256_text(session_token):
        raise PackError("confirm token belongs to another session")
    if record.get("scope") != "instance-write":
        raise PackError("confirm token was not issued for an instance-write scope")
    if float(record.get("expires_at_epoch", 0)) <= now:
        token_path.unlink(missing_ok=True)
        raise PackError("confirm token expired")
    if record.get("payload_sha256") != hashlib.sha256(bytes(pack_bytes)).hexdigest():
        raise PackError("confirm payload differs from the previewed payload")
    files = _decode_payload(pack_bytes)
    doc = _pack_doc(files, authorization_ref=record.get("authorization_ref") or "bound-token")
    _validate_acceptance_files(files, doc.get("acceptance_refs"))
    if doc["id"] != record.get("pack_id") or doc["version"] != record.get("version"):
        raise PackError("confirm payload pack.yaml differs from the preview")

    # Single use: rename is atomic. If the import then fails, the token stays
    # consumed (fail-closed: re-preview instead of silently retrying).
    try:
        token_path.rename(token_path.with_name(token_path.name + ".used"))
    except FileNotFoundError as exc:
        raise PackError("confirm token was already used") from exc

    target = import_pack(
        root,
        pack_id=record["pack_id"],
        version=record["version"],
        source_ref=record["source_ref"],
        authorization_ref=record["authorization_ref"],
        pack_bytes=pack_bytes,
        expected_hash=record["pack_hash"],
        confirm_idempotency_key=idempotency_key,
    )
    return {
        "mode": "confirm",
        "pack_id": record["pack_id"],
        "version": record["version"],
        "pack_hash": record["pack_hash"],
        "path": str(target.relative_to(Path(root))),
        "files": len(record.get("manifest") or []),
        "verified": True,
    }


# --------------------------------------------------------------------------- #
# Registered-pack read-back
# --------------------------------------------------------------------------- #
def pack_registry(root: Path) -> dict[tuple[str, str], dict[str, Any]]:
    """Latest PACK_IMPORTED event per (pack_id, version) from <root>/packs."""
    from ..runtime.events import CorruptStream, replay

    stream = Path(root) / "packs" / "events.jsonl"
    try:
        records = replay(stream)
    except CorruptStream as exc:
        raise PackError(f"pack registry stream is corrupt: {exc}") from exc
    registry: dict[tuple[str, str], dict[str, Any]] = {}
    for record in records:
        if record.event.get("kind") != "PACK_IMPORTED":
            continue
        payload = record.payload
        registry[(str(payload.get("pack_id")), str(payload.get("version")))] = payload
    return registry


def registration_state(root: Path, pack_dir: Path) -> dict[str, Any]:
    """Read-time verification: a registered pack must still match its hash.

    CR-008: the document is parsed with ``parse_pack_yaml`` (duplicate keys /
    non-JSON rejected) and the declared id/version must equal the DIRECTORY
    identity (``<packs>/<id>/<version>``) — a pack.yaml that claims another
    pack's identity must never be verified against (or published as) that
    registration.
    """
    pack_dir = Path(pack_dir)
    try:
        doc = parse_pack_yaml((pack_dir / "pack.yaml").read_text(encoding="utf-8"))
    except (OSError, PackError) as exc:
        return {"registration": "invalid", "verified": False,
                "issue": f"pack.yaml unreadable: {exc}"}
    key = (str(doc.get("id")), str(doc.get("version")))
    if key != (pack_dir.parent.name, pack_dir.name):
        return {"registration": "invalid", "verified": False,
                "declared": {"id": key[0], "version": key[1]},
                "issue": "pack.yaml id/version do not match the pack directory"}
    registered = pack_registry(root).get(key)
    if registered is None:
        return {"registration": "unregistered", "verified": None,
                "issue": "runtime pack has no PACK_IMPORTED registration"}
    actual = compute_pack_hash(pack_dir)
    if actual != registered.get("pack_hash"):
        return {"registration": "registered", "verified": False,
                "registered_hash": registered.get("pack_hash"), "actual_hash": actual,
                "issue": "pack contents changed after registration"}
    return {"registration": "registered", "verified": True,
            "registered_hash": registered.get("pack_hash")}
