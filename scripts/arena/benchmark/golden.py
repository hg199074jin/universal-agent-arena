"""D01: golden-case entry — two-step human confirmation, split integrity,
tombstones; authoritative catalog stream + immutable artifacts (plan rev2.1).

Entry gates (D-T02): actor is CHANNEL-derived (Web interactive session /
CLI TTY + explicit flags) — a request-body actor_type is never trusted;
AI self-evaluation, unresolved, unredacted, or reason-less proposals are
refused. Split rules (D-T03): same project_id or task_family (same calendar
quarter) or same near_duplicate_key forces one split; random splits are
refused (409 SPLIT_LEAK_RISK). Oracle content is never in git/docs —
artifacts live under the private data root (0700/0600).
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

from ..runtime.events import append as append_event
from ..runtime.events import replay as replay_events

SIMPLE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\Z")
CASE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}\Z")
QUARTER_RE = re.compile(r"\d{4}-Q[1-4]\Z")
CURRENT_METRIC_VERSION = "1.0"


class GoldenError(RuntimeError):
    pass


class GoldenEntryRefused(GoldenError):
    pass


class GoldenPending(GoldenError):
    """Confirm prerequisites unmet (e.g. oracle hash not yet reviewed)."""


class GoldenLeakRisk(GoldenError):
    pass


def _canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _sha(value) -> str:
    return hashlib.sha256(_canonical(value).encode()).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def data_root(root: Path) -> Path:
    root = Path(root)
    base = root / "benchmark"
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    return base


def catalog_stream_path(root: Path) -> Path:
    return data_root(root) / "golden-catalog.jsonl"


def cases_root(root: Path, case_id: str) -> Path:
    if not CASE_ID_RE.fullmatch(case_id):
        raise GoldenError("case_id must be a simple lowercase name")
    base = data_root(root) / "golden" / "cases" / case_id
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    return base


def track_refs_root(root: Path) -> Path:
    base = data_root(root) / "golden" / "track-refs"
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    return base


def _load_existing(root: Path, case_id: str) -> dict:
    path = catalog_stream_path(root)
    if not path.exists():
        return {}
    found = {}
    for record in replay_events(path):
        event = record.event
        payload = event.get("payload") or {}
        if event.get("kind") == "GOLDEN_CASE_CONFIRMED" and payload.get("case_id") == case_id:
            found["confirmed"] = True
        if event.get("kind") == "GOLDEN_CASE_TOMBSTONED" and payload.get("case_id") == case_id:
            found["tombstoned"] = True
    return found


def _tombstoned_refs(path: Path) -> set[tuple[str, str]]:
    """(case_id, version) pairs tombstoned by the catalog stream (CR-027).

    A GOLDEN_CASE_CONFIRMED event snapshots ``case.tombstoned`` at confirm
    time; a case tombstoned AFTER confirmation still looks live to any
    consumer that only reads the confirm payload. The TOMBSTONED events are
    the authority.
    """
    refs: set[tuple[str, str]] = set()
    if not path.exists():
        return refs
    for record in replay_events(path):
        event = record.event
        if event.get("kind") != "GOLDEN_CASE_TOMBSTONED":
            continue
        payload = event.get("payload") or {}
        refs.add((str(payload.get("case_id")), str(payload.get("version"))))
    return refs


def _check_split_conflicts(root: Path, proposed: dict, exclude: str | None) -> None:
    path = catalog_stream_path(root)
    if not path.exists():
        return
    tombstoned = _tombstoned_refs(path)
    for record in replay_events(path):
        event = record.event
        if event.get("kind") != "GOLDEN_CASE_CONFIRMED":
            continue
        payload = event.get("payload") or {}
        if exclude is not None and payload.get("case_id") == exclude:
            continue
        # CR-027: a case tombstoned after confirmation must not guard split
        # conflicts — its ref is dead, so a same-bucket proposal is legitimate.
        if (str(payload.get("case_id")), str(payload.get("version"))) in tombstoned:
            continue
        other = payload.get("case") or {}
        if other.get("tombstoned"):
            continue
        same_project = bool(proposed.get("project_id")) and proposed.get("project_id") == other.get("project_id")
        same_family = bool(proposed.get("task_family")) and proposed.get("task_family") == other.get("task_family")
        same_near = bool(proposed.get("near_duplicate_key")) and proposed.get("near_duplicate_key") == other.get("near_duplicate_key")
        if (same_project or same_family or same_near) and proposed.get("split") != other.get("split"):
            raise GoldenLeakRisk(
                f"split conflict: case shares {('project' if same_project else 'family' if same_family else 'near-duplicate')} "
                f"with {other.get('case_id')} but split {proposed.get('split')!r} != {other.get('split')!r}"
            )


def propose(
    root: Path,
    *,
    case_id: str,
    version: str,
    input_hash: str,
    oracle_version: str,
    split: str,
    claim: str,
    project_id: str | None = None,
    task_family: str | None = None,
    near_duplicate_key: str | None = None,
    provenance: dict | None = None,
) -> dict:
    """Step 1: record a pending golden-case proposal (pending until confirm)."""
    if not CASE_ID_RE.fullmatch(case_id):
        raise GoldenError("case_id must be a simple lowercase name")
    if not SIMPLE_NAME.fullmatch(version or ""):
        raise GoldenError("version must be a simple name")
    if split not in {"dev", "holdout", "cross_project"}:
        raise GoldenError("split must be dev, holdout or cross_project")
    if not claim or not claim.strip():
        raise GoldenEntryRefused("claim (human oracle text) is required")
    if provenance and provenance.get("source") == "ai_self_eval":
        raise GoldenEntryRefused("AI self-evaluation may not enter the golden set")
    if (provenance or {}).get("status") == "unresolved":
        raise GoldenEntryRefused("unresolved proposals must not enter the golden set")
    existing = _load_existing(root, case_id)
    if existing.get("tombstoned"):
        raise GoldenError(f"case {case_id} is tombstoned; historical versions are immutable (revive via a new case_id)")
    record = {
        "case_id": case_id,
        "version": version,
        "input_hash": input_hash,
        "oracle_version": oracle_version,
        "split": split,
        "claim": claim,
        "project_id": project_id,
        "task_family": task_family,
        "near_duplicate_key": near_duplicate_key,
        "provenance": provenance or {"source": "human", "status": "pending"},
        "proposed_at": _now(),
    }
    _check_split_conflicts(root, record, exclude=None)
    append_event(
        catalog_stream_path(root),
        "GOLDEN_CASE_IMPORTED",
        {"case_id": case_id, "version": version, "split": split, "status": "pending", "case": record},
        idempotency_key=f"golden-propose:{case_id}:{version}",
        stream_id="catalog",
        run_id=case_id,
        visibility="private",
    )
    return record


def confirm(
    root: Path,
    *,
    case_id: str,
    version: str,
    redaction_confirmed: bool,
    authorization_ref: str,
    reason: str,
    oracle_reviewed_hash: str,
    channel: str,
    actor: str,
    human_reviewer: str,
    input_snapshot_ref: str | None = None,
) -> dict:
    """Step 2: human confirmation binding the reviewed oracle content hash.

