"""D02: Track (frozen controlled-benchmark cohort) + trials + regression gates.

A Track pins versions: case_refs carry {case_id, version, input_hash,
oracle_version}; rubric_hash/acceptance_hash/track_hash are canonical frozen
hashes; trial_policy (rules/budget/seed) is immutable. Trials record the
frozen config fingerprint (excludes task content), environment, observed
facts, and NEVER drop failed attempts (D-T04/05). A new core version must
pass regression against old cases: no oracle edits, no sample deletion.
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
from .golden import data_root

TRACK_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}\Z")
VERSION_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\Z")
TRIAL_STATUSES = {"completed", "failed", "timeout", "blocked", "absent", "cancelled", "crashed", "incomplete"}


class TrackError(RuntimeError):
    pass


class TrackConflict(TrackError):
    pass


class TrialError(RuntimeError):
    pass


def _canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _sha(value) -> str:
    return hashlib.sha256(_canonical(value).encode()).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def track_dir(root: Path, track_id: str, version: str) -> Path:
    if not TRACK_ID_RE.fullmatch(track_id):
        raise TrackError("track_id must be a simple lowercase name")
    if not VERSION_RE.fullmatch(version):
        raise TrackError("version must be a simple name")
    base = data_root(root) / "tracks" / track_id / version
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    return base


def create_track(
    root: Path,
    *,
    track_id: str,
    version: str,
    case_refs: list[dict],
    rubric: str,
    acceptance: str,
    trial_policy: dict,
    limits: dict | None = None,
    split: str = "dev",
) -> dict:
    """Freeze a Track; rubric/acceptance/case versions are pinned (immutable).

