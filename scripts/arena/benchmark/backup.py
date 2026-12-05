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
            existing = json.loads(path.read_text())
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
