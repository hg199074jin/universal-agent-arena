"""Phase R R11: unified aggregation core (single authority for CLI/Web/export).

Builds canonical fact rows from the authoritative sources (catalog + run
manifest events + frozen verdict/eligibility + usage + mappings + track
events) so CLI history, Web history/metrics and export_report never hand-fill
different inputs. Honest semantics:

- AWAITING_JUDGE is NOT business-complete (the business review is pending).
- Failed / missing / cancelled / timeout / crashed trials are NOT dropped —
  they appear with their real terminal status; unknown is never completed.
- Production and Controlled cohorts are mutually exclusive for one trial.
- TP = confirmed mappings whose point is IN the frozen oracle point set;
  FN = oracle - TP computed per COMPLETE evaluation only (pending never
  counts as FN or TP); unconfirmed mappings stay pending separately.
- S17: profiles are per candidate + real comparison key (config fingerprint,
  task family, race type, rule version, track version); ranking needs a
  COMPLETE comparison key AND enough complete evaluations — launches are not
  samples. Trend buckets add the ISO week and never mix a missing dimension.
- Cost unknown is never 0; denominators/sample sizes/coverage shown.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .metrics import (
    MIN_EVALUABLE_SAMPLES,
    METRIC_DEFINITION_VERSION,
    MappingInput,
    RANKABLE_STRATEGIES,
    attempt_denominators,
    unique_contribution,
    win_rate,
)

#: Run states that are a terminal failure, kept in the denominator.
FAILED_RUN_STATES = {"FAILED", "CANCELLED", "INTERRUPTED", "CRASHED", "CORRUPT"}
#: Trial statuses that count as a failed (not merely unfinished) sample.
FAILED_TRIAL_STATUSES = {"failed", "timeout", "blocked", "cancelled", "crashed"}
#: Worker statuses → the attempt-status vocabulary the denominator helper uses.
#: Anything not recognised stays "incomplete", never silently "completed".
ATTEMPT_STATE_MAP = {
    "SUCCESS": "completed", "COMPLETED": "completed",
    "FAILED": "failed", "TIMEOUT": "timeout", "BLOCKED": "blocked",
    "CANCELLED": "cancelled", "CRASHED": "crashed",
}


def load_catalog_facts(root: Path) -> list[dict]:
    """Canonical fact rows from the authoritative sources (S16).

    This used to index ``run["run_id"]`` on the strings ``discover_runs``
    returns, so it raised ``TypeError`` on the first registered run and was
    never called from any surface — the cohort split was a label on the output,
    not a filter on the facts.

    Facts come from the catalog + the run's own event stream, never from a
    stale ``manifest.state`` (R01 ``canonical_state``): a manifest left behind
    by a crash must not report a run as completed. Run terminal state is also
    NOT evaluation completeness — those are different questions and are
    reported separately.
    """
    from ..runtime.events import CorruptStream
    from ..runtime.lifecycle import canonical_state
    from ..storage.catalog import discover_runs

    runs_root = Path(root) / "runs"
    facts: list[dict] = []
    for run_id in discover_runs(runs_root):
        run_dir = runs_root / run_id
        manifest_path = run_dir / "manifest.json"
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            manifest = {}

        class _Run:  # minimal shape canonical_state needs
            pass

        probe = _Run()
        probe.run_dir = run_dir
        probe.manifest = manifest
        try:
            state = canonical_state(probe)
        except CorruptStream:
            # A corrupt chain is never silently reported as a normal state.
            state = "CORRUPT"
        usage = _run_usage(run_dir)
        trial_ref = manifest.get("trial_ref") or {}
        facts.append(
            {
                "run_id": run_id,
                "state": state,
                "business_complete": state in {"COMPLETED", "DELIVERED"},
                "workspace_type": manifest.get("workspace_type"),
                # The platform itself treats an absent strategy as its default
                # (freeze_verdict: manifest.get("strategy") or "race"), so this
                # is the same interpretation, not a new one.
                "strategy": manifest.get("strategy") or "race",
                "race_type": manifest.get("race_type"),
                "task_family": manifest.get("task_family"),
                "config_fingerprint": manifest.get("config_fingerprint"),
                "tombstoned": False,  # discover_runs already drops tombstoned runs
                "duration_seconds": usage.get("duration_seconds"),
                "cost_status": usage.get("cost_status"),
                "cost_usd": usage.get("cost_usd"),
                # S17: the real comparison/ranking dimensions, each one from an
                # authoritative artifact — null when the artifact does not exist,
                # never filled with a plausible default.
                "week": _completion_week(run_dir),
                "track_version": trial_ref.get("version"),
                "trial_id": trial_ref.get("trial_id"),
                "rule_version": _rule_version(run_dir),
                "blind_state": manifest.get("blind_state"),
                "workers": _worker_configs(manifest),
                "frozen_verdict": _frozen_verdict(run_dir),
                "blind_map": _blind_map(run_dir, manifest),
            }
        )
    return facts


def _worker_configs(manifest: dict) -> dict[str, dict]:
    """Per-candidate OBSERVED configuration from the run's own worker entries.

    This is the only production-side source of a real agent configuration: the
    model/provider the CLI exposed, what was requested, and the CLI version the
    worker reported (plus its own runtime facts: status, eligibility, elapsed
    time, tokens). A field the CLI did not expose stays null together with its
    ``model_source`` — an unexposed model is UNKNOWN, never silently equal to
    another unexposed one.
    """
    configs: dict[str, dict] = {}
    for name, worker in (manifest.get("workers") or {}).items():
        if not isinstance(worker, dict):
            continue
        evidence = worker.get("model_evidence") or {}
        observed = evidence.get("observed") or {}
        requested = evidence.get("requested") or {}
        capability = worker.get("capability") or {}
        eligibility = worker.get("eligibility") or {}
        configs[str(name)] = {
            "status": worker.get("status"),
            "eligible": bool(worker.get("eligible")),
            "ineligible_reasons": list(eligibility.get("reasons") or []),
            "elapsed_seconds": worker.get("elapsed_seconds"),
            "tokens": (worker.get("usage") or {}).get("total_tokens"),
            "observed_model": observed.get("model"),
            "observed_provider": observed.get("provider"),
            "model_source": observed.get("source") or observed.get("reason") or "unknown",
            "requested_model": requested.get("model"),
            "requested_effort": requested.get("effort"),
            "cli_version": capability.get("version"),
        }
    return configs


def _derived_config_fingerprint(config: dict | None) -> str | None:
    """A production agent's observed config identity (S17).

    Only built from what the run actually recorded. With neither an exposed
    model nor a CLI version there is nothing to compare, so the fingerprint is
    null and the profile is marked not comparable instead of being ranked on a
    guess.
    """
    if not config:
        return None
    if not config.get("observed_model") and not config.get("cli_version"):
        return None
    identity = {
        key: config.get(key)
        for key in (
            "observed_model", "observed_provider", "requested_model",
            "requested_effort", "cli_version",
        )
    }
    canonical = json.dumps(identity, sort_keys=True, separators=(",", ":"))
    return "cfg" + hashlib.sha256(canonical.encode()).hexdigest()[:16]


def _completion_week(run_dir: Path) -> str | None:
    """ISO week of the run's last authoritative event — its completion week.

    Read from the event stream (the truth), never from a manifest timestamp.
    The envelope field is ``occurred_at``; ``ts`` is accepted for older streams.
    An event without either is ignored instead of being dated "now", which
    would move old samples into this week.
    """
    from ..runtime.events import CorruptStream, replay

    try:
        records = list(replay(Path(run_dir) / "events.jsonl"))
    except (CorruptStream, OSError):
        return None
    stamps = [
        record.event.get("occurred_at") or record.event.get("ts")
        for record in records
        if record.event.get("occurred_at") or record.event.get("ts")
    ]
    if not stamps:
        return None
    latest = max(stamps, key=lambda stamp: str(stamp))
    return _iso_week(latest)


def _iso_week(stamp: Any) -> str | None:
    moment: datetime | None = None
    if isinstance(stamp, (int, float)) and not isinstance(stamp, bool):
        try:
            moment = datetime.fromtimestamp(float(stamp), tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    elif isinstance(stamp, str):
        try:
            moment = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        except ValueError:
            return None
    if moment is None:
        return None
    year, week, _ = moment.isocalendar()
    return f"{year}-W{week:02d}"


def _rule_version(run_dir: Path) -> str | None:
    """The frozen review-rule version this run was scored under, when one exists.

    A Review/Debate run freezes ``review/baseline/baseline.json`` carrying the
    baseline rule version. A plain race persists no scoring-rule version at all,
    so it reports null — a fabricated default would make unlike rules look
    comparable.
    """
    path = Path(run_dir) / "review" / "baseline" / "baseline.json"
    try:
        baseline = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    version = baseline.get("rule_version") if isinstance(baseline, dict) else None
    return str(version) if version else None


def _frozen_verdict(run_dir: Path) -> dict | None:
    """The FROZEN scorecard, verified against its freeze hash (S17).

    A scorecard that no longer matches ``freeze.json.scorecard_sha256`` is not
    truth — a hand-edited winner must not move a leaderboard. ``ranking_allowed``
    is the quorum's own gate (the same one delivery uses), so a partial quorum
    never becomes a formal ranking.
    """
    judge = Path(run_dir) / "judge"
    scorecard_path = judge / "scorecard.json"
    freeze_path = judge / "freeze.json"
    if not (scorecard_path.is_file() and freeze_path.is_file()):
        return None
    try:
        scorecard = json.loads(scorecard_path.read_text(encoding="utf-8"))
        freeze = json.loads(freeze_path.read_text(encoding="utf-8"))
        digest = hashlib.sha256(scorecard_path.read_bytes()).hexdigest()
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(scorecard, dict) or not isinstance(freeze, dict):
        return None
    if freeze.get("scorecard_sha256") != digest:
        return {"verified": False}
    quorum = scorecard.get("quorum") or {}
    return {
        "verified": True,
        "winner_slot": scorecard.get("winner_slot") or scorecard.get("winner"),
        "scores": scorecard.get("scores") or {},
        "ranking_allowed": bool(quorum.get("ranking_allowed")),
        "partial_quorum": bool(quorum.get("partial_quorum")),
    }


def _blind_map(run_dir: Path, manifest: dict) -> dict[str, str] | None:
    """Slot → candidate, ONLY after identities were revealed.

    Before reveal the map is sealed; reading it for statistics would extract
    attribution the operator was not yet allowed to see.
    """
    if str(manifest.get("blind_state") or "").upper() != "REVEALED":
        return None
    try:
        mapping = json.loads((Path(run_dir) / "blind-map.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(mapping, dict):
        return None
    return {str(slot): str(name) for slot, name in mapping.items()}


def _run_usage(run_dir: Path) -> dict:
    """Aggregate one run's usage records honestly.

    ``cost_status`` is only "actual" when every record is actual; otherwise the
    cost is unknown (null) and the status says which — an unknown cost is never
    reported as 0.
    """
    path = Path(run_dir) / "usage.jsonl"
    if not path.exists():
        return {"duration_seconds": None, "cost_status": "unknown", "cost_usd": None}
    total_duration = 0.0
    saw_duration = False
    statuses: set[str] = set()
    cost_total = 0.0
    cost_complete = True
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {"duration_seconds": None, "cost_status": "unknown", "cost_usd": None}
    for line in lines:
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        duration = record.get("duration_seconds")
        if isinstance(duration, (int, float)) and not isinstance(duration, bool):
            total_duration += float(duration)
            saw_duration = True
        status = str(record.get("cost_status") or "unknown")
        statuses.add(status)
        actual = record.get("cost_actual_usd")
        if isinstance(actual, (int, float)) and not isinstance(actual, bool):
            cost_total += float(actual)
        else:
            cost_complete = False
    if not statuses:
        return {"duration_seconds": None, "cost_status": "unknown", "cost_usd": None}
    if statuses == {"actual"} and cost_complete:
        cost_status, cost_usd = "actual", cost_total
    elif "actual" in statuses or "estimated" in statuses:
        # Partly known: report the status honestly and never a fabricated total.
        cost_status, cost_usd = "partial", None
    else:
        cost_status, cost_usd = "unknown", None
    return {
        "duration_seconds": total_duration if saw_duration else None,
        "cost_status": cost_status,
        "cost_usd": cost_usd,
    }


def load_mappings(root: Path) -> list[dict]:
    """Active (append-only) mapping projections from the persistent store."""
    from .mappings import list_mappings

    return list_mappings(Path(root))


def resolve_oracle_points(root: Path) -> list[str]:
    """Frozen oracle point set derived from confirmed golden cases (the SINGLE
    resolution used by both CLI history and Web /history/metrics — R11 C3).

    N4 (round-3 review): a MISSING stream honestly means "no oracle" ([]), but
    a CORRUPT stream must never be silently mistaken for it — that would
    quietly disable false-positive accounting. CorruptStream propagates.
    """
    from ..runtime.events import CorruptStream
    from .golden import confirmed_oracle_points

    try:
        return confirmed_oracle_points(Path(root))
    except CorruptStream:
        raise
    except Exception:
        return []


def _active_mappings(root: Path) -> list[dict]:
    """Active projection: one row per mapping_id, taking its LATEST status.

    The stream is append-only; an older payload for the same id must never
    resurface as a second fact.
    """
    latest: dict[str, dict] = {}
    for mapping in load_mappings(root):
        latest[mapping["mapping_id"]] = mapping
    return list(latest.values())


UNIT_KEY_FIELDS = (
    "cohort",
    "track_id",
    "track_version",
    "trial_id",
    "arm",
    "case_id",
    "case_version",
    "oracle_version",
    "run_id",
    "attempt_id",
    "candidate_id",
    "rule_hash",
)


def _unit_key(mapping: dict) -> tuple[str, ...]:
    """The evaluation unit a mapping belongs to (S15 / F-R08).

    An evaluation is per (track, trial, run, attempt, candidate, oracle
    version) — NOT global and not per trial alone. Two trials that both found
    the same oracle point are two independent samples; merging them silently
    halves the denominator and inflates nothing but the reader's confidence.
    Two production RUNS are the same case: production has no trial, so without
    the run in the key every production run collapsed into one unit — one run's
    completion was satisfied by ANOTHER run's confirmed mapping (reproduced),
    and two declared completions overwrote each other in the projection.
    """
    return (
        _cohort_of_mapping(mapping),
        str(mapping.get("track_ref") or ""),
        str(mapping.get("track_version") or ""),
        str(mapping.get("trial") or ""),
        str(mapping.get("arm") or ""),
        str(mapping.get("case_id") or ""),
        str(mapping.get("case_version") or ""),
        str(mapping.get("oracle_version") or ""),
        str(mapping.get("run_id") or ""),
        str(mapping.get("attempt_id") or ""),
        str(mapping.get("candidate") or ""),
        str(mapping.get("rule_hash") or ""),
    )


def _evaluate_unit(
    key: tuple[str, ...],
    rows: list[dict],
    oracle: set[str],
    *,
    has_oracle: bool,
    completion: dict | None,
    invalidated: set[str] | None = None,
) -> dict:
    """Score ONE evaluation unit with honest denominators.

    ``complete`` comes from an EXPLICIT completion record, never from what the
    mappings happen to show (11 §1: "complete 只能由明确的完成动作产生"). Two
    failures came from inferring it:

    * a fully reviewed evaluation that found NOTHING left no mapping to observe,
      so the unit looked unreviewed and recall could never be 0;
    * a unit that happened to adjudicate every oracle point looked complete even
      though the reviewer had not finished with the claims.

    Without a completion the unit reports coverage and pending work, never FN
    or recall: "oracle 10 点、只人工确认 2 个" must read as null, not 20%.

    ``invalidated`` are points whose golden case was tombstoned after the fact.
    05 §1 says frozen historical evidence is kept but EXCLUDED from current
    active statistics or marked invalid. Without this the point leaves the
    active oracle and every confirmed mapping on it silently became a FALSE
    POSITIVE — a retraction punished the candidate that did the work.
    """
    invalidated = set(invalidated or ())
    confirmed_all = {r["point_id"] for r in rows if r.get("status") == "confirmed" and r.get("point_id")}
    rejected_all = {r["point_id"] for r in rows if r.get("status") == "rejected" and r.get("point_id")}
    confirmed = confirmed_all - invalidated
    rejected = rejected_all - invalidated
    adjudicated = confirmed | rejected
    # A completed evaluation carries the oracle it was completed against. Using
    # the caller's oracle instead would score FN against points the reviewer
    # never saw (and could report a "complete" unit with an inflated FN), so
    # the recorded denominator wins whenever there is a completion.
    completion_present = isinstance(completion, dict) and isinstance(
        completion.get("oracle_points"), list
    )
    completion_oracle_all = {
        str(point) for point in (completion or {}).get("oracle_points") or []
    }
    completion_oracle = completion_oracle_all - invalidated
    # RC10: a completion ALWAYS carries its own denominator. An explicitly
    # empty oracle (`oracle_points: []`, confirmed by a human) is 0 truth and a
    # real completed evaluation; it must not fall back to the caller's oracle,
    # which would charge FN for points nobody reviewed. A run with NO completion
    # and no oracle is "not available" — never the same thing as empty.
    if completion_present:
        scoring_oracle = completion_oracle
        oracle_source = "completion"
        oracle_state = "confirmed_empty" if not scoring_oracle else "oracle"
    else:
        scoring_oracle = oracle - invalidated
        oracle_source = "frozen" if scoring_oracle else "none"
        oracle_state = "oracle" if scoring_oracle else "not_available"
    has_oracle = bool(scoring_oracle)
    tp_points = confirmed & scoring_oracle if has_oracle else set()
    # FP counts frozen FALSE-CLAIM units only. A rejected mapping is an
    # adjudication that the claim does not match the point — it may be a
    # matching error, not a false claim, so it is not automatically a FP.
    false_claims = {
        r["false_claim_id"]
        for r in rows
        if r.get("status") == "confirmed" and r.get("false_claim_id")
    }
    outside_confirmed = (confirmed - scoring_oracle) if has_oracle else set()
    fp = len(false_claims | outside_confirmed)
    pending_points = len(scoring_oracle - adjudicated) if has_oracle else 0
    complete = bool(completion_present)
    if complete:
        status = "ok"
    elif oracle_state == "not_available":
        status = "not_available"
    elif adjudicated or rows:
        status = "incomplete"
    else:
        status = "no_verdicts"
    fn = (len(scoring_oracle) - len(tp_points)) if complete else None
    recall = (len(tp_points) / (len(tp_points) + fn)) if (complete and (len(tp_points) + fn)) else None
    # RC10: formal precision/recall exist only for a COMPLETE evaluation. An
    # incomplete review may still show its reviewed-subset numbers, but they are
    # labelled and never presented as the unit's quality.
    precision = (len(tp_points) / (len(tp_points) + fp)) if (complete and (len(tp_points) + fp)) else None
    reviewed_precision = (
        len(tp_points) / (len(tp_points) + fp)
    ) if (len(tp_points) + fp) else None
    (
        cohort, track_ref, track_version, trial, arm, case_id, case_version,
        oracle_version, run_id, attempt_id, candidate, rule_hash,
    ) = key
    return {
        "evaluation_key": {
            "cohort": cohort,
            "track_id": track_ref,
            "track_version": track_version,
            "trial_id": trial,
            "arm": arm,
            "case_id": case_id,
            "case_version": case_version,
            "oracle_version": oracle_version,
            "run_id": run_id,
            "attempt_id": attempt_id,
            "candidate_id": candidate,
            "rule_hash": rule_hash,
        },
        "cohort": cohort,
        "track_ref": track_ref,
        "track_version": track_version,
        "trial": trial,
        "arm": arm,
        "rule_hash": rule_hash,
        "run_id": run_id,
        "attempt_id": attempt_id,
        "candidate": candidate,
        "oracle_version": oracle_version,
        "case_id": case_id,
        "case_version": case_version,
        "status": status,
        "complete": complete,
        "oracle_state": oracle_state,
        "completion_actor": (completion or {}).get("completion_actor"),
        "completion_channel": (completion or {}).get("completion_channel"),
        "synthetic": bool((completion or {}).get("synthetic")),
        "oracle_source": oracle_source,
        "tp": len(tp_points),
        "fp": fp,
        "fn": fn,
        "precision": precision,
        "recall": recall,
        "reviewed_subset": {
            "label": "reviewed_subset_not_formal",
            "tp": len(tp_points),
            "fp": fp,
            "precision": reviewed_precision,
        },
        "oracle_points": len(scoring_oracle),
        "adjudicated_points": len(adjudicated & scoring_oracle) if has_oracle else len(adjudicated),
        "pending_points": pending_points,
        "confirmed_points": sorted(confirmed),
        "rejected_points": sorted(rejected),
        "false_claims": sorted(false_claims),
        # A tombstoned point is neither truth nor a false claim: it is reported
        # as invalid so the exclusion is visible instead of silently dropped.
        "invalidated_points": sorted(
            (confirmed_all | rejected_all | completion_oracle_all) & invalidated
        ),
        "mappings": len(rows),
    }


def _completions_by_unit(root: Path) -> dict[tuple[str, ...], dict]:
    """Explicit completions keyed by evaluation unit (S15 / 11 §1).

    The key is the WHOLE evaluation identity, exactly as ``_unit_key`` builds it
    from a mapping. A shorter key made two production runs share one completion
    slot, so the later completion silently replaced the earlier one.
    """
    from .mappings import list_completed_evaluations

    by_unit: dict[tuple[str, ...], dict] = {}
    for payload in list_completed_evaluations(Path(root)):
        key = payload.get("evaluation_key") or {}
        unit = tuple(str(key.get(name) or "") for name in UNIT_KEY_FIELDS)
        by_unit[unit] = payload
    return by_unit


def evaluate_units(
    root: Path,
    *,
    oracle_points: list[str] | None = None,
    cohort: str | None = None,
    scope: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Every evaluation unit, scored independently (S15 / F-R08).

    A completed evaluation with no mappings at all is still a unit: "完整评估
    无发现" must report FN=all / recall 0, which is impossible if the unit only
    exists when some mapping happens to exist.

    ``cohort``/``scope`` filter the units themselves (S16) — not the output
    label — so a caller asking for one cohort never receives the other's work.
    """
    root = Path(root)
    if oracle_points is None:
        oracle_points = resolve_oracle_points(root)
    oracle = set(oracle_points)
    has_oracle = bool(oracle)
    invalidated = _invalidated_points(root, oracle)
    completions = _completions_by_unit(root)
    scope_set = {str(item) for item in scope} if scope is not None else None
    grouped: dict[tuple[str, ...], list[dict]] = {}
    for mapping in _active_mappings(root):
        if cohort is not None and _cohort_of_mapping(mapping) != cohort:
            continue
        if scope_set is not None and not (
            str(mapping.get("run_id") or "") in scope_set
            or str(mapping.get("trial") or "") in scope_set
            or str(mapping.get("track_ref") or "") in scope_set
        ):
            continue
        grouped.setdefault(_unit_key(mapping), []).append(mapping)
    # A completion names the unit even when nothing was found.
    for unit, payload in completions.items():
        if cohort is not None and _cohort_of_completion(payload) != cohort:
            continue
        # scope authorizes run / trial / track ids; the unit carries all three,
        # so a scoped production session still sees its OWN completions (keying
        # only on track/trial dropped a run-only completion entirely).
        unit_fields = dict(zip(UNIT_KEY_FIELDS, unit))
        if scope_set is not None and not (
            unit_fields["run_id"] in scope_set
            or unit_fields["trial_id"] in scope_set
            or unit_fields["track_id"] in scope_set
        ):
            continue
        grouped.setdefault(unit, [])
    units = [
        _evaluate_unit(
            key, rows, oracle, has_oracle=has_oracle,
            completion=completions.get(key), invalidated=invalidated,
        )
        for key, rows in grouped.items()
    ]
    units.sort(
        key=lambda unit: (
            unit["track_ref"], unit["trial"], unit["run_id"],
            unit["attempt_id"] or "", unit["candidate"], unit["oracle_version"],
        )
    )
    return units