`channel` is derived by the caller (Web interactive session / CLI TTY) —
never from a request body. Non-human actors and reason-less confirms are
refused; the oracle hash must match the persisted current version.
"""
    if channel not in {"web_interactive", "cli_tty"}:
        raise GoldenEntryRefused(f"channel {channel!r} is not a confirmed human channel")
    if actor != "human":
        raise GoldenEntryRefused("actor must be human (channel-derived, never request-supplied)")
    if not reason or not reason.strip():
        raise GoldenEntryRefused("a reason is required — unreasoned confirmation is not truth")
    if not redaction_confirmed:
        raise GoldenEntryRefused("redaction must be confirmed before entering the golden set")
    if not authorization_ref:
        raise GoldenEntryRefused("an authorization record is required")
    if not human_reviewer:
        raise GoldenEntryRefused("the human reviewer must be recorded")

    persisted = _persisted_case(root, case_id, version)
    if persisted is None:
        raise GoldenPending("proposal not found — propose before confirm")
    persisted["confirmed_once"] = _has_confirmed(root, case_id, version)
    if persisted.get("confirmed_once"):
        raise GoldenEntryRefused(f"case {case_id}@{version} is already confirmed")
    if _is_tombstoned(root, case_id, version):
        raise GoldenEntryRefused(f"case {case_id}@{version} is tombstoned")
    _check_split_conflicts(root, persisted, exclude=case_id)
    # The oracle version declared at propose is frozen; confirm binds the
    # reviewed content hash to the SAME frozen content.
    if oracle_reviewed_hash != _oracle_content_hash(persisted):
        raise GoldenPending("oracle_reviewed_hash does not match the proposed oracle content — review the claim text")
    # D-T03 TOCTOU: a holdout case already referenced by a dev Track may not
    # become confirmed (the reference would then be a leak).
    if persisted.get("split") == "holdout":
        refs_path = track_refs_root(root) / "refs.jsonl"
        if refs_path.exists():
            for line in refs_path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                import json as _json

                ref = _json.loads(line)
                if ref.get("case_id") == case_id and ref.get("version") == version:
                    if (ref.get("split") or "dev") != "dev":  # old refs without split = dev (safe default)
                        continue  # holdout/cross_project referencing a holdout case is evaluation
                    raise GoldenEntryRefused(
                        f"case {case_id}@{version} is referenced by immutable dev track {ref.get('track_id')} — "
                        "confirming a holdout case into a dev track is a split leak; "
                        "re-verify the split before entering the golden set"
                    )

    confirmed = dict(persisted)
    confirmed.update({
        "status": "confirmed",
        "redaction_status": "confirmed",
        "reason": reason[:500],
        "authorization_ref": authorization_ref,
        "human_reviewer": human_reviewer,
        "channel": channel,
        "confirmed_at": _now(),
    })
    if input_snapshot_ref:
        confirmed["input_snapshot_ref"] = input_snapshot_ref

    # Persist the immutable artifact under the private data root.
    # CR-027: exist_ok — a crashed confirm that left the (empty) directory
    # behind must not make every retry fail with FileExistsError.
    artifact_dir = cases_root(root, case_id) / version
    artifact_dir.mkdir(mode=0o700, exist_ok=True)
    _write_artifact(artifact_dir / "case.json", confirmed)

    append_event(
        catalog_stream_path(root),
        "GOLDEN_CASE_CONFIRMED",
        {"case_id": case_id, "version": version, "input_hash": confirmed["input_hash"],
         "oracle_version": confirmed["oracle_version"], "split": confirmed["split"],
         "decision_id": f"dec-{uuid.uuid4().hex[:12]}", "case": confirmed},
        idempotency_key=f"golden-confirm:{case_id}:{version}",
        stream_id="catalog",
        run_id=case_id,
        visibility="private",
    )
    return confirmed


def _oracle_content_hash(persisted: dict) -> str:
    """Hash of the frozen oracle content the human reviewed."""
    content = {"point_id": persisted.get("point_id"), "claim": persisted.get("claim")}
    return _sha(content)


def _oracle_hash_of(persisted: dict) -> str:
    return persisted.get("oracle_hash") or _oracle_content_hash(persisted)


def _has_confirmed(root: Path, case_id: str, version: str) -> bool:
    path = catalog_stream_path(root)
    if not path.exists():
        return False
    for record in replay_events(path):
        event = record.event
        payload = event.get("payload") or {}
        if (event.get("kind") == "GOLDEN_CASE_CONFIRMED"
                and payload.get("case_id") == case_id
                and (payload.get("case") or {}).get("version") == version):
            return True
    return False


def _is_tombstoned(root: Path, case_id: str, version: str | None = None) -> bool:
    path = catalog_stream_path(root)
    if not path.exists():
        return False
    for record in replay_events(path):
        event = record.event
        payload = event.get("payload") or {}
        if event.get("kind") == "GOLDEN_CASE_TOMBSTONED" and payload.get("case_id") == case_id:
            if version is None or payload.get("version") == version:
                return True
    return False


def confirmed_oracle_points(root: Path, *, include_tombstoned: bool = False) -> list[str]:
    """Frozen oracle point set from CONFIRMED golden cases.

    R11: this is the single oracle resolution shared by CLI history and Web
    /history/metrics. Pending proposals never enter truth; tombstoned cases
    are removed from the active projection.

    ``include_tombstoned=True`` returns the HISTORICAL point set (05 §1: 保留
    冻结历史证据). Aggregation subtracts the active set from it to learn which
    points a retraction invalidated, so a tombstone excludes a point from
    current statistics instead of silently turning work into a false positive.
    """
    path = catalog_stream_path(Path(root))
    if not path.exists():
        return []
    confirmed: dict[tuple[str, str], dict] = {}
    tombstoned: set[tuple[str, str | None]] = set()
    for record in replay_events(path):
        event = record.event
        payload = event.get("payload") or {}
        case = payload.get("case") or {}
        case_id = payload.get("case_id")
        version = case.get("version") or payload.get("version")
        if event.get("kind") == "GOLDEN_CASE_CONFIRMED" and case_id:
            confirmed[(case_id, str(version))] = payload
        elif event.get("kind") == "GOLDEN_CASE_TOMBSTONED" and case_id:
            tombstoned.add((case_id, version))
            tombstoned.add((case_id, None))
    points: list[str] = []
    for (case_id, version), payload in sorted(
        confirmed.items(), key=lambda kv: (kv[0][0], kv[0][1] or "")
    ):
        if not include_tombstoned and (
            (case_id, version) in tombstoned or (case_id, None) in tombstoned
        ):
            continue
        case = payload.get("case") or {}
        # The golden unit is (case_id, version); an explicit point_id wins when
        # the operator pinned granularity, else the composite case reference.
        point_id = case.get("point_id") or payload.get("point_id")
        points.append(str(point_id) if point_id else f"{case_id}@{version}")
    return points


def _persisted_case(root: Path, case_id: str, version: str) -> dict | None:
    """Latest pending-or-confirmed proposal for (case_id, version)."""
    path = catalog_stream_path(root)
    if not path.exists():
        return None
    latest = None
    for record in replay_events(path):
        event = record.event
        if event.get("kind") == "GOLDEN_CASE_IMPORTED":
            payload = event.get("payload") or {}
            if payload.get("case_id") == case_id:
                record = payload.get("case") or {}
                if record.get("version") == version:
                    latest = record
    return latest


def _write_artifact(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, sort_keys=True, ensure_ascii=False)
        handle.write("\n")
        handle.flush()
        import os

        os.fsync(handle.fileno())
    tmp.chmod(0o600)
    tmp.replace(path)


def load_confirmed_splits(root: Path) -> dict[str, set[str]]:
    """case_id -> split buckets over CONFIRMED golden cases (D-T03).

    CR-027: tombstoned (case_id, version) refs are excluded — a tombstoned
    case must not keep occupying its split bucket (or blocking legitimate
    reuse) after deletion.
    """
    path = catalog_stream_path(root)
    buckets: dict[str, set[str]] = {"dev": set(), "holdout": set(), "cross_project": set()}
    if not path.exists():
        return buckets
    tombstoned = _tombstoned_refs(path)
    for record in replay_events(path):
        event = record.event
        payload = event.get("payload") or {}
        if event.get("kind") == "GOLDEN_CASE_CONFIRMED":
            if (str(payload.get("case_id")), str(payload.get("version"))) in tombstoned:
                continue
            case = payload.get("case") or {}
            split = case.get("split")
            if split in buckets:
                buckets[split].add(case.get("case_id"))
    return buckets


def show(root: Path, *, case_id: str, version: str | None = None, audit: bool = True) -> dict:
    """Read a case (oracle text visible to the authorizing human).

