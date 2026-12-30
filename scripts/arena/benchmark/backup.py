"""D05: report export (sanitized) + backup/restore (tombstone-aware).

Reports are produced by the ONE aggregation entry (``aggregation.evaluate``) —
the same function CLI ``history`` and Web ``/history/metrics`` call — so the
numbers cannot diverge between surfaces. Sanitization only replaces DISPLAY
identity fields (a human reviewer id becomes a salted alias); it never recomputes
a count or a ratio (05 §3: 脱敏导出仅处理展示字段，不能改变计算口径). A metric
version bump archives the previous report instead of silently overwriting it.

Backup copies the authoritative catalog streams + referenced artifacts + a hash
manifest; restore validates the hash chain and NEVER revives tombstoned objects
(D-T12). All CLI-only for backup/restore (no Web command surface, api-contract
boundary).
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from pathlib import Path

from .golden import data_root

REPORTS_DIR = "reports"
ARCHIVE_DIR = "archive"
REPORT_FORMAT_VERSION = "2.0"


class BackupError(RuntimeError):
    pass


def _mask_reviewer(reviewer: str | None, salt: str = "") -> str:
    """De-identify a human reviewer: salted alias, never the raw id.

    The salt is per-report (random) so the same reviewer cannot be linked
    across exports; within one report the alias stays consistent.
    """
    if not reviewer:
        return "unknown"
    return hashlib.sha256((salt + reviewer).encode()).hexdigest()[:12]


def _sha(value) -> str:
    if isinstance(value, (bytes, bytearray)):
        return hashlib.sha256(bytes(value)).hexdigest()
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def _report_content_digest(report: dict) -> str:
    """Digest of the report's NUMBERS, ignoring salt/export-time metadata.

    The per-report salt changes on every export by design, so comparing whole
    files would archive an identical report on each run. What must never be lost
    is a report whose numbers or metric version differ.
    """
    stable = {
        key: value
        for key, value in report.items()
        if key not in {"sanitization", "exported_at"}
    }
    sanitization = dict(report.get("sanitization") or {})
    sanitization.pop("alias_salt", None)
    stable["sanitization"] = sanitization
    return _sha(stable)


def _archive_existing(path: Path, *, version: str) -> Path | None:
    """Move an existing report into the archive instead of overwriting it."""
    if not path.is_file():
        return None
    archive = path.parent / ARCHIVE_DIR
    archive.mkdir(parents=True, exist_ok=True, mode=0o700)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    target = archive / f"{path.stem}-{version}-{stamp}.json"
    counter = 1
    while target.exists():
        counter += 1
        target = archive / f"{path.stem}-{version}-{stamp}-{counter}.json"
    path.replace(target)
    return target


def export_report(
    root: Path, *, cohort: str, out_dir: Path | None = None, scope: list[str] | None = None,
) -> dict:
    """De-identified report from the ONE aggregation entry (S17).

    ``backup.export_report``, CLI ``arena report export`` and Web
    ``/history/metrics`` all call ``aggregation.evaluate`` — that is the only way
    their numbers can be guaranteed identical. Sanitization replaces DISPLAY
    fields only: the human reviewer behind a completion becomes a salted alias
    and nothing numeric is touched. Oracle/claim text never enters the payload
    the aggregation returns, so it cannot leak here.

    A report is written to ``report-{cohort}.json`` (the current file) but an
    existing different report is ARCHIVED first — a metric-version upgrade or a
    changed number never silently destroys history.
    """
    if cohort not in {"production", "track"}:
        raise BackupError("cohort must be production or track")
    import secrets

    from .aggregation import evaluate
    from .metrics import METRIC_DEFINITION_VERSION
    from .track import data_root as _track_root

    alias_salt = secrets.token_hex(8)  # per-report: prevents cross-report linkage
    evaluation = evaluate(Path(root), cohort=cohort, scope=scope)
    # Shallow copy: nested unit dicts are owned by this call, so sanitizing
    # them in place cannot mutate a shared cache. No number is recomputed.
    metrics = dict(evaluation)
    metrics["units"] = [dict(unit) for unit in evaluation.get("units", [])]
    actors: dict[str, str] = {}
    for unit in metrics["units"]:
        actor = unit.get("completion_actor")
        if actor:
            alias = actors.setdefault(actor, _mask_reviewer(actor, alias_salt))
            unit["completion_actor"] = alias

    report = {
        "report_format_version": REPORT_FORMAT_VERSION,
        "metric_definition_version": METRIC_DEFINITION_VERSION,
        "cohort": cohort,
        "exported_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "source": {
            "aggregation": "arena.benchmark.aggregation.evaluate",
            "scope": sorted(scope) if scope else None,
            "note": "identical numbers to CLI history and Web /history/metrics",
        },
        "metrics": metrics,
        "sanitization": {
            "oracle_text": "excluded (never leaves the aggregation payload)",
            "human_reviewer": "salted alias (sha256(salt+id)[:12], per-report salt)",
            "alias_salt": alias_salt,
            "computation": "unchanged — only display identity fields are replaced",
        },
        "completion_actors_masked": len(actors),
        "warnings": ["de-identified export; adoption is a human decision, not automatic"],
    }
    target = Path(out_dir) if out_dir else (_track_root(root) / REPORTS_DIR)
    target.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = target / f"report-{cohort}.json"
    if path.is_file():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            existing = None
        if existing is not None and _report_content_digest(existing) == _report_content_digest(report):
            # Same numbers, new salt: refresh the alias without archiving noise.
            pass
        else:
            _archive_existing(
                path,
                version=str((existing or {}).get("metric_definition_version") or "unknown"),
            )
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, sort_keys=True, ensure_ascii=False)
        handle.write("\n")
        handle.flush()
        import os

        os.fsync(handle.fileno())
    tmp.chmod(0o600)
    tmp.replace(path)
    return report


BENCHMARK_STREAMS = (
    "golden-catalog.jsonl",
    "tracks-catalog.jsonl",
    "oracle-viewed.jsonl",
)
ROOT_STREAMS = ("mappings/events.jsonl", "evaluations/events.jsonl")
#: Root-relative authority paths. Mappings/evaluations live at the workspace
#: root; catalogs and artifact trees live under benchmark/. The backup mirrors
#: that layout, so restore never has to guess where a stream belongs.
AUTHORITY_STREAMS = tuple(f"benchmark/{name}" for name in BENCHMARK_STREAMS) + ROOT_STREAMS
ARTIFACT_ROOTS = ("benchmark/golden", "benchmark/tracks", "benchmark/comparisons")
BACKUP_SCHEMA = "arena.benchmark.backup/2"
EVENT_SCHEMA = "arena.events/1"


def _fsync_dir(path: Path) -> None:
    import os

    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _safe_relative(relative: str) -> bool:
    """A backup path is a relative POSIX path with no traversal/absolute part."""
    text = str(relative)
    if not text or text.startswith("/") or "\\" in text or ":" in text:
        return False
    parts = text.split("/")
    return all(part not in {"", ".", ".."} for part in parts)


def _ignored_name(name: str) -> bool:
    return name.startswith(".") or name.endswith(".lock") or name.endswith(".tmp")


def _authority_paths(root: Path) -> list[str]:
    """The authoritative file set of one workspace, as ROOT-relative paths.

    A WHITELIST, deliberately: reports, archives, caches, secrets and run roots
    are never swept in. Symlinks and special files are refused (they can escape
    the root or change meaning between backup and restore).
    """
    root = Path(root)
    paths: list[str] = []
    for relative in AUTHORITY_STREAMS:
        path = root / relative
        if path.is_symlink():
            raise BackupError(f"authority stream is a symlink: {relative}")
        if path.exists() and not path.is_file():
            raise BackupError(f"authority stream is not a regular file: {relative}")
        if path.is_file():
            paths.append(relative)
    for root_name in ARTIFACT_ROOTS:
        root_dir = root / root_name
        if not root_dir.exists():
            continue
        if root_dir.is_symlink() or not root_dir.is_dir():
            raise BackupError(f"authority artifact root is unsafe: {root_name}")
        for path in sorted(root_dir.rglob("*")):
            relative = path.relative_to(root).as_posix()
            if path.is_symlink():
                raise BackupError(f"authority artifact is a symlink: {relative}")
            if path.is_dir():
                continue
            if not path.is_file():
                raise BackupError(f"authority artifact is not a regular file: {relative}")
            if _ignored_name(path.name):
                continue
            paths.append(relative)
    return sorted(set(paths))


def _inventory(src: Path) -> dict[str, dict]:
    entries: dict[str, dict] = {}
    for relative in _authority_paths(src):
        path = Path(src) / relative
        data = path.read_bytes()
        entries[relative] = {
            "sha256": hashlib.sha256(data).hexdigest(),
            "size": len(data),
            "type": "file",
        }
    return entries


def _stream_detail(path: Path, *, lock_free: bool = False) -> dict:
    from ..runtime.events import _parse_records, replay

    if not Path(path).is_file():
        records = []
    elif lock_free:
        # The caller already holds this stream's append lock; replay() would
        # try to take the same companion lock again (not reentrant).
        records = _parse_records(Path(path).read_bytes())
    else:
        records = list(replay(path))
    last = records[-1].event if records else {}
    return {
        "schema": EVENT_SCHEMA,
        "envelope_schema_version": last.get("schema_version"),
        "seq": int(last.get("seq") or 0),
        "last_event_hash": last.get("sha256"),
        "events": len(records),
    }


def _copy_verified(src_file: Path, dest_file: Path) -> None:
    import os

    dest_file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    data = Path(src_file).read_bytes()
    tmp = dest_file.with_name(dest_file.name + ".tmp")
    with tmp.open("wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    tmp.chmod(0o600)
    tmp.replace(dest_file)
    if dest_file.read_bytes() != data:
        raise BackupError(f"copied bytes differ from source: {dest_file}")
    _fsync_dir(dest_file.parent)


def _write_manifest(path: Path, manifest: dict) -> None:
    import os

    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=2, sort_keys=True, ensure_ascii=False)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    tmp.chmod(0o600)
    tmp.replace(path)
    _fsync_dir(path.parent)


def backup_root(root: Path, *, backup_dir: Path) -> dict:
    """Stable, atomic backup of the benchmark authority (RC11).

    Scope is the benchmark authority only: golden/tracks catalogs and artifacts,
    oracle-viewed, mappings and evaluations streams, and frozen comparison
    artifacts. Run roots are NOT implied — a benchmark backup never claims to
    have preserved the full workspace.

    Stability: every existing authority stream is held under its append lock
    while the source inventory is taken, copied and re-inventoried. A writer on
    any stream -> refusal. An artifact change between the two inventories ->
    refusal. Nothing is published unless the whole copy, the destination-byte
    hashes and the manifest succeeded: staging is fsynced and atomically
    renamed into place.
    """
    import os
    import uuid
    from contextlib import ExitStack

    from ..runtime.locks import LockTimeout, StreamWriteLock

    root = Path(root).resolve()
    src = data_root(root)
    if not src.is_dir():
        raise BackupError("no benchmark data to back up")
    backup_dir = Path(backup_dir).resolve()
    src_resolved = src.resolve()
    if backup_dir == src_resolved or backup_dir.is_relative_to(src_resolved) \
            or src_resolved.is_relative_to(backup_dir):
        raise BackupError("backup dir overlaps the benchmark data root — refusing")
    parent = backup_dir.parent
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if backup_dir.exists():
        if any(backup_dir.iterdir()):
            raise BackupError(
                f"backup dir already exists and is never overwritten: {backup_dir}"
            )
        backup_dir.rmdir()
    staging = parent / f".{backup_dir.name}.staging.{os.getpid()}.{uuid.uuid4().hex[:10]}"
    staging.mkdir(parents=True, mode=0o700)

    locks = []
    try:
        with ExitStack() as stack:
            for name in AUTHORITY_STREAMS:
                stream = root / name
                if not stream.exists():
                    continue
                try:
                    stack.enter_context(StreamWriteLock(stream, timeout=0.25))
                except LockTimeout as exc:
                    raise BackupError(f"active writer on {name}: {exc}") from exc
                locks.append(name)
            before = _inventory(root)
            streams = []
            stream_details: dict[str, dict] = {}
            for name in before:
                if name not in AUTHORITY_STREAMS:
                    continue
                streams.append(name)
                stream_details[name] = _stream_detail(root / name, lock_free=True)
            for relative, entry in sorted(before.items()):
                _copy_verified(root / relative, staging / relative)
            copied = _inventory(staging)
            if copied != before:
                raise BackupError(
                    "staged backup bytes differ from the locked source snapshot"
                )
            after = _inventory(root)
            if before != after:
                changed = sorted(set(before) ^ set(after)) or [
                    name for name in before
                    if before[name] != after.get(name)
                ]
                raise BackupError(
                    "benchmark authority changed during the backup; a stable snapshot "
                    "was not possible: " + ", ".join(changed[:10])
                )
            # The manifest hashes the TARGET bytes (verified equal to source
            # above), not a pre-copy hash of the source file.
            files = {relative: entry["sha256"] for relative, entry in sorted(copied.items())}
            manifest = {
                "schema": BACKUP_SCHEMA,
                "status": "complete",
                "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "scope": {
                    "authority": "benchmark",
                    "include": list(AUTHORITY_STREAMS) + list(ARTIFACT_ROOTS),
                    "exclude": ["reports", "archive", "run roots", "config", "secrets"],
                    "run_data_copied": False,
                },
                # Compatibility views (older consumers read a name list + sha map).
                "streams": streams,
                "files": files,
                # Full RC11 entries: target bytes, size, type and stream chain state.
                "file_entries": {
                    relative: dict(entry)
                    for relative, entry in sorted(copied.items())
                },
                "stream_details": stream_details,
                "artifact_roots": [
                    root_name for root_name in ARTIFACT_ROOTS
                    if any(name == root_name or name.startswith(root_name + "/") for name in copied)
                ],
                "run_refs": _run_references(root),
            }
            _write_manifest(staging / "manifest.json", manifest)
            _fsync_dir(staging)
        os.replace(staging, backup_dir)
        _fsync_dir(parent)
        return manifest
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def _run_references(src: Path) -> list[str]:
    """Run ids the authoritative evaluation records point at (not copied data).

    Called while the stream locks are held, so it parses the locked bytes
    directly instead of re-acquiring the companion lock through ``replay``.
    """
    from ..runtime.events import _parse_records

    refs: set[str] = set()
    for name in ROOT_STREAMS:
        path = Path(src) / name
        if not path.is_file():
            continue
        try:
            for record in _parse_records(path.read_bytes()):
                key = (record.event.get("payload") or {}).get("evaluation_key") or {}
                run_id = key.get("run_id") or (record.event.get("payload") or {}).get("run_id")
                if run_id:
                    refs.add(str(run_id))
        except Exception:
            # Replay corruption is refused by restore/aggregation; the reference
            # list is descriptive only.
            continue
    return sorted(refs)


def _manifest_entries(manifest: dict) -> dict[str, dict]:
    if not isinstance(manifest, dict):
        raise BackupError("backup manifest is not an object")
    raw = manifest.get("file_entries")
    if isinstance(raw, dict):
        entries: dict[str, dict] = {}
        for relative, value in raw.items():
            if not _safe_relative(relative) or not isinstance(value, dict):
                raise BackupError(f"unsafe or malformed manifest entry: {relative!r}")
            digest = value.get("sha256")
            size = value.get("size")
            if not isinstance(digest, str) or len(digest) != 64:
                raise BackupError(f"manifest entry has no SHA256: {relative}")
            if not isinstance(size, int) or isinstance(size, bool) or size < 0:
                raise BackupError(f"manifest entry has no valid size: {relative}")
            if value.get("type", "file") != "file":
                raise BackupError(f"manifest entry is not a regular file: {relative}")
            entries[relative] = {
                "sha256": digest, "size": size, "type": "file",
            }
        return entries
    legacy = manifest.get("files")
    if not isinstance(legacy, dict):
        raise BackupError("manifest has no file list")
    entries = {}
    for relative, digest in legacy.items():
        if not _safe_relative(relative) or not isinstance(digest, str):
            raise BackupError(f"unsafe or malformed legacy manifest entry: {relative!r}")
        path = Path(relative)
        entries[relative] = {"sha256": digest, "size": None, "type": "file", "legacy": True}
    return entries


def _validate_backup_tree(backup_dir: Path, entries: dict[str, dict]) -> None:
    actual: set[str] = set()
    for path in sorted(backup_dir.rglob("*")):
        relative = path.relative_to(backup_dir).as_posix()
        if relative == "manifest.json":
            continue
        if path.is_symlink():
            raise BackupError(f"backup contains a symlink: {relative}")
        if path.is_dir():
            continue
        if path.name.endswith(".lock"):
            # Companion lock files are reader sidecars generated by replay,
            # never backup content; they are not part of the manifest set.
            continue
        if not path.is_file():
            raise BackupError(f"backup contains a non-regular file: {relative}")
        actual.add(relative)
    expected = set(entries)
    unlisted = sorted(actual - expected)
    if unlisted:
        raise BackupError(
            "backup contains files not listed in its manifest: " + ", ".join(unlisted[:10])
        )
    missing = sorted(expected - actual)
    if missing:
        raise BackupError(
            "backup is missing files its manifest lists: " + ", ".join(missing[:10])
        )
    for relative, entry in entries.items():
        data = (backup_dir / relative).read_bytes()
        if hashlib.sha256(data).hexdigest() != entry["sha256"]:
            raise BackupError(f"hash mismatch on {relative} — refusing restore")
        if entry.get("size") is not None and len(data) != entry["size"]:
            raise BackupError(f"size mismatch on {relative} — refusing restore")


def _validate_stream_details(backup_dir: Path, manifest: dict) -> None:
    details = manifest.get("stream_details")
    if not isinstance(details, dict):
        return
    for name, expected in details.items():
        if not isinstance(expected, dict):
            raise BackupError(f"malformed stream detail: {name!r}")
        actual = _stream_detail(backup_dir / name)
        for field in ("seq", "last_event_hash", "schema"):
            if expected.get(field) != actual.get(field):
                raise BackupError(
                    f"stream state mismatch on {name}: {field} "
                    f"{actual.get(field)!r} != {expected.get(field)!r}"
                )


def _current_artifacts(restored: Path) -> dict[str, dict]:
    """Current artifact files (not streams) under the authority scope."""
    entries: dict[str, dict] = {}
    for root_name in ARTIFACT_ROOTS:
        root = restored / root_name
        if not root.exists():
            continue
        if root.is_symlink() or not root.is_dir():
            raise BackupError(f"current artifact root is unsafe: {root_name}")
        for path in sorted(root.rglob("*")):
            relative = path.relative_to(restored).as_posix()
            if path.is_symlink():
                raise BackupError(f"current artifact is a symlink: {relative}")
            if path.is_dir():
                continue
            if not path.is_file():
                raise BackupError(f"current artifact is not a regular file: {relative}")
            if _ignored_name(path.name):
                continue
            data = path.read_bytes()
            entries[relative] = {
                "sha256": hashlib.sha256(data).hexdigest(), "size": len(data),
            }
    return entries


def _prepare_restore(
    restored: Path, backup_dir: Path, entries: dict[str, dict],
    stream_names: set[str],
) -> tuple[dict[str, Path], dict[str, Path]]:
    """Copy listed bytes into same-filesystem temp files/dirs and verify them."""
    import os
    import uuid

    token = uuid.uuid4().hex[:10]
    temp_streams: dict[str, Path] = {}
    for relative in sorted(stream_names):
        source = backup_dir / relative
        target = restored / relative
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        temp = target.with_name(f".{target.name}.restore.{token}")
        _copy_verified(source, temp)
        temp_streams[relative] = temp
    temp_roots: dict[str, Path] = {}
    for root_name in ARTIFACT_ROOTS:
        members = {
            relative: entry for relative, entry in entries.items()
            if relative.startswith(root_name + "/")
        }
        if not members:
            continue
        destination = restored / root_name
        destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        temp_root = destination.parent / f".{destination.name}.restore.{token}"
        if temp_root.exists():
            shutil.rmtree(temp_root)
        temp_root.mkdir(parents=True, mode=0o700)
        for relative, entry in members.items():
            target = temp_root / relative[len(root_name) + 1:]
            _copy_verified(backup_dir / relative, target)
            if hashlib.sha256(target.read_bytes()).hexdigest() != entry["sha256"]:
                raise BackupError(f"staged restore bytes differ: {relative}")
        temp_roots[root_name] = temp_root
    return temp_streams, temp_roots


def _commit_restore(
    restored: Path, temp_streams: dict[str, Path], temp_roots: dict[str, Path],
) -> None:
    import os
    import uuid

    token = uuid.uuid4().hex[:10]
    backups: list[tuple[Path, Path | None]] = []
    committed: list[Path] = []
    try:
        for relative, temp in sorted(temp_streams.items()):
            target = restored / relative
            old = None
            if target.exists():
                old = target.with_name(f".{target.name}.pre-restore.{token}")
                os.replace(target, old)
            backups.append((target, old))
            os.replace(temp, target)
            committed.append(target)
            _fsync_dir(target.parent)
        for root_name, temp in sorted(temp_roots.items()):
            target = restored / root_name
            old = None
            if target.exists():
                old = target.parent / f".{target.name}.pre-restore.{token}"
                os.replace(target, old)
            backups.append((target, old))
            os.replace(temp, target)
            committed.append(target)
            _fsync_dir(restored)
    except BaseException:
        for target in reversed(committed):
            if target.is_dir():
                shutil.rmtree(target, ignore_errors=True)
            else:
                target.unlink(missing_ok=True)
        for target, old in reversed(backups):
            if old is not None and old.exists():
                os.replace(old, target)
        raise
    else:
        # Only after every rename succeeded do the pre-restore copies become
        # disposable; until this point the old facts are recoverable.
        for _, old in backups:
            if old is None:
                continue
            if old.is_dir():
                shutil.rmtree(old, ignore_errors=True)
            else:
                old.unlink(missing_ok=True)


def restore_backup(root: Path, *, backup_dir: Path) -> dict:
    """Validate every byte, then restore through staging + atomic switch.

    Refused, never repaired silently: a missing/unlisted file, a tampered hash
    or size, a corrupt event chain, a stream the backup does not contain, a
    current stream that diverged after the backup, post-backup tombstones, and
    any current artifact the backup would discard. Old manifests remain
    readable (read-only compatibility), never rewritten by this function.
    """
    import re
    from contextlib import ExitStack

    from ..runtime.events import CorruptStream, _parse_records, replay as _replay
    from ..runtime.locks import LockTimeout, StreamWriteLock

    backup_dir = Path(backup_dir).resolve()
    manifest_path = backup_dir / "manifest.json"
    if not manifest_path.is_file():
        raise BackupError("no manifest — refusing restore")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BackupError(f"manifest is not readable: {exc}") from exc
    if not isinstance(manifest, dict):
        raise BackupError("manifest is not an object")
    if manifest.get("status") not in {None, "complete"}:
        raise BackupError("manifest does not describe a completed backup")
    if manifest.get("schema") != BACKUP_SCHEMA:
        raise BackupError(
            "legacy backup format is read-only; create a current backup with "
            f"{BACKUP_SCHEMA} before restoring"
        )
    entries = _manifest_entries(manifest)
    _validate_backup_tree(backup_dir, entries)

    stream_names = {
        str(name) for name in (manifest.get("streams") or [])
        if isinstance(name, str)
    }
    for stream_name in stream_names:
        if not _safe_relative(stream_name) or not re.fullmatch(r"(.+/)?[A-Za-z0-9._-]+\.jsonl", stream_name):
            raise BackupError(f"unsafe stream name in manifest: {stream_name!r}")
        if stream_name not in entries:
            raise BackupError(f"manifest stream is not in its file set: {stream_name}")
        try:
            _replay(backup_dir / stream_name)
        except CorruptStream as exc:
            raise BackupError(f"event chain corrupt: {stream_name}: {exc}") from exc
    _validate_stream_details(backup_dir, manifest)

    restored = Path(root).resolve()
    restored.mkdir(parents=True, exist_ok=True, mode=0o700)
    locks = []
    try:
        with ExitStack() as stack:
            for name in AUTHORITY_STREAMS:
                try:
                    stack.enter_context(
                        StreamWriteLock(restored / name, timeout=0.25)
                    )
                except LockTimeout as exc:
                    raise BackupError(f"active writer on {name}: {exc}") from exc
                locks.append(name)

            blocked = []
            diverged = []
            for stream_name in sorted(stream_names):
                current = restored / stream_name
                backup = backup_dir / stream_name
                if not current.exists():
                    continue
                current_bytes = current.read_bytes()
                backup_bytes = backup.read_bytes()
                backup_tombstone_refs = {
                    ((r.event.get("payload") or {}).get("case_id", ""),
                     (r.event.get("payload") or {}).get("version", ""))
                    for r in _replay(backup)
                    if r.event.get("kind", "").endswith("TOMBSTONED")
                }
                # The current stream's append lock is held by this restore;
                # parse its stable bytes without re-acquiring the lock.
                # CR-027: the tombstone check runs BEFORE the divergence
                # guard — corrupt `current` bytes must not skip it, or a
                # restore could resurrect a tombstone hiding in the corrupt
                # stream that the backup predates.
                try:
                    current_records = _parse_records(current_bytes)
                except Exception:
                    diverged.append(stream_name)
                    continue
                for record in current_records:
                    event = record.event
                    payload = event.get("payload") or {}
                    if not event.get("kind", "").endswith("TOMBSTONED"):
                        continue
                    ref = (payload.get("case_id", ""), payload.get("version", ""))
                    if ref not in backup_tombstone_refs:
                        blocked.append(f"{stream_name}:{ref[0]}@{ref[1]}")
                if not backup_bytes.startswith(current_bytes):
                    diverged.append(stream_name)
                    continue
            if blocked:
                raise BackupError(
                    "restore would resurrect tombstones recorded after the backup: "
                    + ", ".join(blocked) + " — back up again first or reconcile manually"
                )
            if diverged:
                raise BackupError(
                    "restore would discard events recorded after the backup: "
                    + ", ".join(sorted(diverged)) + " — take a fresh backup first"
                )
            # A stream/artifact the backup lacks but the target already has is a
            # missing authority stream, not something to silently leave behind.
            for name in AUTHORITY_STREAMS:
                current = restored / name
                if current.exists() and current.stat().st_size and name not in stream_names:
                    raise BackupError(
                        f"backup is missing the authority stream {name}; refusing restore"
                    )
            current_artifacts = _current_artifacts(restored)
            new_facts = sorted(
                relative for relative, entry in current_artifacts.items()
                if relative not in entries
            )
            if new_facts:
                raise BackupError(
                    "restore would discard facts created after the backup: "
                    + ", ".join(new_facts[:10]) + " — take a fresh backup first"
                )
            changed_artifacts = sorted(
                relative for relative, entry in current_artifacts.items()
                if relative in entries and entries[relative]["sha256"] != entry["sha256"]
            )
            if changed_artifacts:
                raise BackupError(
                    "restore would overwrite a diverged artifact: "
                    + ", ".join(changed_artifacts[:10])
                )
            temp_streams, temp_roots = _prepare_restore(
                restored, backup_dir, entries, stream_names,
            )
            _commit_restore(restored, temp_streams, temp_roots)
    except BaseException:
        raise

    for stream_name in sorted(stream_names):
        try:
            _replay(restored / stream_name)
        except CorruptStream as exc:
            raise BackupError(f"restored stream failed replay: {stream_name}: {exc}") from exc
    restored_files = _inventory(restored)
    for relative, entry in entries.items():
        if relative in stream_names:
            continue
        actual = restored_files.get(relative)
        if not actual or actual["sha256"] != entry["sha256"]:
            raise BackupError(f"restored file does not match the manifest: {relative}")

    preserved_count = 0
    for stream_name in sorted(stream_names):
        path = restored / stream_name
        if path.is_file():
            for record in _replay(path):
                if record.event.get("kind", "").endswith("TOMBSTONED"):
                    preserved_count += 1
    tombstones_in_backup = any(
        record.event.get("kind", "").endswith("TOMBSTONED")
        for stream_name in sorted(stream_names)
        for record in _replay(backup_dir / stream_name)
    ) if all((backup_dir / s).is_file() for s in stream_names) else False
    tombstones_preserved = (preserved_count > 0) if tombstones_in_backup else True
    return {
        "restored_streams": len(stream_names),
        "files_verified": len(entries),
        "tombstones_preserved": tombstones_preserved,
        "manifest_schema": manifest.get("schema") or "legacy-read-only",
        "scope": "benchmark-authority",
        "run_data_copied": False,
    }
