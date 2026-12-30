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
import csv
import json
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Iterable

CHECK_RULE_VERSION = "arena.evidence.checks/1.0"
STATUS_VERIFIED = "verified"
STATUS_REJECTED = "rejected"
STATUS_UNRESOLVED = "unresolved"
STATUS_UNSUPPORTED = "unsupported"

_QUANTUM = Decimal("0.01")
_MONEY_TOKEN_RE = re.compile(r"(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+)\.(\d{2})(?!\d)")


def _amount_text(value: Decimal) -> str:
    return f"{value.quantize(_QUANTUM, rounding=ROUND_HALF_UP):.2f}"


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
        try:
            claimed_decimal = Decimal(str(claimed)).quantize(_QUANTUM, rounding=ROUND_HALF_UP)
        except (InvalidOperation, TypeError, ValueError) as exc:
            return _check(
                claim_id=claim_id,
                layer="L2",
                status=STATUS_UNSUPPORTED,
                inputs={"values": list(values), "claimed": str(claimed), "unit": unit},
                expected="decimal amount",
                actual=f"unparseable claimed total: {exc}",
                reason="the claimed total is not decimal-representable",
            )
    else:
        try:
            claimed_decimal = Decimal(str(claimed))
        except (InvalidOperation, TypeError, ValueError) as exc:
            return _check(
                claim_id=claim_id,
                layer="L2",
                status=STATUS_UNSUPPORTED,
                inputs={"values": list(values), "claimed": str(claimed), "unit": unit},
                expected="decimal amount",
                actual=f"unparseable claimed total: {exc}",
                reason="the claimed total is not decimal-representable",
            )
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


def check_stated_amounts(
    *,
    claim_id: str,
    statement: str,
    expected_amounts: Iterable[Any],
    unit: str = "CNY",
) -> dict:
    """L2: the amounts a STATEMENT prints reconcile with a frozen recomputation.

    ``check_decimal_total`` compares ``sum(values)`` against a ``claimed`` that
    the caller computed from the same values — that can never fail, so it
    cannot falsify anything. This check instead takes the numbers as they
    appear in the human-readable statement (a SECOND, independent
    representation) and compares that multiset against the amounts recomputed
    from the frozen rows.

    ``expected_amounts`` is a multiset: a duplicate-payment fact legitimately
    prints 5,000.00 twice (the agreed amount and the total actually paid), so
    the comparison is sorted-tuple equality rather than set membership.
    """
    try:
        expected = sorted(
            Decimal(str(value)).quantize(_QUANTUM, rounding=ROUND_HALF_UP) for value in expected_amounts
        )
    except (InvalidOperation, TypeError, ValueError) as exc:
        return _check(
            claim_id=claim_id,
            layer="L2",
            status=STATUS_UNSUPPORTED,
            inputs={"statement": statement, "expected_amounts": [str(v) for v in expected_amounts]},
            expected="decimal amounts",
            actual=f"unparseable recomputation: {exc}",
            reason="the frozen recomputation is not decimal-representable",
        )
    stated = sorted(
        Decimal(f"{whole.replace(',', '')}.{cents}")
        for whole, cents in _MONEY_TOKEN_RE.findall(statement)
    )
    inputs = {
        "statement": statement,
        "stated_amounts": [_amount_text(value) for value in stated],
        "expected_amounts": [_amount_text(value) for value in expected],
        "unit": unit,
    }
    if stated == expected:
        return _check(
            claim_id=claim_id,
            layer="L2",
            status=STATUS_VERIFIED,
            inputs=inputs,
            expected=[_amount_text(value) for value in expected],
            actual=[_amount_text(value) for value in stated],
            reason=None,
        )
    return _check(
        claim_id=claim_id,
        layer="L2",
        status=STATUS_REJECTED,
        inputs=inputs,
        expected=[_amount_text(value) for value in expected],
        actual=[_amount_text(value) for value in stated],
        reason="the amounts stated in the fact do not reconcile with the frozen recomputation",
    )