Confirmed cases are the primary read; PENDING proposals are also readable so
the authorizing human can review the oracle content and derive the
oracle_reviewed_hash before confirming. Tombstoned cases are never readable
(deleted stays deleted). audit=True emits ORACLE_VIEWED with a unique key per
view — repeated reads stay auditable.
"""
    path = catalog_stream_path(root)
    if not path.exists():
        raise GoldenError("no golden cases yet")
    latest = None
    latest_kind = None
    for record in replay_events(path):
        event = record.event
        payload = event.get("payload") or {}
        if payload.get("case_id") != case_id:
            continue
        candidate_case = payload.get("case") or {}
        if version is not None and candidate_case.get("version") != version:
            continue
        # Newest event wins (version=None): a later pending proposal for a
        # newer version must be readable even when an older version is already
        # confirmed — show never silently prefers the old confirmation.
        if event.get("kind") == "GOLDEN_CASE_CONFIRMED":
            latest, latest_kind = candidate_case, "confirmed"
        elif event.get("kind") == "GOLDEN_CASE_IMPORTED":
            latest, latest_kind = candidate_case, "pending"
    if latest is None:
        raise GoldenError(f"case {case_id} has no proposal or confirmation")
    if _is_tombstoned(root, case_id, latest.get("version")):
        raise GoldenError(f"case {case_id} is tombstoned")
    if audit:
        append_event(
            catalog_stream_path(root),
            "ORACLE_VIEWED",
            {"case_id": case_id, "version": latest["version"], "status": latest_kind},
            idempotency_key=f"oracle-viewed:{case_id}:{latest['version']}:{uuid.uuid4().hex[:8]}",
            stream_id="catalog",
            run_id=case_id,
            visibility="private",
        )
    return latest


def tombstone(
    root: Path,
    *,
    case_id: str,
    version: str,
    authorization_ref: str,
    reason: str,
) -> dict:
    """Mark a golden case deleted (append-only; artifacts stay, discovery stops).

