"""D05: report export (sanitized) + backup/restore (tombstone-aware).

Reports export only de-identified metrics + evidence provenance +口径
(human reviewer ids masked). Backup copies the authoritative catalog
streams + referenced artifacts + a hash manifest; restore validates the
hash chain and NEVER revives tombstoned objects (D-T12). All CLI-only
for backup/restore (no Web command surface, api-contract boundary).
"""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

from .golden import data_root
from .metrics import MappingInput

REPORTS_DIR = "reports"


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


def export_report(root: Path, *, cohort: str, out_dir: Path | None = None) -> dict:
    """De-identified metrics report aggregated from authoritative streams.

Oracle text never enters the report; human_reviewer ids are masked to an
alias; evidence provenance + metric_definition_version travel with it.
"""
    if cohort not in {"production", "track"}:
        raise BackupError("cohort must be production or track")
    import secrets

    alias_salt = secrets.token_hex(8)  # per-report: prevents cross-report linkage

    from .golden import catalog_stream_path
    from .metrics import METRIC_DEFINITION_VERSION, MetricsInput, snapshot
    from .track import data_root as _track_root

    mappings = []
    catalog = _track_root(root) / "golden-catalog.jsonl"
    if catalog.is_file():
        from ..runtime.events import replay as _replay

        tombstoned = {
            (r.event.get("payload") or {}).get("case_id", "")
            for r in _replay(catalog)
            if r.event.get("kind", "").endswith("TOMBSTONED")
        }
        for record in _replay(catalog):
            event = record.event
            if event.get("kind") == "GOLDEN_CASE_CONFIRMED":
                case = (event.get("payload") or {}).get("case") or {}
                if (case.get("case_id")) in tombstoned:
                    continue  # deleted cases never count toward metrics
                mappings.append(MappingInput(
                    candidate=_mask_reviewer(case.get("human_reviewer"), alias_salt),
                    point_id=case.get("case_id"),
                    human_status="confirmed",
                ))
    report = {
        "metric_definition_version": METRIC_DEFINITION_VERSION,
        "cohort": cohort,
        "metrics": snapshot(MetricsInput(cohort=cohort, mappings=mappings)),
        "sanitization": {
            "oracle_text": "excluded",
            "human_reviewer": "salted alias (sha256(salt+id)[:12], per-report salt)",
            "alias_salt": alias_salt,
            "evidence_provenance": "included",
        },
        "warnings": ["de-identified export; adoption is a human decision, not automatic"],
    }
    target = out_dir or (_track_root(root) / REPORTS_DIR)
    target.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = target / f"report-{cohort}.json"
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


