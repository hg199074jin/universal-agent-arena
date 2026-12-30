"""ClaimSnapshot v1/v2 — the reviewed claim set as a real, hash-bound document.

10-core-contracts §4 requires the review chain to consume a *materialised*
snapshot instead of re-globbing ``workers/``:

    ClaimSnapshot v1 | 候选冻结后的 normalizer | review/claims/v1.json
    ClaimSnapshot v2 | correction+复验后              | review/claims/v2.json

Rules implemented here:

* Stable claim ids are ``<public_slot>:<finding_id>`` — never the statement
  text (a reworded claim must keep its identity).
* Only real eligible candidates whose results are FROZEN enter a snapshot
  (reusing ``review.evidence._frozen_eligible_candidates``).
* V1 is immutable. V2 binds ``previous_sha256`` to V1 and is a FULL content
  snapshot (not a correction record): ``snapshot_sha256`` hashes the claim
  content, so a downstream consumer that re-reads the file can prove it got
  exactly what was reviewed.
* A new V2 claim must be backed by evidence that actually supports it: the
  anchor must resolve AND the supplied excerpt must appear in the anchored
  content (L2). "A new anchor exists" is not "the anchor supports this claim".
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import uuid
from pathlib import Path
from typing import Any

from .evidence import _frozen_eligible_candidates, _load_json, _refs_of

CLAIM_SCHEMA_VERSION = 1
CLAIMS_DIR = ("review", "claims")

#: Public slot owned by the REVIEW, not by any candidate. A claim the review
#: itself introduces during correction (new evidence found while challenging)
#: must not be attributed to a candidate that never made it — that would
#: fabricate candidate output. It is therefore owned by this slot.
CORRECTION_SLOT = "review"

STATUS_PROPOSED = "proposed"
STATUS_ACCEPTED = "accepted"
STATUS_WITHDRAWN = "withdrawn"
STATUS_UNRESOLVED = "unresolved"

_SNAPSHOT_HASH_EXCLUDED = ("snapshot_sha256", "record_hash", "created_at")


class ClaimSnapshotError(RuntimeError):
    pass


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _sha256(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _content_hash(snapshot: dict) -> str:
    """Hash of the SEMANTIC content only (no self hash, no timestamps)."""
    return _sha256({key: value for key, value in snapshot.items() if key not in _SNAPSHOT_HASH_EXCLUDED})


def _atomic(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:12]}.tmp")
    with open(tmp, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.chmod(tmp, 0o600)
    try:
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    # fsync the directory so the rename itself survives a crash (RC03).
    try:
        dir_fd = os.open(path.parent, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)


def snapshot_path(run_dir: Path | str, version: int) -> Path:
    return Path(run_dir).joinpath(*CLAIMS_DIR) / f"v{int(version)}.json"


def _rubric_hash(rubric: dict | None) -> str:
    """The rubric hash the FROZEN BASELINE publishes (single definition).

    F11: this used to hash the rubric to 64 hex while the baseline hashed the
    identical rubric to 32, so a snapshot's ``rubric_hash`` never matched the
    baseline's and chaining hashes across artefacts gave false mismatches.
    """
    from .baseline import _rubric_hash as baseline_rubric_hash

    return baseline_rubric_hash(rubric) if rubric is not None else ""


def _baseline_ref(run_dir: Path) -> tuple[str, str]:
    """(baseline_hash, input_snapshot_hash).

    The input hash comes from the frozen baseline when one exists, else from
    the frozen evidence summary — it must never be empty just because the
    baseline was not frozen yet (a snapshot is always bound to its inputs).
    """
    baseline = _load_json(run_dir / "review" / "baseline" / "baseline.json")
    summary = _load_json(run_dir / "evidence" / "manifest-summary.json")
    baseline_hash = str((baseline or {}).get("baseline_hash") or "")
    input_snapshot_hash = str((baseline or {}).get("input_snapshot_hash") or "")
    if not input_snapshot_hash and isinstance(summary, dict):
        input_snapshot_hash = str(summary.get("snapshot_hash") or summary.get("input_snapshot_id") or "")
    return baseline_hash, input_snapshot_hash


def _verify_refs(refs: list[dict], anchors: dict[str, Any]) -> tuple[list[dict], list[dict], list[dict], list[dict]]:
    """Deterministic L1/L2 resolution of a claim's evidence refs.

    Returns ``(verified, rejected, unresolved, checks)``. A ref is VERIFIED only
    when the anchor resolves and the claimed excerpt actually appears in the
    anchored content; a resolvable anchor whose excerpt does not match is
    REJECTED (the "citation exists != supports" rule).
    """
    from ..evidence.checks import check_accuracy

    verified: list[dict] = []
    rejected: list[dict] = []
    unresolved: list[dict] = []
    checks: list[dict] = []
    for ref in refs:
        anchor_id = ref.get("anchor_id")
        anchor = anchors.get(anchor_id) if isinstance(anchor_id, str) else None
        if anchor is None:
            unresolved.append({**ref, "reason": "anchor id does not resolve against the frozen dictionary"})
            continue
        excerpt = ref.get("excerpt_or_value")
        if not isinstance(excerpt, str) or not excerpt:
            excerpt = str(anchor.get("excerpt_or_value") or "")
        check = check_accuracy(
            claim_id=str(ref.get("claim_id") or ""),
            excerpt=excerpt,
            content_hash=anchor.get("content_hash"),
            text=str(anchor.get("excerpt_or_value") or ""),
            locator_payload=anchor.get("locator_payload") or {},
        )
        checks.append(check)
        bound = {
            **ref,
            "file_id": anchor.get("file_id"),
            "locator_type": anchor.get("locator_type"),
            "locator_payload": anchor.get("locator_payload"),
            "content_hash": anchor.get("content_hash"),
            "excerpt_or_value": excerpt,
            "check_status": check["status"],
            "check_id": check.get("check_id"),
        }
        if check["status"] == "rejected":
            rejected.append({**bound, "reason": check.get("reason")})
        else:
            verified.append(bound)
    return verified, rejected, unresolved, checks


def _finding_identity(finding: dict) -> tuple[str, str] | None:
    """(finding_id, legacy_claim_id) for a finding, or None when unidentifiable.

    10 §4 requires the stable id to be "匿名 slot+真实 finding_id（旧 schema 若
    叫 claim_id 用兼容映射）": a result written against the older schema has no
    ``finding_id`` and calls its identity ``claim_id``. That value is the
    finding's real identity there, so it is accepted as the finding id and the
    compat mapping is recorded on the claim.
    """
    finding_id = finding.get("finding_id")
    if isinstance(finding_id, str) and finding_id.strip():
        return finding_id.strip(), ""
    legacy = finding.get("claim_id")
    if isinstance(legacy, str) and legacy.strip():
        return legacy.strip(), legacy.strip()
    return None


def _canonical_claim_id(slot: str, finding_id: str, legacy: str) -> str:
    """Stable claim id: ALWAYS ``<public_slot>:<finding_id>`` (10 §4).

    F17: a legacy ``claim_id`` used to be returned verbatim. But two candidates
    answering one trial commonly reuse the same legacy ids ("C1", "C2"), so the
    snapshot then held two DIFFERENT statements under one id — and every
    dict-keyed consumer (the decision map, the delivery body, the evaluator's
    duplicate check) silently collapsed them, so one candidate's claim was never
    reviewed. The legacy value is a compatibility MAPPING, not the identity: it
    travels in ``legacy_claim_id`` so the answer can still be traced back to the
    worker's own numbering.
    """
    return f"{slot}:{finding_id}"


def _finite_confidence(value: Any, *, claim_id: str) -> Any:
    """Refuse a non-finite confidence at CAPTURE, with the claim named.

    F20: ``json.loads`` accepts ``NaN``/``Infinity``, and a hand-written or
    legacy ``result.json`` can therefore carry one past schema validation. The
    old producer copied it verbatim and only failed later inside
    ``_content_hash`` with a bare ``ValueError: Out of range float values are
    not JSON compliant`` — an untyped crash with no claim id, surfacing from
    delivery and Deep. The value is not representable in the snapshot format, so
    it is refused here while the offending claim is still identifiable.
    """
    if isinstance(value, float) and not math.isfinite(value):
        raise ClaimSnapshotError(
            f"claim {claim_id!r} carries a non-finite confidence ({value!r}); "
            "it cannot be stored in a hashable claim snapshot"
        )
    return value


def _claim_from_finding(candidate: dict, finding: dict, anchors: dict[str, Any], *,
                        input_snapshot_hash: str = "", rubric_hash: str = "",
                        baseline_hash: str = "", claim_id: str | None = None) -> dict:
    identity = _finding_identity(finding)
    finding_id = identity[0] if identity else str(finding.get("finding_id"))
    legacy = identity[1] if identity else ""
    claim_id = claim_id or _canonical_claim_id(candidate["slot"], finding_id, legacy)
    raw_refs = _refs_of(finding.get("evidence_refs"))
    for ref in raw_refs:
        ref["claim_id"] = claim_id
    verified, rejected, unresolved, checks = _verify_refs(raw_refs, anchors)
    limitations = [str(item) for item in (finding.get("limitations") or []) if isinstance(item, str)]
    for entry in rejected:
        limitations.append(f"引用 {entry.get('anchor_id')} 的内容与主张不符: {entry.get('reason')}")
    for entry in unresolved:
        limitations.append(f"引用 {entry.get('anchor_id')} 无法解析: {entry.get('reason')}")
    return {
        "claim_id": claim_id,
        "public_slot": candidate["slot"],
        "source_finding_id": finding_id,
        "source_attempt_id": candidate.get("attempt_id"),
        "legacy_claim_id": legacy or None,
        "statement": str(finding.get("statement") or "").strip(),
        "subject": finding.get("subject"),
        "period": finding.get("period"),
        "amount_decimal": _decimal(finding.get("amount_decimal")),
        "currency": finding.get("currency"),
        "kind": finding.get("kind"),
        "severity": finding.get("severity"),
        "confidence": _finite_confidence(finding.get("confidence"), claim_id=claim_id),
        "evidence_refs": verified,
        "rejected_refs": rejected,
        "unresolved_refs": unresolved,
        "check_ids": [check.get("check_id") for check in checks if check.get("check_id")],
        "counter_evidence": [
            str(item) for item in (finding.get("counter_evidence") or []) if isinstance(item, str)
        ],
        "status": STATUS_PROPOSED,
        "limitations": limitations,
        "recommendation": finding.get("follow_up"),
        "input_snapshot_hash": input_snapshot_hash,
        "rubric_hash": rubric_hash,
        "baseline_hash": baseline_hash,
    }


def _decimal(value: Any) -> str | None:
    """Normalise an amount to a plain decimal string (never a float)."""
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return f"{value}.00"
    if isinstance(value, float):
        return f"{value:.2f}"
    text = str(value).strip()
    return text or None


def snapshot_v1(run_dir: Path | str, *, rubric: dict | None = None) -> dict:
    """Materialise the frozen candidates as ClaimSnapshot v1 (immutable)."""
    run_dir = Path(run_dir)
    candidates, source = _frozen_eligible_candidates(run_dir)
    anchors_doc = _load_json(run_dir / "evidence" / "anchors.json")
    anchors = anchors_doc if isinstance(anchors_doc, dict) else {}
    baseline_hash, input_snapshot_hash = _baseline_ref(run_dir)
    rubric_hash = _rubric_hash(rubric)
    claims: list[dict] = []
    for candidate in candidates:
        payload = _load_json(candidate["result_path"])
        if not isinstance(payload, dict):
            continue
        for finding in payload.get("findings") or []:
            if not isinstance(finding, dict):
                continue
            if _finding_identity(finding) is None:
                continue
            claims.append(_claim_from_finding(
                candidate, finding, anchors,
                input_snapshot_hash=input_snapshot_hash,
                rubric_hash=rubric_hash,
                baseline_hash=baseline_hash,
            ))
    claims.sort(key=lambda claim: claim["claim_id"])
    snapshot = {
        "schema_version": CLAIM_SCHEMA_VERSION,
        "version": 1,
        "previous_sha256": None,
        "input_snapshot_hash": input_snapshot_hash,
        "baseline_hash": baseline_hash,
        "rubric_hash": _rubric_hash(rubric),
        "candidate_source": source,
        "public_slots": sorted({claim["public_slot"] for claim in claims}),
        "claims": claims,
        "refused": [],
        "corrections": {"withdrawn": [], "new": []},
    }
    snapshot["snapshot_id"] = "S1" + _content_hash(snapshot)[:24]
    snapshot["snapshot_sha256"] = _content_hash(snapshot)
    return _publish_snapshot(run_dir, snapshot)


def snapshot_v2(
    run_dir: Path | str,
    *,
    withdrawn: list[str] | None = None,
    new_claims: list[dict] | None = None,
    rubric: dict | None = None,
) -> dict:
    """Materialise the corrected claim set as ClaimSnapshot v2.

    ``withdrawn`` names existing claim ids. ``new_claims`` entries are verified
    deterministically: an accepted new claim must cite at least one ref whose
    anchor resolves AND whose excerpt appears in the anchored content. Anything
    else lands as ``unresolved`` and is listed under ``refused`` with a reason —
    never silently accepted, never dropped.
    """
    run_dir = Path(run_dir)
    v1 = load_snapshot(run_dir, version=1)
    if v1 is None:
        raise ClaimSnapshotError("cannot build v2 without a frozen v1 snapshot")
    anchors_doc = _load_json(run_dir / "evidence" / "anchors.json")
    anchors = anchors_doc if isinstance(anchors_doc, dict) else {}
    withdrawn_set = {str(item) for item in (withdrawn or [])}
    known = {claim["claim_id"]: claim for claim in v1["claims"]}

    claims: list[dict] = []
    refused: list[dict] = []
    for claim in v1["claims"]:
        item = json.loads(json.dumps(claim))
        if item["claim_id"] in withdrawn_set:
            item["status"] = STATUS_WITHDRAWN
            item["withdrawn_reason"] = "withdrawn during review correction"
        elif item["status"] == STATUS_PROPOSED:
            # F7: "not withdrawn" is not "verified". A V1 claim whose citation
            # was deterministically rejected, or which resolved to nothing, must
            # not become accepted just because the correction left it alone —
            # 10 §4 "未核验不进入接受". It stays unresolved with its reason.
            if item.get("rejected_refs") or not item.get("evidence_refs"):
                item["status"] = STATUS_UNRESOLVED
                item["limitations"] = list(item.get("limitations") or []) + [
                    "复核后仍未通过证据核验，未进入接受"
                ]
            else:
                item["status"] = STATUS_ACCEPTED
        claims.append(item)

    for index, raw in enumerate(new_claims or []):
        if not isinstance(raw, dict):
            refused.append({"index": index, "reason": "new claim is not an object"})
            continue
        claim_id = raw.get("claim_id")
        if not isinstance(claim_id, str) or not claim_id.strip():
            refused.append({"index": index, "reason": "new claim has no claim_id"})
            continue
        if claim_id in known:
            refused.append({"claim_id": claim_id, "reason": "claim id already exists in v1"})
            continue
        statement = str(raw.get("statement") or "").strip()
        if not statement:
            refused.append({"claim_id": claim_id, "reason": "new claim has no statement"})
            continue
        slot = claim_id.split(":", 1)[0]
        if slot not in v1.get("public_slots", []) and slot != CORRECTION_SLOT:
            refused.append({"claim_id": claim_id, "reason": "unknown public slot"})
            continue
        raw_refs = _refs_of(raw.get("evidence_refs"))
        for ref in raw_refs:
            ref["claim_id"] = claim_id
        verified, rejected, unresolved, checks = _verify_refs(raw_refs, anchors)
        limitations = [str(item) for item in (raw.get("limitations") or []) if isinstance(item, str)]
        # F2: a ref with no excerpt can only be compared with the anchor's own
        # text, which is true by construction. That is "the anchor exists", not
        # "the anchor supports this claim" — so a NEW claim must quote what it
        # relies on, or it is refused here no matter which caller built it.
        has_excerpt = any(
            isinstance(ref.get("excerpt_or_value"), str) and ref["excerpt_or_value"].strip()
            for ref in raw_refs
        )
        if not raw_refs:
            reason = "new claim cites no evidence"
        elif not has_excerpt:
            reason = "new claim quotes no excerpt from its cited evidence"
        elif rejected:
            reason = f"cited evidence does not support the claim ({rejected[0].get('reason')})"
        elif unresolved and not verified:
            reason = f"cited evidence does not resolve ({unresolved[0].get('reason')})"
        elif not verified:
            reason = "no verifiable evidence ref"
        else:
            reason = None
        status = STATUS_ACCEPTED if reason is None else STATUS_UNRESOLVED
        if reason is not None:
            limitations.append(f"复验未通过: {reason}")
            refused.append({"claim_id": claim_id, "reason": reason})
        claims.append({
            "claim_id": claim_id,
            "public_slot": slot,
            "source_finding_id": claim_id.split(":", 1)[1] if ":" in claim_id else claim_id,
            "statement": statement,
            "subject": raw.get("subject"),
            "period": raw.get("period"),
            "amount_decimal": _decimal(raw.get("amount_decimal")),
            "currency": raw.get("currency"),
            "kind": raw.get("kind") or "fact",
            "severity": raw.get("severity"),
            "confidence": raw.get("confidence"),
            "evidence_refs": verified,
            "rejected_refs": rejected,
            "unresolved_refs": unresolved,
            "check_ids": [check.get("check_id") for check in checks if check.get("check_id")],
            "status": status,
            "limitations": limitations,
            "recommendation": raw.get("recommendation"),
            "input_snapshot_hash": v1.get("input_snapshot_hash") or "",
            "rubric_hash": _rubric_hash(rubric) if rubric is not None else v1.get("rubric_hash", ""),
            "baseline_hash": v1.get("baseline_hash") or "",
        })

    claims.sort(key=lambda claim: claim["claim_id"])
    snapshot = {
        "schema_version": CLAIM_SCHEMA_VERSION,
        "version": 2,
        "previous_sha256": v1["snapshot_sha256"],
        "input_snapshot_hash": v1.get("input_snapshot_hash"),
        "baseline_hash": v1.get("baseline_hash"),
        "rubric_hash": _rubric_hash(rubric) if rubric is not None else v1.get("rubric_hash", ""),
        "candidate_source": v1.get("candidate_source"),
        "public_slots": sorted(set(v1.get("public_slots") or []) | {
            claim["public_slot"] for claim in claims
        }),
        "claims": claims,
        "refused": refused,
        "corrections": {
            "withdrawn": sorted(withdrawn_set & set(known)),
            "new": sorted(
                claim["claim_id"] for claim in claims if claim["claim_id"] not in known
            ),
        },
    }
    snapshot["snapshot_id"] = "S2" + _content_hash(snapshot)[:24]
    snapshot["snapshot_sha256"] = _content_hash(snapshot)
    return _publish_snapshot(run_dir, snapshot)


def _publish_snapshot(run_dir: Path, snapshot: dict) -> dict:
    """Publish one immutable snapshot, then bind it in a completion event.

    RC03/B2: same version + same content is idempotent (and repairs a missing
    completion event after a crash); different content for a frozen version is
    refused. Readers verify the event's frozen hash before trusting the file.
    """
    version = int(snapshot["version"])
    path = snapshot_path(run_dir, version)
    frozen_hash = snapshot["snapshot_sha256"]
    if path.exists():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ClaimSnapshotError(f"snapshot v{version} exists but is unreadable: {exc}")
        if not isinstance(existing, dict):
            raise ClaimSnapshotError(f"snapshot v{version} is not an object")
        if existing.get("snapshot_sha256") != _content_hash(existing):
            raise ClaimSnapshotError(f"snapshot v{version} is tampered")
        if existing.get("snapshot_sha256") != frozen_hash:
            raise ClaimSnapshotError(
                f"snapshot v{version} is already frozen with different content"
            )
        # Repair a completion event lost to a crash after the file rename.
        _append_snapshot_event(run_dir, existing, path)
        return existing
    _atomic(path, snapshot)
    _append_snapshot_event(run_dir, snapshot, path)
    return snapshot


def _append_snapshot_event(run_dir: Path, snapshot: dict, path: Path) -> None:
    try:
        relative = path.relative_to(Path(run_dir)).as_posix()
    except ValueError:
        relative = path.name
    payload = {
        "version": int(snapshot["version"]),
        "snapshot_id": snapshot["snapshot_id"],
        "snapshot_sha256": snapshot["snapshot_sha256"],
        "previous_sha256": snapshot.get("previous_sha256"),
        "artifact_path": relative,
        "artifact_sha256": _sha256_bytes(path.read_bytes()),
        "claims": len(snapshot.get("claims") or []),
        "candidate_source": snapshot.get("candidate_source"),
    }
    _append_event(
        run_dir,
        "CLAIM_SNAPSHOT_FROZEN",
        payload,
        key=f"claim-snapshot:{Path(run_dir).name}:v{int(snapshot['version'])}:{snapshot['snapshot_sha256']}",
    )


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _frozen_snapshot_event(run_dir: Path, version: int) -> dict | None:
    stream = Path(run_dir) / "events.jsonl"
    if not stream.exists():
        return None
    from ..runtime.events import replay

    found = None
    for record in replay(stream):
        if record.event.get("kind") != "CLAIM_SNAPSHOT_FROZEN":
            continue
        payload = record.event.get("payload") or {}
        if int(payload.get("version") or 0) == int(version):
            found = payload
    return found


def load_snapshot(run_dir: Path | str, *, version: int) -> dict | None:
    """Read a snapshot and PROVE its content hash still matches the file.

    A snapshot whose content no longer hashes to its recorded
    ``snapshot_sha256`` is refused (tampered or half-written): a consumer must
    never review content it cannot prove is the frozen content.
    """
    path = snapshot_path(run_dir, version)
    if not path.exists():
        return None
    try:
        snapshot = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as exc:
        # CR-027: an EXISTING but unparseable snapshot is a broken frozen
        # record, not an absent one. Returning None let latest_snapshot()
        # silently fall back v2 -> v1 and review superseded claims.
        raise ClaimSnapshotError(
            f"snapshot v{version} exists but is unreadable: {exc}"
        ) from exc
    if not isinstance(snapshot, dict):
        raise ClaimSnapshotError(f"snapshot v{version} is not a JSON object")
    stored = snapshot.get("snapshot_sha256")
    if not stored:
        return None
    try:
        actual = _content_hash(snapshot)
    except (ValueError, TypeError) as exc:
        # F20: a snapshot holding NaN/Infinity cannot be canonically hashed.
        # That used to escape as a bare ValueError — an unhandled 500 from the
        # Web review endpoint and an uncaught crash for every other reader. A
        # snapshot that cannot be hashed is a REFUSED snapshot, not a bug to
        # surface as a server error.
        raise ClaimSnapshotError(
            f"snapshot v{version} is not canonically hashable ({exc})"
        ) from exc
    if actual != stored:
        raise ClaimSnapshotError(
            f"snapshot v{version} content does not match its recorded hash (tampered or stale)"
        )
    frozen = _frozen_snapshot_event(run_dir, version)
    if frozen is not None:
        if frozen.get("snapshot_sha256") != stored:
            raise ClaimSnapshotError(
                f"snapshot v{version} does not match the hash frozen in the event stream"
            )
        artifact_sha = frozen.get("artifact_sha256")
        if artifact_sha:
            actual_bytes = _sha256_bytes(path.read_bytes())
            if actual_bytes != artifact_sha:
                raise ClaimSnapshotError(
                    f"snapshot v{version} file bytes do not match the frozen artifact hash"
                )
    elif (Path(run_dir) / "events.jsonl").exists():
        raise ClaimSnapshotError(
            f"snapshot v{version} has no frozen completion event (orphan is not consumable)"
        )
    return snapshot


def latest_snapshot(run_dir: Path | str) -> dict | None:
    """The newest valid snapshot (v2 wins over v1)."""
    for version in (2, 1):
        try:
            snapshot = load_snapshot(run_dir, version=version)
        except ClaimSnapshotError:
            raise
        if snapshot is not None:
            return snapshot
    return None


def _append_event(run_dir: Path, kind: str, payload: dict, *, key: str) -> None:
    from ..runtime.events import append

    append(
        run_dir / "events.jsonl",
        kind,
        payload,
        idempotency_key=key,
        stream_id=run_dir.name,
        run_id=run_dir.name,
        visibility="private",
    )