Any existing proposal (pending or confirmed) may be tombstoned — mis-proposed
PENDING cases need a withdrawal path too. A tombstone with an empty/unknown
version is refused (D2: it must not silently 'succeed'); a tombstoned case is
never readable again.
"""
    if not authorization_ref or not reason.strip():
        raise GoldenEntryRefused("tombstone requires authorization + reason")
    if not version:
        raise GoldenError("tombstone requires the case version")
    current = _persisted_case(root, case_id, version)
    # A tombstone needs at least an existing proposal; confirmed cases and
    # mis-proposed PENDING cases may both be withdrawn (deletion is
    # append-only either way — nothing is ever resurrected).
    if current is None:
        raise GoldenError(f"case {case_id}@{version} has no proposal — nothing to tombstone")
    refs = [json.loads(line) for line in (track_refs_root(root) / "refs.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()] if (track_refs_root(root) / "refs.jsonl").exists() else []
    for ref in refs:
        if ref.get("case_id") == case_id and ref.get("version") == version and not ref.get("broken"):
            raise GoldenEntryRefused(f"case {case_id}@{version} is referenced by immutable track {ref.get('track_id')} — re-verify the split before tombstoning (409 GOLDEN_REFERENCED)")
    append_event(
        catalog_stream_path(root),
        "GOLDEN_CASE_TOMBSTONED",
        {"case_id": case_id, "version": version, "reason": reason[:200]},
        idempotency_key=f"golden-tombstone:{case_id}:{version}",
        stream_id="catalog",
        run_id=case_id,
        visibility="private",
    )
    return {"case_id": case_id, "version": version, "tombstoned": True}


def record_track_ref(root: Path, *, track_id: str, case_id: str, version: str, split: str = "dev") -> None:
    """Tracks reference golden cases (back-link enabling GOLDEN_REFERENCED).

The split travels with the reference so the confirm-side TOCTOU guard can
refuse only DEV-track references of holdout cases (a holdout case entering
a holdout track is legitimate evaluation, not a leak).
"""
    path = track_refs_root(root) / "refs.jsonl"
    payload = {"track_id": track_id, "case_id": case_id, "version": version,
               "split": split, "broken": False}
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, sort_keys=True) + "\n")