def _invalidated_points(root: Path, active_oracle: set[str]) -> set[str]:
    """Points whose frozen history exists but which left the ACTIVE oracle.

    A tombstoned golden case keeps its frozen history (05 §1: "保留冻结历史证据
    但排除当前 active 统计或标失效"). The difference between the historical and
    the active oracle is exactly the set that must be excluded from scoring —
    otherwise a retraction silently turns a candidate's correct work into a
    false positive.
    """
    from ..runtime.events import CorruptStream
    from .golden import confirmed_oracle_points

    try:
        historical = set(confirmed_oracle_points(Path(root), include_tombstoned=True))
    except CorruptStream:
        raise
    return historical - set(active_oracle)


def load_trial_records(root: Path) -> dict[str, dict]:
    """Immutable track trial records, keyed by trial id (S17).

    A trial freezes its config fingerprint, track version, case and observed
    model/CLI. That record — not a re-derivation from a manifest — is the
    controlled cohort's comparison identity, so trends and profiles of two
    trials are only merged when the frozen records agree.
    """
    base = Path(root) / "benchmark" / "tracks"
    records: dict[str, dict] = {}
    for path in sorted(base.glob("*/*/trials/*.json")):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(record, dict) and record.get("trial_id"):
            records[str(record["trial_id"])] = record
    return records