def check_row_amount(*, claim_id: str, row_text: str, column_index: int, expected: Any) -> dict:
    """L2: the amount in a raw row cell equals the value attributed to that row.

    Re-reads the RAW anchor text and picks the cell by column POSITION, which is
    a different path from the header-mapped parse that produced the payment
    rows. A shifted cell or a wrong column mapping therefore disagrees here even
    though the derived fact would agree with itself.
    """
    try:
        expected_decimal = Decimal(str(expected)).quantize(_QUANTUM, rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError, ValueError) as exc:
        return _check(
            claim_id=claim_id,
            layer="L2",
            status=STATUS_UNSUPPORTED,
            inputs={"row_text": row_text, "column_index": column_index},
            expected="decimal amount",
            actual=f"unparseable expected amount: {exc}",
            reason="the attributed amount is not decimal-representable",
        )
    # CR-027: the anchor row was serialized with csv.writer — parse it back
    # with csv.reader so a quoted cell containing a comma keeps its position
    # instead of shifting every later cell by one.
    try:
        cells = next(csv.reader([row_text]))
    except (csv.Error, StopIteration):
        cells = []
    inputs = {"row_text": row_text, "column_index": column_index, "cell": None}
    if column_index < 0 or column_index >= len(cells):
        return _check(
            claim_id=claim_id,
            layer="L2",
            status=STATUS_REJECTED,
            inputs=inputs,
            expected=_amount_text(expected_decimal),
            actual=f"row has {len(cells)} cells; no cell at index {column_index}",
            reason="the raw row does not carry the column the amount was attributed to",
        )
    cell = cells[column_index].strip()
    inputs["cell"] = cell
    try:
        actual = Decimal(cell.replace(",", "")).quantize(_QUANTUM, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        return _check(
            claim_id=claim_id,
            layer="L2",
            status=STATUS_REJECTED,
            inputs=inputs,
            expected=_amount_text(expected_decimal),
            actual=cell,
            reason="the raw cell is not a decimal amount",
        )
    status = STATUS_VERIFIED if actual == expected_decimal else STATUS_REJECTED
    return _check(
        claim_id=claim_id,
        layer="L2",
        status=status,
        inputs=inputs,
        expected=_amount_text(expected_decimal),
        actual=_amount_text(actual),
        reason=None if status == STATUS_VERIFIED else "the raw cell disagrees with the attributed amount",
    )


def check_text_amount(*, claim_id: str, text: str, expected: Any) -> dict:
    """L2: a contract line states the amount the baseline attributes to it."""
    try:
        expected_decimal = Decimal(str(expected)).quantize(_QUANTUM, rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError, ValueError) as exc:
        return _check(
            claim_id=claim_id,
            layer="L2",
            status=STATUS_UNSUPPORTED,
            inputs={"text": text},
            expected="decimal amount",
            actual=f"unparseable expected amount: {exc}",
            reason="the attributed amount is not decimal-representable",
        )
    stated = sorted(
        Decimal(f"{whole.replace(',', '')}.{cents}") for whole, cents in _MONEY_TOKEN_RE.findall(text)
    )
    inputs = {"text": text, "stated_amounts": [_amount_text(value) for value in stated]}
    status = STATUS_VERIFIED if expected_decimal in stated else STATUS_REJECTED
    return _check(
        claim_id=claim_id,
        layer="L2",
        status=status,
        inputs=inputs,
        expected=_amount_text(expected_decimal),
        actual=[_amount_text(value) for value in stated],
        reason=None if status == STATUS_VERIFIED else "the contract line does not state the attributed amount",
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
        if not all(
            isinstance(item, str) and item.strip()
            or isinstance(item, (int, float)) and not isinstance(item, bool)
            for item in key
        ):
            # CR-027: a record missing/empty identity fields has NO
            # transaction identity — every such record used to collide on the
            # shared (None, None, None) key and falsely report duplicates.
            continue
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
            summary = _json.loads(summary_path.read_text(encoding="utf-8"))
        except (_json.JSONDecodeError, OSError):
            summary = {}
        checks = summary.setdefault("checks", [])
        if check["check_id"] not in {item.get("check_id") for item in checks}:
            checks.append(check)
            summary_path.write_text(_json.dumps(summary, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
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
            manifest = _json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, _json.JSONDecodeError):
            manifest = {}
    if manifest.get("workspace_type") == "Build":
        workers = run_dir / "workers"
        if workers.exists():
            for snapshot in sorted(workers.glob("*/snapshot")):
                if (snapshot / relative_path).exists():
                    return snapshot
    return manifest.get("source_root")