A dev Track may never reference holdout golden cases (D-T03).
"""
    existing_path = data_root(root) / "tracks" / track_id / version / "track.json"
    if existing_path.is_file():
        raise TrackConflict(f"track {track_id}@{version} already exists — versions are immutable")
    if not case_refs:
        raise TrackError("a track needs at least one case ref")
    if split not in {"dev", "holdout", "cross_project"}:
        raise TrackError("track split must be dev, holdout or cross_project")
    for ref in case_refs:
        for field in ("case_id", "version", "input_hash", "oracle_version"):
            if not ref.get(field):
                raise TrackError(f"case ref missing {field}")
    if split == "dev":
        # D-T03: holdout golden cases may never enter a dev Track.
        from .golden import load_confirmed_splits

        holdout_ids = load_confirmed_splits(root).get("holdout", set())
        leaking = sorted({ref["case_id"] for ref in case_refs if ref["case_id"] in holdout_ids})
        if leaking:
            raise TrackConflict(f"holdout cases may not enter a dev Track: {leaking}")
    track = {
        "track_id": track_id,
        "version": version,
        "split": split,
        "case_refs": case_refs,
        "rubric_hash": _sha(rubric),
        "acceptance_hash": _sha(acceptance),
        "trial_policy": trial_policy,
        "limits": limits or {},
        "track_hash": None,
        "created_at": _now(),
    }
    track["track_hash"] = _sha({k: v for k, v in track.items() if k not in {"track_hash", "created_at"}})

    path = track_dir(root, track_id, version) / "track.json"
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        json.dump(track, handle, indent=2, sort_keys=True, ensure_ascii=False)
        handle.write("\n")
        handle.flush()
        import os

        os.fsync(handle.fileno())
    tmp.chmod(0o600)
    tmp.replace(path)

    append_event(
        data_root(root) / "tracks-catalog.jsonl",
        "TRACK_CREATED",
        {"track_id": track_id, "version": version, "case_count": len(case_refs), "track_hash": track["track_hash"]},
        idempotency_key=f"track-created:{track_id}:{version}",
        stream_id="catalog",
        run_id=track_id,
        visibility="private",
    )
    # back-link golden cases (enables GOLDEN_REFERENCED refusal)
    import arena.benchmark.golden as golden

    for ref in case_refs:
        golden.record_track_ref(root, track_id=track_id, case_id=ref["case_id"], version=ref["version"], split=split)
    return track


def load_track(root: Path, track_id: str, version: str) -> dict:
    path = data_root(root) / "tracks" / track_id / version / "track.json"
    if not path.is_file():
        raise TrackError(f"track {track_id}@{version} not found")
    return json.loads(path.read_text(encoding="utf-8"))


def create_trial(
    root: Path,
    *,
    track_id: str,
    version: str,
    case_id: str,
    run_id: str | None = None,
    seed: int | None = None,
    environment: dict | None = None,
    observed_model: str | None = None,
    observed_cli_version: str | None = None,
    provider: str | None = None,
    effort: str | None = None,
    pack_ref: str | None = None,
    pack_hash: str | None = None,
    rubric_hash: str | None = None,
    oracle_version: str | None = None,
    permissions: dict | None = None,
    limits: dict | None = None,
    strategy_budget: dict | None = None,
    acceptance_hash: str | None = None,
    status: str = "incomplete",
    failures: list[dict] | None = None,
) -> dict:
    """Record a trial: frozen fingerprint + observed facts; failed attempts kept."""
    track = load_track(root, track_id, version)
    policy = track.get("trial_policy") or {}
    frozen_seed = policy.get("seed")
    seed_deviation = frozen_seed is not None and seed != frozen_seed
    # P0-9: the trial must belong to the track's frozen case list.
    if case_id not in {ref["case_id"] for ref in track["case_refs"]}:
        raise TrialError(f"case {case_id!r} is not part of track {track_id}@{version}")
    # frozen_comparable (reviewer P1-C): fingerprint drift against the track's
    # frozen refs (rubric/oracle) also marks the trial non-comparable.
    ref = next((r for r in track["case_refs"] if r["case_id"] == case_id), None)
    frozen_drift = bool(
        ref and (
            rubric_hash != track.get("rubric_hash")
            or oracle_version != ref.get("oracle_version")
        )
    )
    if status not in TRIAL_STATUSES:
        raise TrialError(f"status must be one of {sorted(TRIAL_STATUSES)}")
    trial = {
        "trial_id": f"trial-{uuid.uuid4().hex[:12]}",
        "track_id": track_id,
        "track_version": version,
        "case_id": case_id,
        "run_id": run_id,
        "seed": seed,
        "seed_deviation": seed_deviation,
        "environment": environment or {},
        "config_fingerprint": _config_fingerprint(
            observed_model=observed_model, observed_cli_version=observed_cli_version, provider=provider,
            effort=effort, pack_ref=pack_ref, pack_hash=pack_hash, rubric_hash=rubric_hash,
            oracle_version=oracle_version, permissions=permissions, environment=environment or {},
            limits=limits or {}, strategy_budget=strategy_budget or {},
            acceptance_hash=acceptance_hash or track.get("acceptance_hash"),
        ),
        "observed_model": observed_model,
        "observed_cli_version": observed_cli_version,
        "provider": provider,
        "effort": effort,
        "permissions": permissions or {},
        "pack_ref": pack_ref,
        "pack_hash": pack_hash,
        "rubric_hash": rubric_hash,
        "oracle_version": oracle_version,
        "frozen_comparable": (not seed_deviation and not frozen_drift),
        "status": status,
        "failures": failures or [],
        "recorded_at": _now(),
    }
    trials_dir = track_dir(root, track_id, version) / "trials"
    trials_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = trials_dir / f"{trial['trial_id']}.json"
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        json.dump(trial, handle, indent=2, sort_keys=True, ensure_ascii=False)
        handle.write("\n")
        handle.flush()
        import os

        os.fsync(handle.fileno())
    tmp.chmod(0o600)
    tmp.replace(path)

    append_event(
        data_root(root) / "tracks-catalog.jsonl",
        "TRIAL_CREATED",
        {"trial_id": trial["trial_id"], "track_id": track_id, "version": version, "case_id": case_id, "status": status},
        idempotency_key=f"trial-created:{trial['trial_id']}",
        stream_id="catalog",
        run_id=track_id,
        visibility="private",
    )
    if run_id:
        link_trial_run(root, track_id=track_id, version=version, trial=trial, run_id=run_id)
    return trial


def link_trial_run(root: Path, *, track_id: str, version: str, trial: dict, run_id: str) -> None:
    """TRIAL_LINKED in BOTH streams: run stream (back-link) and catalog (discovery).

    CR-009: run_id is a caller-supplied path segment; it is validated and the
    resolved run directory must stay inside <root>/runs.
    """
    from ..storage.catalog import validate_run_id

    validate_run_id(run_id)
    run_dir = (Path(root) / "runs" / run_id).resolve()
    if not run_dir.is_relative_to((Path(root) / "runs").resolve()):
        raise ValueError(f"run path escapes the runs root: {run_id!r}")
    append_event(
        data_root(root) / "tracks-catalog.jsonl",
        "TRIAL_LINKED",
        {"trial_id": trial["trial_id"], "run_id": run_id, "track_id": track_id, "case_id": trial["case_id"]},
        idempotency_key=f"trial:{trial['trial_id']}:{run_id}",
        stream_id="catalog",
        run_id=run_id,
        visibility="private",
    )
    # P0-6: the back-link ALSO lands in the RUN event stream (D-T09 recompute).
    run_events = run_dir / "events.jsonl"
    run_events.parent.mkdir(parents=True, exist_ok=True)
    append_event(
        run_events,
        "TRIAL_LINKED",
        {"trial_id": trial["trial_id"], "track_id": track_id, "case_id": trial["case_id"]},
        idempotency_key=f"trial:{trial['trial_id']}:{run_id}",
        stream_id=run_id,
        run_id=run_id,
        visibility="private",
    )
    run_manifest_path = run_dir / "manifest.json"
    if run_manifest_path.is_file():
        manifest = json.loads(run_manifest_path.read_text(encoding="utf-8"))
        manifest.setdefault("trial_ref", {"track_id": track_id, "version": version, "trial_id": trial["trial_id"]})
        tmp = run_manifest_path.with_name(run_manifest_path.name + ".tmp")
        with tmp.open("w", encoding="utf-8") as handle:
            json.dump(manifest, handle, indent=2, sort_keys=True, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            import os

            os.fsync(handle.fileno())
        tmp.chmod(0o600)
        tmp.replace(run_manifest_path)


def _config_fingerprint(
    *,
    observed_model: str | None,
    observed_cli_version: str | None,
    provider: str | None,
    effort: str | None,
    pack_ref: str | None,
    pack_hash: str | None,
    rubric_hash: str | None,
    oracle_version: str | None,
    permissions: dict | None,
    environment: dict | None = None,
    limits: dict | None = None,
    strategy_budget: dict | None = None,
    acceptance_hash: str | None = None,
) -> str:
    """Task-content-free fingerprint of the executed configuration (I-5)."""
    return _sha({
        "model": observed_model, "cli_version": observed_cli_version, "provider": provider,
        "effort": effort, "pack_ref": pack_ref, "pack_hash": pack_hash,
        "rubric_hash": rubric_hash, "oracle_version": oracle_version,
        "permissions": permissions or {}, "environment": environment or {},
        "limits": limits or {}, "strategy_budget": strategy_budget or {},
        "acceptance_hash": acceptance_hash,
    })


def regression_gate(
    root: Path,
    *,
    track_id: str,
    old_version: str,
    new_version: str,
) -> dict:
    """New core version must cover every old case; no oracle edits, no drops."""
    old_track = load_track(root, track_id, old_version)
    new_track = load_track(root, track_id, new_version)
    old_cases = {ref["case_id"]: ref for ref in old_track["case_refs"]}
    new_cases = {ref["case_id"]: ref for ref in new_track["case_refs"]}
    dropped = sorted(set(old_cases) - set(new_cases))
    if dropped:
        raise TrackConflict(f"regression refuses dropped cases: {dropped}")
    drifted = []
    for case_id, old_ref in old_cases.items():
        new_ref = new_cases.get(case_id)
        if new_ref and (new_ref["oracle_version"] != old_ref["oracle_version"] or new_ref["input_hash"] != old_ref["input_hash"]):
            drifted.append(case_id)
    if drifted:
        raise TrackConflict(f"regression refuses oracle/input drift on existing cases: {drifted}")
    # D-T05: trials must SURVIVE version bumps — failed trials are never dropped.
    # CR-027: build the version directory from the ACTUAL version string — the
    # old ``version_key.replace("old", ...)`` chain re-replaced any version
    # literal that itself contained "old"/"new". Counts are tracked PER
    # VERSION: the previous total-count check passed a case that had three
    # trials in the old version and none in the new one.
    paired: dict[str, dict[str, int]] = {}
    for actual_version in (old_version, new_version):
        trials_dir = data_root(root) / "tracks" / track_id / str(actual_version) / "trials"
        if not trials_dir.is_dir():
            continue
        for path in sorted(trials_dir.glob("*.json")):
            trial = json.loads(path.read_text(encoding="utf-8"))
            per_version = paired.setdefault(str(trial.get("case_id") or "?"), {})
            per_version[str(actual_version)] = per_version.get(str(actual_version), 0) + 1
    dropped_trials = []
    for case_id, counts in paired.items():
        if counts.get(str(old_version), 0) < 1 or counts.get(str(new_version), 0) < 1:
            dropped_trials.append(case_id)
    return {
        "track_id": track_id, "old_version": old_version, "new_version": new_version,
        "covered": len(old_cases), "dropped": dropped, "drifted": drifted,
        "trial_cases": len(paired), "dropped_trials": sorted(set(dropped_trials)),
        # CR-027: trials lost across the bump fail the gate, not just
        # dropped cases and oracle drift.
        "passed": not (dropped or drifted or dropped_trials),
    }