def _golden_case_families(root: Path) -> dict[str, str]:
    """task_family from the frozen golden cases (the case defines its family)."""
    from ..runtime.events import CorruptStream, replay
    from .golden import catalog_stream_path

    path = catalog_stream_path(Path(root))
    if not path.exists():
        return {}
    families: dict[str, str] = {}
    try:
        records = list(replay(path))
    except CorruptStream:
        raise
    for record in records:
        payload = record.event.get("payload") or {}
        case = payload.get("case") or {}
        case_id = payload.get("case_id") or case.get("case_id")
        family = case.get("task_family") or payload.get("task_family")
        if case_id and family:
            families[str(case_id)] = str(family)
    return families


def _case_of_unit(unit: dict, trial: dict | None) -> str:
    """The case a unit evaluates: the completion's key, else the trial's case."""
    case_id = str(unit.get("case_id") or "")
    if case_id:
        return case_id
    return str((trial or {}).get("case_id") or "")


def _run_comparison(
    fact: dict | None, *, trial: dict | None, worker: dict | None, families: dict[str, str],
) -> dict:
    """The comparison key one RUN supports, before any unit is considered.

    Same derivation for a run and for its evaluation units, so an attempt and
    the evaluation it produced can never land in two different groups.
    """
    case_id = str((trial or {}).get("case_id") or "")
    return {
        "config_fingerprint": (trial or {}).get("config_fingerprint")
        or _derived_config_fingerprint(worker),
        "task_family": families.get(case_id) or (fact or {}).get("task_family"),
        "race_type": (fact or {}).get("race_type"),
        "rule_version": (fact or {}).get("rule_version"),
        "track_version": (trial or {}).get("track_version")
        or (fact or {}).get("track_version"),
        "workspace_type": (fact or {}).get("workspace_type"),
        "strategy": (fact or {}).get("strategy"),
    }


