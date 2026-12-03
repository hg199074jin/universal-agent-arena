"""Deterministic evidence checks (BA02/BA-T04/T05).

L1 existence: does the anchored file exist with the recorded hash?
L2 accuracy: does the anchored excerpt/value appear in the parsed source?
Numeric: Decimal recomputation of totals/filters/unit/rounding.
Duplicates: distinct transactions keyed, not mere equal amounts.

Every check returns a Check entity; check_id is derived from
claim+layer+rule_version+inputs_hash so re-running with new inputs creates a
new id (plan §1A). Nothing here votes or interprets — unresolved stays
unresolved.
"""
from __future__ import annotations

import hashlib
import json
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Iterable

CHECK_RULE_VERSION = "arena.evidence.checks/1.0"
STATUS_VERIFIED = "verified"
STATUS_REJECTED = "rejected"
STATUS_UNRESOLVED = "unresolved"
STATUS_UNSUPPORTED = "unsupported"

_QUANTUM = Decimal("0.01")


def _jsonable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {key: _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return value


def _canonical(value: Any) -> str:
    return json.dumps(_jsonable(value), sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _inputs_hash(parts: dict) -> str:
    return hashlib.sha256(_canonical(parts).encode("utf-8")).hexdigest()


def _check_id(claim_id: str, layer: str, rule_version: str, inputs_hash: str) -> str:
    source = _canonical({"claim_id": claim_id, "layer": layer, "rule_version": rule_version, "inputs_hash": inputs_hash})
    return "C" + hashlib.sha256(source.encode("utf-8")).hexdigest()[:16]


def _check(
    claim_id: str,
    layer: str,
    status: str,
    inputs: dict,
    *,
    expected: Any,
    actual: Any,
    reason: str | None = None,
    rule_version: str = CHECK_RULE_VERSION,
) -> dict:
    inputs_hash = _inputs_hash(inputs)
    return {
        "check_id": _check_id(claim_id, layer, rule_version, inputs_hash),
        "claim_id": claim_id,
        "layer": layer,
        "rule_version": rule_version,
        "inputs_hash": inputs_hash,
        "expected": expected,
        "actual": actual,
        "status": status,
        "reason": reason,
    }


def check_existence(*, anchor_id: str, relative_path: str, source_hash: str | None, root: Any = None) -> dict:
    """L1: the anchored original exists with the recorded hash."""
    if source_hash is None:
        return _check(
            claim_id=anchor_id,
            layer="L1",
            status=STATUS_UNSUPPORTED,
            inputs={"anchor_id": anchor_id, "relative_path": relative_path, "source_hash": None},
            expected="file present with recorded sha256",
            actual="no recorded hash (anchor stays unverified)",
            reason="legacy anchor without a recorded source hash",
        )
    inputs = {"anchor_id": anchor_id, "relative_path": relative_path, "source_hash": source_hash}
    if root is not None:
        from pathlib import Path

        path = Path(root) / relative_path
        if not path.is_file():
            return _check(
                claim_id=anchor_id,
                layer="L1",
                status=STATUS_UNRESOLVED,
                inputs=inputs,
                expected="file present with recorded sha256",
                actual=f"file absent: {relative_path}",
                reason="anchored source file is missing",
            )
        import hashlib as _hashlib

        digest = _hashlib.sha256(path.read_bytes()).hexdigest()
        if digest == source_hash:
            return _check(
                claim_id=anchor_id,
                layer="L1",
                status=STATUS_VERIFIED,
                inputs=inputs,
                expected=source_hash,
                actual=digest,
                reason=None,
            )
        return _check(
            claim_id=anchor_id,
            layer="L1",
            status=STATUS_REJECTED,
            inputs=inputs,
            expected=source_hash,
            actual=digest,
            reason="anchored source hash changed since ingest",
        )
    # Without filesystem access, existence cannot be confirmed: a recorded hash
    # alone is not proof that the source is present — stay unresolved.
    return _check(
        claim_id=anchor_id,
        layer="L1",
        status=STATUS_UNRESOLVED,
        inputs=inputs,
        expected="file present with recorded sha256",
        actual="filesystem root not provided",
        reason="existence requires the frozen source root; hash alone is not proof of presence",
    )


def check_accuracy(
    *,
    claim_id: str,
    excerpt: str | None,
    content_hash: str | None,
    text: str,
    locator_payload: dict,
    expected_hash: str | None = None,
) -> dict:
    """L2: the claim's excerpt resolves to the anchored content.

    Hash-only verification (expected_hash given) or text verification
    (excerpt must literally appear in the parsed source text). Never fuzzy.
    """
    locator_type = locator_payload.get("locator_type") or ("csv" if "row_id" in locator_payload else "text")
    inputs = {
        "claim_id": claim_id,
        "excerpt_or_value": excerpt,
        "content_hash": content_hash,
        "locator_type": locator_type,
        "locator_payload": locator_payload,
        "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
    }
    if expected_hash is not None:
        status = STATUS_VERIFIED if content_hash == expected_hash else STATUS_REJECTED
        return _check(
            claim_id=claim_id,
            layer="L2",
            status=status,
            inputs=inputs,
            expected=expected_hash,
            actual=content_hash,
            reason=None if status == STATUS_VERIFIED else "content hash does not match the recorded anchor",
        )
    if excerpt is None:
        return _check(
            claim_id=claim_id,
            layer="L2",
            status=STATUS_UNSUPPORTED,
            inputs=inputs,
            expected="excerpt present in parsed source",
            actual="no excerpt supplied",
            reason="claim carries no excerpt to verify",
        )
    present = excerpt in text
    status = STATUS_VERIFIED if present else STATUS_REJECTED
    return _check(
        claim_id=claim_id,
        layer="L2",
        status=status,
        inputs=inputs,
        expected="excerpt present in parsed source",
        actual="present" if present else "absent",
        reason=None if present else "excerpt not found in the parsed source text",
    )


def check_decimal_total(
    *,
    claim_id: str,
    values: Iterable[Any],
    claimed: Any,
    unit: str | None = None,
    expected_unit: str | None = None,
    quantize: bool = True,
) -> dict:
    """Decimal recomputation of a stated total (quantized currency by default)."""
    try:
        total = sum((Decimal(str(value)) for value in values), Decimal("0"))
    except (InvalidOperation, TypeError, ValueError) as exc:
        return _check(
            claim_id=claim_id,
            layer="L2",
            status=STATUS_UNSUPPORTED,
            inputs={"values": list(values), "claimed": str(claimed), "unit": unit},
            expected="sum of decimal values",
            actual=f"unparseable values: {exc}",
            reason="values are not decimal-representable",
        )
    if quantize:
        total = total.quantize(_QUANTUM, rounding=ROUND_HALF_UP)
        claimed_decimal = Decimal(str(claimed)).quantize(_QUANTUM, rounding=ROUND_HALF_UP)
    else:
        claimed_decimal = Decimal(str(claimed))
    if expected_unit is not None and unit != expected_unit:
        return _check(
            claim_id=claim_id,
            layer="L2",
            status=STATUS_REJECTED,
            inputs={"values": list(values), "claimed": str(claimed), "unit": unit, "expected_unit": expected_unit},
            expected=f"total in {expected_unit}",
            actual=f"total stated in {unit}",
            reason=f"unit mismatch: stated {unit}, expected {expected_unit}",
        )
    status = STATUS_VERIFIED if total == claimed_decimal else STATUS_REJECTED
    return _check(
        claim_id=claim_id,
        layer="L2",
        status=status,
        inputs={"values": list(values), "claimed": str(claimed), "unit": unit},
        expected=str(total),
        actual=str(claimed_decimal),
        reason=None if status == STATUS_VERIFIED else "decimal recomputation does not match the stated total",
    )


def check_duplicates(*, claim_id: str, records: Iterable[dict], amount_key: str = "amount") -> dict:
    """Duplicate-payment detection keyed on transaction identity, not amounts."""
    records = list(records)
    for record in records:
        if not isinstance(record, dict):
            return _check(
                claim_id=claim_id,
                layer="L2",
                status=STATUS_UNSUPPORTED,
                inputs={"records": records, "amount_key": amount_key},
                expected="records keyed on identity fields",
                actual="non-object record",
                reason="duplicate check requires record objects",
            )
    identity_fields = ["payer", "date", "invoice"]
    keys: list[tuple] = []
    for record in records:
        key = tuple(record.get(field) for field in identity_fields)
        if key in keys:
            status = STATUS_REJECTED
            reason = "identical transaction identity repeated (duplicate payment)"
            return _check(
                claim_id=claim_id,
                layer="L2",
                status=status,
                inputs={"records": records, "amount_key": amount_key},
                expected="each transaction identity appears once",
                actual=f"duplicate identity {key}",
                reason=reason,
            )
        keys.append(key)
    return _check(
        claim_id=claim_id,
        layer="L2",
        status=STATUS_VERIFIED,
        inputs={"records": records, "amount_key": amount_key},
        expected="each transaction identity appears once",
        actual=f"{len(keys)} distinct identities",
        reason=None,
    )


def record_check(run_dir, check: dict) -> dict:
    """Persist one Check entity and emit CHECK_COMPLETED (private).

    Checks are written to ``evidence/checks.jsonl`` and mirrored into
    ``evidence/manifest-summary.json`` ``checks`` so the Rule Judge scores real
    deterministic facts. Key: ``check-completed:<check_id>`` (plan §1A).
    """
    from pathlib import Path as _Path
    import json as _json

    run_dir = _Path(run_dir)
    evidence_dir = run_dir / "evidence"
    evidence_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    line = _json.dumps(check, sort_keys=True, ensure_ascii=False)
    with (evidence_dir / "checks.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")
    summary_path = evidence_dir / "manifest-summary.json"
    if summary_path.exists():
        try:
            summary = _json.loads(summary_path.read_text())
        except (_json.JSONDecodeError, OSError):
            summary = {}
        checks = summary.setdefault("checks", [])
        if check["check_id"] not in {item.get("check_id") for item in checks}:
            checks.append(check)
            summary_path.write_text(_json.dumps(summary, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    from ..runtime.events import append

    stream = run_dir / "events.jsonl"
    if stream.exists():
        append(
            stream,
            "CHECK_COMPLETED",
            {
                "check_id": check["check_id"],
                "claim_id": check["claim_id"],
                "layer": check["layer"],
                "status": check["status"],
                "rule_version": check["rule_version"],
            },
            idempotency_key=f"check-completed:{check['check_id']}",
            stream_id=run_dir.name,
            run_id=run_dir.name,
            visibility="private",
        )
    return check


def resolve_evidence_root(run_dir, relative_path: str):
    """Pick the L1 verification root for a run: live source (Document) or the
    frozen candidate snapshot (Build, where anchors are worktree-relative)."""
    from pathlib import Path as _Path
    import json as _json

    run_dir = _Path(run_dir)
    manifest_path = run_dir / "manifest.json"
    manifest = {}
    if manifest_path.exists():
        try:
            manifest = _json.loads(manifest_path.read_text())
        except (OSError, _json.JSONDecodeError):
            manifest = {}
    if manifest.get("workspace_type") == "Build":
        workers = run_dir / "workers"
        if workers.exists():
            for snapshot in sorted(workers.glob("*/snapshot")):
                if (snapshot / relative_path).exists():
                    return snapshot
    return manifest.get("source_root")
