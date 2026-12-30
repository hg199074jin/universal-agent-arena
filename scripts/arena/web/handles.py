"""Authorized local path handles for Web input/config references (R16).

Only the CLI registers handles; the Web layer consumes opaque ids and never
accepts arbitrary path strings, relative traversal or URLs.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import uuid
from pathlib import Path


class HandleError(ValueError):
    pass


def _store_path(root: Path) -> Path:
    return Path(root) / "web" / "handles.json"


def _load(root: Path) -> dict:
    path = _store_path(root)
    if not path.exists():
        return {"handles": {}}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise HandleError(f"handle store unreadable: {exc}") from exc


def _save(root: Path, data: dict) -> None:
    path = _store_path(root)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    # CR-030: a FIXED .tmp name let two concurrent registrations overwrite
    # each other's temp file (interleaved writes, lost handles). Unique temp
    # name + the store's companion lock serialize read-modify-write cycles.
    from ..runtime.locks import StreamWriteLock

    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        with StreamWriteLock(path):
            tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
            tmp.chmod(0o600)
            os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def register_handle(root: str | Path, target: str | Path, *, kind: str = "input", label: str | None = None) -> dict:
    """Register an absolute local path (file or directory) as an opaque handle."""
    if kind not in {"input", "config"}:
        raise HandleError("kind must be input or config")
    path = Path(target)
    if not path.is_absolute():
        raise HandleError("handle target must be an absolute path")
    resolved = path.resolve()
    if not resolved.exists():
        raise HandleError(f"handle target does not exist: {target}")
    handle_id = f"ih_{uuid.uuid4().hex}"
    digest = hashlib.sha256(str(resolved).encode("utf-8")).hexdigest()
    data = _load(root)
    data.setdefault("handles", {})[handle_id] = {
        "kind": kind,
        "path": str(resolved),
        "sha256": digest,
        "label": label,
    }
    _save(root, data)
    return {"handle": handle_id, "kind": kind, "label": label}


def resolve_handle(root: str | Path, handle_id: str, *, expected_kind: str | None = None) -> dict:
    """Resolve an opaque handle id; ``expected_kind`` pins the handle class.

    CR-003: callers consume handle paths in role-specific ways (an ``input``
    path becomes task material, a ``config`` path becomes run configuration).
    Without a kind check an untrusted ``input`` handle could be smuggled in as
    ``config_ref`` (arbitrary command lines via agents.<name>.command) or a
    ``config`` handle as task input (local config disclosure).
    """
    data = _load(root)
    entry = data.get("handles", {}).get(handle_id)
    if not entry:
        raise HandleError("unknown handle")
    if expected_kind is not None and entry.get("kind") != expected_kind:
        raise HandleError(f"handle kind mismatch: expected {expected_kind}")
    path = Path(entry["path"])
    if not path.exists():
        raise HandleError("handle target is no longer available")
    return entry


def revoke_handle(root: str | Path, handle_id: str) -> bool:
    data = _load(root)
    if handle_id in data.get("handles", {}):
        del data["handles"][handle_id]
        _save(root, data)
        return True
    return False


def list_handles(root: str | Path) -> list[dict]:
    data = _load(root)
    return [{"handle": key, **value} for key, value in data.get("handles", {}).items()]