def _comparison_key(
    unit: dict,
    *,
    trial: dict | None,
    fact: dict | None,
    worker: dict | None,
    families: dict[str, str],
) -> dict:
    """The real comparability key of one sample (S17 / 05 §3).

    Every dimension comes from a frozen artifact. A dimension with no artifact
    is null and listed in ``missing_dimensions`` — it is never defaulted, and a
    profile whose key is incomplete is never ranked.
    """
    comparison = _run_comparison(fact, trial=trial, worker=worker, families=families)
    case_id = _case_of_unit(unit, trial)
    if case_id and families.get(case_id):
        comparison["task_family"] = families[case_id]
    return comparison


COMPARISON_DIMENSIONS = (
    "config_fingerprint", "task_family", "race_type", "rule_version",
    "track_version", "workspace_type", "strategy",
)
#: A bucket without one of these cannot claim comparability at all. The version
#: dimensions are absent for whole populations (a race records no review rule, a
#: production run has no track), so they are carried as an explicit unknown
#: instead of erasing every trend.
TREND_BLOCKING_DIMENSIONS = (
    "config_fingerprint", "task_family", "race_type", "workspace_type", "strategy",
)


def _comparison_signature(comparison: dict) -> str:
    canonical = json.dumps(comparison, sort_keys=True, separators=(",", ":"))
    return "ck" + hashlib.sha256(canonical.encode()).hexdigest()[:16]


def _missing_dimensions(comparison: dict, extra: tuple[str, ...] = ()) -> list[str]:
    missing = [
        name for name in COMPARISON_DIMENSIONS
        if not str(comparison.get(name) or "").strip()
    ]
    for name in extra:
        if not str(comparison.get(name) or "").strip():
            missing.append(name)
    return missing


def _unit_week(unit: dict, fact: dict | None, trial: dict | None) -> str | None:
    week = (fact or {}).get("week")
    if week:
        return str(week)
    return _iso_week((trial or {}).get("recorded_at"))


def _outcome_for_candidate(
    candidate: str, fact: dict | None
) -> tuple[str | None, str]:
    """Formal win/loss/tie for one candidate in one run, or (None, reason).

    Reads the FROZEN scorecard (hash-verified) and attributes the winner through
    the blind map — only after reveal. Fixed tie rule: a candidate whose score
    equals the winning score is a tie, not a win; the winner field alone decides
    a win. A run whose quorum did not allow ranking produces no outcome at all.
    """
    verdict = (fact or {}).get("frozen_verdict") or {}
    if not verdict:
        return None, "no_frozen_verdict"
    if not verdict.get("verified"):
        return None, "scorecard_hash_mismatch"
    if not verdict.get("ranking_allowed"):
        return None, "quorum_not_rankable"
    strategy = str((fact or {}).get("strategy") or "race")
    if strategy not in RANKABLE_STRATEGIES:
        return None, "strategy_not_rankable"
    blind_map = (fact or {}).get("blind_map") or {}
    winner_slot = verdict.get("winner_slot")
    if not winner_slot or winner_slot not in blind_map:
        return None, "winner_not_attributable"
    my_slot = next(
        (slot for slot, name in blind_map.items() if name == candidate), None
    )
    if my_slot is None:
        return None, "candidate_not_in_race"
    if candidate == blind_map[winner_slot]:
        return "win", "winner"
    scores = verdict.get("scores") or {}
    if scores.get(my_slot) is not None and scores.get(my_slot) == scores.get(winner_slot):
        return "tie", "equal_top_score"
    return "loss", "ranked_below_winner"


def _cohort_of_mapping(mapping: dict) -> str:
    """Which cohort one mapping belongs to (S16).

    Production and Controlled are mutually exclusive: a controlled trial is
    identified by its track, a production run by its run_id with no track.
    A controlled trial executes IN a run, so carrying both ids stays controlled
    (the run is where it ran, never evidence of a production sample). A record
    with neither is reported as "unknown" rather than being folded into
    whichever cohort the caller asked for.
    """
    explicit = str(mapping.get("cohort") or "").strip()
    if explicit in {"production", "track"}:
        return explicit
    has_track = bool(str(mapping.get("track_ref") or "").strip())
    has_run = bool(str(mapping.get("run_id") or "").strip())
    if has_track and not has_run:
        return "track"
    if has_track and has_run:
        # A trial linked to a run is still a CONTROLLED sample — the run is
        # where it executed. It must not be counted as ordinary production.
        return "track"
    if has_run:
        return "production"
    return "unknown"