def backup_root(root: Path, *, backup_dir: Path) -> dict:
    """Copy authoritative streams + artifacts + hash manifest (CLI-only op)."""
    src = data_root(root)
    if not src.is_dir():
        raise BackupError("no benchmark data to back up")
    backup_dir = Path(backup_dir).resolve()
    src_resolved = src.resolve()
    # Overlap guard: a backup inside the data root (or containing it) would
    # corrupt itself / recurse — refuse outright.
    if backup_dir == src_resolved or backup_dir.is_relative_to(src_resolved) \
            or src_resolved.is_relative_to(backup_dir):
        raise BackupError("backup dir overlaps the benchmark data root — refusing")
    backup_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    manifest = {"files": {}, "streams": []}
    for stream_name in ("golden-catalog.jsonl", "tracks-catalog.jsonl", "oracle-viewed.jsonl"):
        src_path = src / stream_name
        if src_path.is_file():
            dest = backup_dir / stream_name
            shutil.copy2(src_path, dest)
            dest.chmod(0o600)
            manifest["streams"].append(stream_name)
            manifest["files"][stream_name] = _sha(src_path.read_bytes())
    for artifacts in (src / "golden", src / "tracks"):
        if artifacts.is_dir():
            dest = backup_dir / artifacts.name
            if dest.exists():
                shutil.rmtree(dest)
            shutil.copytree(artifacts, dest)
            for path in sorted(dest.rglob("*")):
                if path.is_file():
                    manifest["files"][str(path.relative_to(backup_dir))] = _sha(path.read_bytes())
    manifest_path = backup_dir / "manifest.json"
    with manifest_path.open("w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=2, sort_keys=True, ensure_ascii=False)
        handle.write("\n")
    return manifest


def restore_backup(root: Path, *, backup_dir: Path) -> dict:
    """Restore validates hashes; tombstoned objects stay deleted (D-T12)."""
    backup_dir = Path(backup_dir).resolve()
    manifest_path = backup_dir / "manifest.json"
    if not manifest_path.is_file():
        raise BackupError("no manifest — refusing restore")
    manifest = json.loads(manifest_path.read_text())
    for rel, expected in manifest["files"].items():
        path = (backup_dir / rel).resolve()
        if not path.is_relative_to(backup_dir) or not path.is_file():
            raise BackupError(f"backup path escapes the backup dir: {rel}")
        if _sha(path.read_bytes()) != expected:
            raise BackupError(f"hash mismatch on {rel} — refusing restore")
    # Event streams must replay cleanly (hash-chain integrity), never
    # restoring a corrupted chain that would resurrect tombstoned objects.
    from ..runtime.events import CorruptStream, replay as _replay

    import re as _re

    for stream_name in manifest["streams"]:
        # Validate EVERY stream name BEFORE any replay/copy (Minor: an unsafe
        # name must never be read, replayed, or placed next to a lock file).
        if not isinstance(stream_name, str) or not _re.fullmatch(r"[A-Za-z0-9._-]+\.jsonl", stream_name):
            raise BackupError(f"unsafe stream name in manifest: {stream_name!r}")
        try:
            _replay(backup_dir / stream_name)
        except CorruptStream as exc:
            raise BackupError(f"event chain corrupt: {stream_name}: {exc}") from exc
    restored = data_root(root)
    # Never resurrect tombstoned objects: tombstone events recorded AFTER the
    # backup are preserved by refusal of blind overwrite (operator reconciles).
    from ..runtime.events import replay as _replay

    blocked = []
    diverged = []

    for stream_name in manifest["streams"]:
        current = restored / stream_name
        backup = backup_dir / stream_name
        if not backup.is_file() or not current.exists():
            continue
        # Any divergence beyond the backup would be silently discarded by the
        # overwrite — refuse (not only tombstone resurrection). Append-only
        # logs mean the current stream must be a PREFIX of the backup.
        current_bytes = current.read_bytes()
        backup_bytes = backup.read_bytes()
        if not backup_bytes.startswith(current_bytes):
            diverged.append(stream_name)
            continue  # never replay a diverged stream for the tombstone scan
        backup_tombstone_refs = {
            ((r.event.get("payload") or {}).get("case_id", ""),
             (r.event.get("payload") or {}).get("version", ""))
            for r in _replay(backup)
            if r.event.get("kind", "").endswith("TOMBSTONED")
        }
        for record in _replay(current):
            event = record.event
            payload = event.get("payload") or {}
            if not event.get("kind", "").endswith("TOMBSTONED"):
                continue
            ref = (payload.get("case_id", ""), payload.get("version", ""))
            if ref not in backup_tombstone_refs:
                blocked.append(f"{stream_name}:{ref[0]}@{ref[1]}")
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
    for stream_name in manifest["streams"]:
        src = (backup_dir / stream_name).resolve()
        dest = (restored / stream_name).resolve()
        if not src.is_relative_to(backup_dir.resolve()) or not dest.is_relative_to(restored.resolve()):
            raise BackupError(f"stream path escapes its root: {stream_name}")
        shutil.copy2(src, dest)
        dest.chmod(0o600)
    for artifacts in ("golden", "tracks"):
        src = backup_dir / artifacts
        if src.is_dir():
            dest = restored / artifacts
            if dest.exists():
                shutil.rmtree(dest)
            shutil.copytree(src, dest)
    preserved_count = 0
    for stream_name in manifest["streams"]:
        path = restored / stream_name
        if path.is_file():
            for record in _replay(path):
                if record.event.get("kind", "").endswith("TOMBSTONED"):
                    preserved_count += 1
    # factual: preserved when tombstones survived the restore; a clean
    # restore with no tombstones anywhere also reports True (nothing lost).
    tombstones_in_backup = any(
        record.event.get("kind", "").endswith("TOMBSTONED")
        for stream_name in manifest["streams"]
        for record in _replay(backup_dir / stream_name)
    ) if all((backup_dir / s).is_file() for s in manifest["streams"]) else False
    tombstones_preserved = (preserved_count > 0) if tombstones_in_backup else True
    return {"restored_streams": len(manifest["streams"]),
            "files_verified": len(manifest["files"]),
            "tombstones_preserved": tombstones_preserved}