def _cohort_of_completion(payload: dict) -> str:
    key = payload.get("evaluation_key") or {}
    cohort = str(key.get("cohort") or "").strip()
    return cohort if cohort in {"production", "track"} else "unknown"


def _empty_comparison() -> dict:
    return {name: None for name in COMPARISON_DIMENSIONS}


def _profile_inputs(units: list[dict], candidate: str) -> list[MappingInput]:
    inputs: list[MappingInput] = []
    for unit in units:
        for point in unit["confirmed_points"]:
            inputs.append(MappingInput(candidate=candidate, point_id=point, human_status="confirmed"))
        for point in unit["rejected_points"]:
            inputs.append(MappingInput(candidate=candidate, point_id=point, human_status="rejected"))
    return inputs


def build_profiles(
    units: list[dict],
    *,
    facts_by_run: dict[str, dict],
    trials: dict[str, dict],
    families: dict[str, str],
) -> list[dict]:
    """Per (candidate, comparison key) capability profile from real facts (S17).

    Every number is a sum over the same evaluation units the cohort numbers use
    — no second computation. Quality metrics come only from what was actually
    adjudicated; ``evaluable_samples`` counts COMPLETE evaluations, so a run that
    merely started (or was launched 30 times) is never a sample. Runtime facts
    (duration, tokens, attempt status) come from the run's own worker entries and
    the cost is reported at RUN level with its unknown ratio — a per-agent cost
    is not recorded anywhere, so none is invented.
    """
    groups: dict[tuple[str, str], dict] = {}

    def _group_for(candidate: str, comparison: dict) -> dict:
        signature = _comparison_signature(comparison)
        return groups.setdefault(
            (candidate, signature),
            {
                "agent": candidate,
                "comparison": comparison,
                "units": [],
                "runs": set(),
                "outcomes": [],
                "outcome_reasons": [],
            },
        )

    # First pass: EVERY run the candidate actually attempted, grouped by the
    # comparison key that run itself supports. Attempt/success/failure/duration
    # rates must cover all attempts — dropping the runs without a mapping would
    # hide exactly the failures the profile is supposed to show. The case a run
    # evaluated is known from its completion (production has no trial record),
    # so the run and its unit share one group.
    unit_cases = {
        (unit["run_id"], unit["candidate"]): unit.get("case_id")
        for unit in units
        if unit.get("case_id")
    }
    for run_id, fact in facts_by_run.items():
        for candidate, worker in (fact.get("workers") or {}).items():
            trial = trials.get(fact.get("trial_id")) if fact.get("trial_id") else None
            stub = {
                "case_id": unit_cases.get((run_id, str(candidate))) or "",
                "trial": fact.get("trial_id") or "",
            }
            comparison = _comparison_key(
                stub, trial=trial, fact=fact, worker=worker, families=families,
            )
            group = _group_for(str(candidate), comparison)
            group["runs"].add(run_id)
            outcome, reason = _outcome_for_candidate(str(candidate), fact)
            if outcome is not None:
                group["outcomes"].append({"outcome": outcome})
            else:
                group["outcome_reasons"].append(reason)

    # Second pass: the evaluation units, joined to the same key. A unit adds
    # quality numbers; its run was already counted above (a set, never twice).
    for unit in units:
        candidate = str(unit.get("candidate") or "")
        if not candidate:
            continue
        fact = facts_by_run.get(unit["run_id"])
        trial = trials.get(unit["trial"]) if unit["trial"] else None
        worker = ((fact or {}).get("workers") or {}).get(candidate)
        comparison = _comparison_key(
            unit, trial=trial, fact=fact, worker=worker, families=families,
        )
        group = _group_for(candidate, comparison)
        group["units"].append(unit)
        if fact is not None:
            group["runs"].add(fact["run_id"])
        if not group["outcomes"]:
            outcome, reason = _outcome_for_candidate(candidate, fact)
            if outcome is not None:
                group["outcomes"].append({"outcome": outcome})
            else:
                group["outcome_reasons"].append(reason)

    # Unique contribution is a COHORT-level notion (a point is unique only when
    # no other candidate confirmed it), so it is computed once over every
    # candidate's units and attached per agent.
    all_inputs: list[MappingInput] = []
    for group in groups.values():
        all_inputs.extend(_profile_inputs(group["units"], group["agent"]))
    cohort_contribution = unique_contribution(all_inputs)
    cohort_unique = {
        row["candidate"]: row for row in cohort_contribution["rows"]
    }
    cohort_total = cohort_contribution["total_verified_points"]

    profiles = [
        _profile_row(
            group,
            facts_by_run=facts_by_run,
            trials=trials,
            unique=cohort_unique.get(group["agent"]),
            cohort_total=cohort_total,
        )
        for group in groups.values()
    ]
    profiles.sort(key=lambda row: (
        row["comparison_signature"], row["agent"],
    ))
    return profiles


def _profile_row(
    group: dict,
    *,
    facts_by_run: dict[str, dict],
    trials: dict[str, dict],
    unique: dict | None,
    cohort_total: int,
) -> dict:
    units = group["units"]
    complete = [unit for unit in units if unit["complete"]]
    all_complete = bool(units) and len(complete) == len(units)
    tp = sum(unit["tp"] for unit in units)
    fp = sum(unit["fp"] for unit in units)
    fn = sum(unit["fn"] for unit in complete) if all_complete else None
    precision = (tp / (tp + fp)) if (all_complete and (tp + fp)) else None
    recall = (tp / (tp + fn)) if (all_complete and (tp + (fn or 0))) else None
    reviewed_precision = (tp / (tp + fp)) if (tp + fp) else None

    run_ids = sorted(group["runs"])
    run_facts = [facts_by_run[run_id] for run_id in run_ids]
    workers = [
        (fact.get("workers") or {}).get(group["agent"])
        for fact in run_facts
        if (fact.get("workers") or {}).get(group["agent"])
    ]
    durations = [
        float(worker["elapsed_seconds"])
        for worker in workers
        if isinstance(worker.get("elapsed_seconds"), (int, float))
        and not isinstance(worker.get("elapsed_seconds"), bool)
    ]
    tokens = [
        int(worker["tokens"])
        for worker in workers
        if isinstance(worker.get("tokens"), int) and not isinstance(worker.get("tokens"), bool)
    ]
    statuses = [str(worker.get("status") or "") for worker in workers]
    failed_attempts = sum(
        1 for status in statuses if status in {"FAILED", "TIMEOUT", "BLOCKED", "CANCELLED", "CRASHED"}
    )
    cost_rows = [fact.get("cost_status") or "unknown" for fact in run_facts]
    if not cost_rows:
        cost_status, cost_usd = "unknown", None
    elif all(status == "actual" for status in cost_rows):
        cost_status = "actual"
        cost_usd = sum(float(fact.get("cost_usd") or 0.0) for fact in run_facts)
    elif any(status in {"actual", "estimated", "partial"} for status in cost_rows):
        cost_status, cost_usd = "partial", None
    else:
        cost_status, cost_usd = "unknown", None

    comparison = group["comparison"]
    missing = _missing_dimensions(comparison)
    strategy = str(comparison.get("strategy") or "")
    race_type = str(comparison.get("race_type") or "")
    formal = win_rate(
        strategy=strategy,
        race_type=race_type,
        rankable=any(
            (fact.get("frozen_verdict") or {}).get("ranking_allowed")
            for fact in run_facts
        ),
        outcomes=[
            {"decided": True, "outcome": outcome["outcome"], "race_type": race_type,
             "rule": comparison.get("rule_version")}
            for outcome in group["outcomes"]
        ],
        rule=comparison.get("rule_version"),
    )
    if group["outcomes"] and formal["status"] != "ok":
        formal["status"] = "not_rankable"

    return {
        "agent": group["agent"],
        "comparison": dict(comparison),
        "comparison_signature": _comparison_signature(comparison),
        "comparable": not missing,
        "missing_dimensions": missing,
        "evaluations_total": len(units),
        "evaluable_samples": len(complete),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": precision,
        "recall": recall,
        "reviewed_subset": {
            "label": "reviewed_subset_not_formal",
            "tp": tp,
            "fp": fp,
            "precision": reviewed_precision,
        },
        "coverage": {
            "units": len(units),
            "complete_units": len(complete),
            "oracle_points": sum(unit["oracle_points"] for unit in units),
            "adjudicated_points": sum(unit["adjudicated_points"] for unit in units),
            "pending_points": sum(unit["pending_points"] for unit in units),
            "invalidated_points": sum(len(unit["invalidated_points"]) for unit in units),
        },
        "confirmed_points": sorted({point for unit in units for point in unit["confirmed_points"]}),
        "rejected_points": sorted({point for unit in units for point in unit["rejected_points"]}),
        "false_claims": sorted({claim for unit in units for claim in unit["false_claims"]}),
        "unique_contribution": (
            {
                "unique_points": unique["unique_points"],
                "denominator": unique["denominator"],
                "share": unique["share"],
            }
            if unique
            else {"unique_points": 0, "denominator": cohort_total, "share": None}
        ),
        "runtime": {
            "runs": len(run_ids),
            "runs_completed": sum(1 for fact in run_facts if fact.get("business_complete")),
            "runs_failed": sum(
                1 for fact in run_facts
                if str(fact.get("state") or "").upper() in FAILED_RUN_STATES
            ),
            "attempts": len(workers),
            "attempts_failed": failed_attempts,
            "duration_seconds": sum(durations) if durations else None,
            "tokens": sum(tokens) if tokens else None,
            "run_cost": {
                "status": cost_status,
                "usd": cost_usd,
                "runs": len(run_facts),
                "unknown_runs": sum(1 for status in cost_rows if status == "unknown"),
                "note": "run-level usage only; per-agent cost is not recorded",
            },
        },
        "formal": {
            "strategy": strategy or None,
            "race_type": race_type or None,
            **formal,
            # Why a formal win rate is absent, when it is: "no_frozen_verdict"
            # is a different fact from "the quorum refused ranking".
            "reason": sorted(set(group["outcome_reasons"])) or None,
        },
        "samples": [
            {
                "run_id": unit["run_id"],
                "trial": unit["trial"],
                "attempt_id": unit["attempt_id"],
                "case_id": unit["case_id"],
                "case_version": unit.get("case_version"),
                "oracle_version": unit.get("oracle_version"),
                "arm": unit.get("arm"),
                "rule_hash": unit.get("rule_hash"),
                "evaluation_key": unit.get("evaluation_key"),
                "status": unit["status"],
                "complete": unit["complete"],
                "tp": unit["tp"],
                "fp": unit["fp"],
                "fn": unit["fn"],
                "pending_points": unit["pending_points"],
                "oracle_points": unit["oracle_points"],
                "synthetic": bool(unit.get("synthetic")),
                "run_state": (facts_by_run.get(unit["run_id"]) or {}).get("state"),
                "week": _unit_week(
                    unit,
                    facts_by_run.get(unit["run_id"]),
                    trials.get(unit["trial"]) if unit["trial"] else None,
                ),
            }
            for unit in units
        ],
    }


def build_leaderboard(
    profiles: list[dict], *, min_evaluable: int = MIN_EVALUABLE_SAMPLES,
) -> list[dict]:
    """Rank ONLY inside one comparable group, on complete evaluations (S17).

    "30 启动 1 有效" is not a sample of 30: the gate is ``evaluable_samples``,
    never launch counts. A profile with an incomplete comparison key, too few
    complete evaluations, no precision, or no peer in its group is reported
    UNRANKED with the exact reason — small samples never claim a rank. Ranking
    order is fixed: precision desc, evaluable samples desc, agent name asc, so a
    tie can never be decided by iteration order.
    """
    groups: dict[str, list[dict]] = {}
    for row in profiles:
        groups.setdefault(row["comparison_signature"], []).append(row)
    leaderboard: list[dict] = []
    for signature, group in sorted(groups.items()):
        comparable = [row for row in group if row["comparable"]]
        rankable = [
            row for row in comparable
            if row["evaluable_samples"] >= min_evaluable and row["precision"] is not None
        ]
        ranked_ids: dict[str, int] = {}
        if len(rankable) >= 2:
            rankable.sort(key=lambda row: (
                -row["precision"], -row["evaluable_samples"], row["agent"],
            ))
            rankable_ids = [row["agent"] for row in rankable]
            ranked_ids = {agent: position for position, agent in enumerate(rankable_ids, start=1)}
        for row in group:
            if not row["comparable"]:
                reason = "comparison_dimensions_missing"
            elif row["evaluable_samples"] < min_evaluable:
                reason = "insufficient_evaluable_samples"
            elif row["precision"] is None:
                reason = "no_precision"
            elif len(rankable) < 2:
                reason = "no_peer_in_group"
            else:
                reason = None
            leaderboard.append({
                "agent": row["agent"],
                "comparison": row["comparison"],
                "comparison_signature": signature,
                "rank": ranked_ids.get(row["agent"]),
                "rank_basis": "precision over complete evaluations",
                "reason": reason,
                "missing_dimensions": row["missing_dimensions"],
                "evaluable_samples": row["evaluable_samples"],
                "precision": row["precision"],
                "recall": row["recall"],
            })
    leaderboard.sort(key=lambda row: (
        row["comparison_signature"], row["rank"] if row["rank"] else 10**9, row["agent"],
    ))
    return leaderboard


def build_trends(
    units: list[dict],
    *,
    facts_by_run: dict[str, dict],
    trials: dict[str, dict],
    families: dict[str, str],
) -> dict:
    """Real trend buckets: comparison key + ISO week, never a mixed dimension.

    A bucket needs the dimensions that DECIDE comparability — config
    fingerprint, task family, race type, workspace type, strategy — plus the
    week. Without one there is nothing honest to plot, so the sample is omitted
    and the exact dimension is counted in ``limitations``.

    ``rule_version``/``track_version`` are provenance: a plain race never
    records a review-rule version and a production run has no track, so a whole
    population can lack them. Omitting every such sample would leave trends
    permanently empty; pooling an unknown with a KNOWN version would misstate
    comparability. So they key the bucket as null (a distinct bucket from any
    known value) and are listed in ``unknown_dimensions`` — an unknown bucket
    never mixes with a known one.
    """
    buckets: dict[tuple[str, str], dict] = {}
    omitted: dict[str, int] = {}
    for unit in units:
        fact = facts_by_run.get(unit["run_id"])
        trial = trials.get(unit["trial"]) if unit["trial"] else None
        worker = ((fact or {}).get("workers") or {}).get(unit["candidate"])
        comparison = _comparison_key(
            unit, trial=trial, fact=fact, worker=worker, families=families,
        )
        week = _unit_week(unit, fact, trial)
        blocking = [
            name for name in TREND_BLOCKING_DIMENSIONS
            if not str(comparison.get(name) or "").strip()
        ]
        if not week:
            blocking.append("week")
        if blocking:
            for name in blocking:
                omitted[name] = omitted.get(name, 0) + 1
            continue
        unknown = [
            name for name in COMPARISON_DIMENSIONS
            if not str(comparison.get(name) or "").strip()
        ]
        signature = _comparison_signature(comparison)
        bucket = buckets.setdefault(
            (signature, week),
            {
                "comparison": comparison,
                "comparison_signature": signature,
                "unknown_dimensions": unknown,
                "week": week,
                "units": 0,
                "complete": 0,
                "tp": 0,
                "fp": 0,
                "fn": 0,
                "pending_points": 0,
                "duration_seconds": 0.0,
                "tokens": 0,
                "cost_statuses": set(),
                "unknown_cost_runs": 0,
                "wins": 0,
                "ties": 0,
                "decided": 0,
            },
        )
        bucket["units"] += 1
        bucket["complete"] += 1 if unit["complete"] else 0
        bucket["tp"] += unit["tp"]
        bucket["fp"] += unit["fp"]
        if unit["complete"] and unit["fn"] is not None:
            bucket["fn"] += unit["fn"]
        bucket["pending_points"] += unit["pending_points"]
        worker_fact = worker or {}
        elapsed = worker_fact.get("elapsed_seconds")
        if isinstance(elapsed, (int, float)) and not isinstance(elapsed, bool):
            bucket["duration_seconds"] += float(elapsed)
        tokens = worker_fact.get("tokens")
        if isinstance(tokens, int) and not isinstance(tokens, bool):
            bucket["tokens"] += tokens
        cost_status_value = str((fact or {}).get("cost_status") or "unknown")
        bucket["cost_statuses"].add(cost_status_value)
        # CR-027: count unknown-cost RUNS with an integer counter — counting
        # the set reported at most 1 for a bucket of any size (a set holds
        # one "unknown" no matter how many runs were unknown).
        if cost_status_value == "unknown":
            bucket["unknown_cost_runs"] += 1
        outcome, _reason = _outcome_for_candidate(unit["candidate"], fact)
        if outcome:
            bucket["decided"] += 1
            bucket["wins"] += 1 if outcome == "win" else 0
            bucket["ties"] += 1 if outcome == "tie" else 0

    rows = []
    for (signature, week), bucket in sorted(buckets.items()):
        cost_statuses = bucket["cost_statuses"]
        cost_status = "actual" if cost_statuses == {"actual"} else (
            "unknown" if cost_statuses <= {"unknown"} else "partial"
        )
        notes = []
        if bucket["units"] < 5:
            notes.append("small bucket — descriptive only, no significance")
        if bucket["complete"] < bucket["units"]:
            notes.append("incomplete evaluations — recall/FN withheld for those units")
        if cost_status != "actual":
            notes.append("cost unknown or partial — never reported as 0")
        if bucket["unknown_dimensions"]:
            notes.append(
                "not recorded for this population: "
                + ", ".join(bucket["unknown_dimensions"])
                + " — bucket never mixes with a known value"
            )
        rows.append({
            "comparison": bucket["comparison"],
            "comparison_signature": signature,
            "unknown_dimensions": bucket["unknown_dimensions"],
            "week": week,
            "sample_size": bucket["units"],
            "evaluable_samples": bucket["complete"],
            "tp": bucket["tp"],
            "fp": bucket["fp"],
            "fn": bucket["fn"] if bucket["complete"] == bucket["units"] and bucket["units"] else None,
            "pending_points": bucket["pending_points"],
            "runtime": {
                "duration_seconds": bucket["duration_seconds"] or None,
                "tokens": bucket["tokens"] or None,
                "cost_status": cost_status,
                "unknown_cost_runs": bucket["unknown_cost_runs"],
            },
            "formal": {
                "decided": bucket["decided"],
                "wins": bucket["wins"],
                "ties": bucket["ties"],
                "win_rate": (bucket["wins"] / bucket["decided"]) if bucket["decided"] else None,
            },
            "notes": notes,
        })

    limitations = []
    if omitted:
        dimensions = ", ".join(f"{name}={count}" for name, count in sorted(omitted.items()))
        limitations.append(
            "trend buckets omitted for missing comparison dimensions: " + dimensions
        )
    if not rows:
        limitations.append(
            "no trend bucket can be formed: a sample needs the full comparison key AND a week"
        )
    return {"buckets": rows, "limitations": limitations}


def evaluate(
    root: Path,
    *,
    oracle_points: list[str] | None = None,
    cohort: str = "production",
    scope: list[str] | None = None,
) -> dict[str, Any]:
    """One aggregated evaluation over the frozen truth inputs.

    ``cohort`` FILTERS the facts (S16): the previous implementation only
    relabelled the output, so "production" and "track" returned identical
    numbers. ``scope`` restricts to specific run/trial ids (a scoped Web
    session must only ever see its own authorized data).

    oracle_points is the FROZEN oracle point set; when omitted it is resolved
    from confirmed golden cases (same resolution for every surface). Recall is
    honestly N/A (never 0) when no oracle set exists or no verdicts exist.
    """
    from .metrics import MappingInput, unique_contribution

    if cohort not in {"production", "track"}:
        raise ValueError("cohort must be production or track")

    all_raw = load_mappings(root)
    all_active = _active_mappings(Path(root))
    scope_set = {str(item) for item in scope} if scope is not None else None
    scoped = scope_set is not None

    def _in_scope(mapping: dict) -> bool:
        if scope_set is None:
            return True
        return (
            str(mapping.get("run_id") or "") in scope_set
            or str(mapping.get("trial") or "") in scope_set
            or str(mapping.get("track_ref") or "") in scope_set
        )

    # Cohort and scope are REAL filters over the authoritative records.
    raw = [m for m in all_raw if _cohort_of_mapping(m) == cohort and _in_scope(m)]
    active = [m for m in all_active if _cohort_of_mapping(m) == cohort and _in_scope(m)]
    unattributed = [
        m for m in all_active if _cohort_of_mapping(m) == "unknown" and _in_scope(m)
    ]

    if oracle_points is None:
        oracle_points = resolve_oracle_points(Path(root))
    has_oracle = bool(oracle_points)
    oracle = set(oracle_points)

    # S16: production facts come from the run catalog; the controlled cohort has
    # no production runs of its own, so it reports no run facts rather than
    # borrowing production's. The SAME scoped catalog still enriches this
    # cohort's own trials (the run a trial executed in is its provenance) — and
    # ONLY those: a run linked to a trial is controlled, a run with no trial is
    # production, so neither cohort's profiles/trends can be built from the
    # other's attempts.
    catalog = load_catalog_facts(Path(root))
    scoped_catalog = [
        fact for fact in catalog
        if scope_set is None or fact["run_id"] in scope_set
    ]
    cohort_catalog = [
        fact for fact in scoped_catalog
        if (cohort == "track") == bool(fact.get("trial_id"))
    ]
    facts = cohort_catalog if cohort == "production" else []
    facts_by_run = {fact["run_id"]: fact for fact in cohort_catalog}

    # S15 / F-R08: score every evaluation unit on its own, then aggregate the
    # units. A point found by two trials is two true positives — a global set
    # would silently drop one and understate the work actually done. The same
    # cohort/scope filters are applied inside, so this list IS this cohort.
    units = evaluate_units(
        Path(root), oracle_points=list(oracle_points), cohort=cohort, scope=scope
    )
    complete_units = [unit for unit in units if unit["complete"]]
    tp = sum(unit["tp"] for unit in units)
    fp = sum(unit["fp"] for unit in units)
    # FN and recall exist only where EVERY contributing unit is complete. One
    # partially reviewed unit makes the aggregate recall unknowable, so it is
    # reported as None with the coverage that explains why.
    all_units_complete = bool(units) and len(complete_units) == len(units)
    fn = sum(unit["fn"] for unit in complete_units) if all_units_complete else None
    recall = (
        (tp / (tp + fn))
        if (all_units_complete and (tp + (fn or 0)))
        else None
    )
    pending_points = sum(unit["pending_points"] for unit in units)
    adjudicated_points = sum(unit["adjudicated_points"] for unit in units)

    confirmed_points = {
        m["point_id"] for m in active
        if m.get("status") == "confirmed" and m.get("point_id")
    }
    pending = sum(
        1 for m in active
        if m.get("status") in {"proposed", "unresolved"}
    )
    has_verdicts = any(
        m.get("status") in {"confirmed", "rejected"} for m in active
    )
    # The UNITS decide the oracle state. A caller-supplied oracle must never
    # turn an explicitly-confirmed empty evaluation into a scored one.
    unit_oracle_total = sum(int(unit.get("oracle_points") or 0) for unit in units)
    confirmed_empty_units = [
        unit for unit in units if unit.get("oracle_state") == "confirmed_empty"
    ]
    if not units:
        # A scoped caller with no authorized units learns nothing about the
        # global oracle set — not even whether one exists.
        aggregate_oracle_state = "oracle" if (has_oracle and not scoped) else "not_available"
    elif unit_oracle_total:
        aggregate_oracle_state = "oracle"
    elif confirmed_empty_units and len(confirmed_empty_units) == len(units):
        aggregate_oracle_state = "confirmed_empty"
    elif any(unit.get("oracle_state") == "not_available" for unit in units):
        aggregate_oracle_state = "not_available"
    else:
        aggregate_oracle_state = "confirmed_empty"
    if all_units_complete:
        status = "ok"
    elif not has_oracle and aggregate_oracle_state == "not_available" and not complete_units:
        status = "not_available" if (has_verdicts or units) else "no_verdicts"
    elif units:
        status = "incomplete"
    else:
        # No unit exists at all: nothing has been reviewed. A completed
        # evaluation always creates a unit (even one that found nothing), so
        # this is genuinely "no verdicts", never a silent zero.
        status = "no_verdicts"
    mappings_in = [
        MappingInput(
            point_id=str(m.get("point_id") or ""),
            candidate=str(m.get("candidate") or ""),
            human_status=str(m.get("status") or "proposed"),
        )
        for m in active
        if m.get("point_id")
    ]
    contribution = unique_contribution(mappings_in)

    # S17: real profiles / leaderboard / trends from the SAME units and facts.
    trials = load_trial_records(Path(root))
    families = _golden_case_families(Path(root))
    profiles = build_profiles(
        units, facts_by_run=facts_by_run, trials=trials, families=families,
    )
    leaderboard = build_leaderboard(profiles)
    trend_report = build_trends(
        units, facts_by_run=facts_by_run, trials=trials, families=families,
    )
    invalidated_here = sorted({point for unit in units for point in unit["invalidated_points"]})
    # RC10: precision is formal only when every unit is complete. A partial
    # review keeps its reviewed-subset number under an explicit label instead of
    # presenting it as the evaluation's precision.
    precision_value = (
        tp / (tp + fp)
    ) if (all_units_complete and (tp + fp)) else None
    reviewed_precision = (tp / (tp + fp)) if (tp + fp) else None

    runs_failed = sum(
        1 for fact in facts
        if str(fact.get("state") or "").upper() in FAILED_RUN_STATES
    )
    runs_unknown = sum(
        1 for fact in facts
        if str(fact.get("state") or "").upper()
        not in {"COMPLETED", "DELIVERED"} | FAILED_RUN_STATES
    )
    if cohort == "production":
        attempt_rows = [
            {"status": ATTEMPT_STATE_MAP.get(str(worker.get("status") or "").upper(), "incomplete")}
            for fact in facts
            for worker in (fact.get("workers") or {}).values()
        ]
        counts = {
            "runs": len(facts),
            "attempts": len(attempt_rows),
            "attempt_states": attempt_denominators(attempt_rows),
            "trials": 0,
            "evaluations": len(units),
            "completed_evaluations": len(complete_units),
            "failed": runs_failed,
            "unknown": runs_unknown,
            # compatibility keys (older consumers read these names)
            "runs_complete": sum(1 for fact in facts if fact.get("business_complete")),
            "runs_failed": runs_failed,
            "runs_unknown": runs_unknown,
        }
    else:
        trial_ids = sorted({unit["trial"] for unit in units if unit["trial"]})
        trial_records = [trials[trial] for trial in trial_ids if trial in trials]
        counts = {
            "runs": len({unit["run_id"] for unit in units if unit["run_id"]}),
            "attempts": len(units),  # one evaluated sample per unit
            "trials": len(trial_ids),
            "evaluations": len(units),
            "completed_evaluations": len(complete_units),
            "attempt_states": attempt_denominators(
                [{"status": str(trial.get("status") or "incomplete")} for trial in trial_records]
            ),
            "failed": sum(
                1 for trial in trial_records
                if str(trial.get("status")) in FAILED_TRIAL_STATUSES
            ),
            "unknown": len(trial_ids) - len(trial_records),
            "runs_complete": 0,
            "runs_failed": 0,
            "runs_unknown": 0,
        }
    counts["unattributed_mappings"] = len(unattributed)

    limitations = list(trend_report["limitations"])
    withheld: dict[str, int] = {}
    for row in leaderboard:
        if row["reason"]:
            withheld[row["reason"]] = withheld.get(row["reason"], 0) + 1
    if withheld:
        limitations.append(
            "leaderboard rows withheld: "
            + ", ".join(f"{reason}={count}" for reason, count in sorted(withheld.items()))
        )
    if invalidated_here:
        limitations.append(
            f"{len(invalidated_here)} point(s) invalidated by tombstoned cases and "
            "excluded from scoring (frozen history kept, active stats excluded)"
        )
    unknown_costs = sum(1 for fact in facts if (fact.get("cost_status") or "unknown") != "actual")
    if facts and unknown_costs:
        limitations.append(
            f"cost unknown or partial for {unknown_costs}/{len(facts)} run(s) — never reported as 0"
        )
    if not units:
        limitations.append("no evaluation unit exists: no recall/precision can be claimed")

    return {
        "metric_definition_version": METRIC_DEFINITION_VERSION,
        "cohort": cohort,
        "mappings_seen": len(raw),
        "active_mappings": len(active),
        "pending": pending,
        "tp": tp,
        "fp": fp,
        "unresolved": sum(
            1 for m in active if m.get("status") == "unresolved"
        ),
        "precision": precision_value,
        "recall": recall,
        "fn": fn,
        "oracle_state": aggregate_oracle_state,
        "reviewed_subset": {
            "label": "reviewed_subset_not_formal",
            "tp": tp,
            "fp": fp,
            "precision": reviewed_precision,
            "adjudicated_points": adjudicated_points,
            "pending_points": pending_points,
        },
        # S15: the denominators behind the numbers above, stated explicitly.
        "units_total": len(units),
        "units_complete": len(complete_units),
        "oracle_points": unit_oracle_total if (scoped or units) else len(oracle),
        "caller_oracle_points": unit_oracle_total if scoped else len(oracle),
        "adjudicated_points": adjudicated_points,
        "coverage": {
            "pending_points": pending_points,
            "complete_units": len(complete_units),
            "incomplete_units": len(units) - len(complete_units),
        },
        # 11 §21: the same numbers under the contract's explicit names.
        "quality": {
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "precision": precision_value,
            "recall": recall,
            "oracle_state": aggregate_oracle_state,
            "coverage": {
                "units": len(units),
                "complete_units": len(complete_units),
                "oracle_points": unit_oracle_total if (scoped or units) else len(oracle),
                "adjudicated_points": adjudicated_points,
                "pending_points": pending_points,
                "invalidated_points": len(invalidated_here),
            },
        },
        "units": units,
        "status": status,
        "unique_contribution": contribution,
        "statuses_present": sorted({m.get("status") for m in active}),
        # S16: the facts behind the numbers, and what could NOT be attributed.
        # An unattributable record is listed, never silently folded into
        # whichever cohort the caller asked for.
        "facts": facts,
        "counts": counts,
        # S17: real per-candidate profiles, formal-race leaderboard and week
        # buckets — from these very units, never a second computation.
        "profiles": profiles,
        "leaderboard": leaderboard,
        "trends": trend_report["buckets"],
        "limitations": limitations,
        "scope": sorted(scope_set) if scope_set is not None else None,
    }
