"""RC07: L3 support / L4 sufficiency as authority records, not citations.

The pre-closure chain treated "the anchor exists and the excerpt is verbatim"
(L1/L2) as support. A claim can quote a real payment row word-for-word and
still be business-wrong (a single 3,800 payment described as a duplicate), so
existence/accuracy are necessary but never sufficient.

This module records a separate, immutable L3/L4 verdict per claim:

* L3 ``support_status`` — supported / contradicted / insufficient / unresolved;
* L4 ``sufficiency_status`` — sufficient / insufficient / unresolved;
* both bound to claim_id + statement hash + snapshot content hash + rubric hash
  + the refs/checks actually used, plus the evaluator provenance.

Deterministic rules falsify what arithmetic/structure can decide (duplicate
payments, over-cap excess, totals, dates, approval absence). They can also
confirm a decisive recomputation. Complex semantics are decided by the
independent Evidence/Domain evaluator; when neither can settle a claim it stays
unresolved/insufficient. Every record is published atomically and appended as a
``CLAIM_SUPPORT_RECORDED`` event (artifact path + support hash), so a reader can
prove the verdict it consumes is the frozen one rather than a rewritten file.
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import uuid
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

SUPPORT_SCHEMA_VERSION = 1
SUPPORT_RULE_VERSION = "arena.review.support/1.0"

SUPPORTED = "supported"
CONTRADICTED = "contradicted"
INSUFFICIENT = "insufficient"
UNRESOLVED = "unresolved"
SUFFICIENT = "sufficient"

SUPPORT_VALUES = {SUPPORTED, CONTRADICTED, INSUFFICIENT, UNRESOLVED}
SUFFICIENCY_VALUES = {SUFFICIENT, INSUFFICIENT, UNRESOLVED}

_DUPLICATE_MARKERS = (
    "重复支付", "重复付款", "重复付", "duplicate payment", "paid twice",
    "涉及重复", "appears twice", "recorded twice",
)
_EXCESS_MARKERS = ("超出", "超额", "超过", "over cap", "exceeds", "overpayment")
_APPROVAL_MARKERS = ("未审批", "未经审批", "从未审批", "无审批", "no approval", "never approved", "not approved")
_APPROVAL_HEDGE_MARKERS = ("不足以认定", "无法认定", "不能据此", "未见", "没有提供", "资料未见", "cannot conclude")
_TOTAL_MARKERS = ("合计", "总计", "总额", "共计", "total")
_APPROVED_MARKERS = ("审批通过", "已批准", "已审批", "approved", "approval granted")
_CONTRACT_ID_RE = re.compile(r"(?<![A-Za-z0-9])C(\d{1,4})(?![0-9])")
_INVOICE_RE = re.compile(r"(?<![A-Za-z0-9])INV[-_]?(\d{1,6})(?![0-9])", re.IGNORECASE)
_DATE_RE = re.compile(r"(?<!\d)(20\d{2}-\d{2}-\d{2})(?!\d)")
_AMOUNT_RE = re.compile(
    r"(?<![\w.\-/])(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{1,2}))?(?![\w\-/]|\.\d)"
)
_CAP_MARKERS = ("最高", "上限", "总额", "cap", "maximum", "合同总额", "总价")

_COLUMN_ALIASES = {
    "id": ("id", "payment_id", "entry_id", "row_id"),
    "date": ("date", "payment_date", "日期"),
    "contract": ("contract", "contract_id", "合同"),
    "invoice": ("invoice", "invoice_id", "发票"),
    "amount": ("amount", "amount_cny", "amount_usd", "paid_amount", "金额"),
    "status": ("payment_status", "status", "状态"),
}


class SupportError(RuntimeError):
    """A support record is missing, altered, or conflicts with its event."""


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _sha256(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def statement_hash(statement: str) -> str:
    return hashlib.sha256(str(statement).encode("utf-8")).hexdigest()


def _money(text: Any) -> Decimal | None:
    if text is None or isinstance(text, bool):
        return None
    raw = str(text).strip().replace(",", "").replace("，", "")
    if not raw:
        return None
    if raw.endswith("%"):
        return None
    try:
        return Decimal(raw)
    except (InvalidOperation, ValueError):
        return None


def _amounts(text: str) -> list[Decimal]:
    amounts: list[Decimal] = []
    for match in _AMOUNT_RE.finditer(str(text)):
        whole = match.group(1).replace(",", "")
        fraction = match.group(2) or "0"
        try:
            value = Decimal(f"{whole}.{fraction}")
        except InvalidOperation:
            continue
        # A bare year is not an amount.
        if value >= 1900 and value <= 2100 and not match.group(2) and "." not in match.group(0):
            continue
        amounts.append(value)
    return amounts


def _money_text(value: Decimal) -> str:
    return f"{value.quantize(Decimal('0.01'))}"


def _columns_for(files: list[dict], path: str) -> list[str]:
    for record in files:
        if str(record.get("relative_path") or "") == path:
            columns = record.get("columns")
            if isinstance(columns, list):
                return [str(item) for item in columns]
    return []


def _column(columns: list[str], aliases: tuple[str, ...]) -> int | None:
    lowered = [str(column).strip().lower() for column in columns]
    for alias in aliases:
        if alias.lower() in lowered:
            return lowered.index(alias.lower())
    return None


def _row_from_anchor(anchor: dict, columns: list[str]) -> dict[str, Any] | None:
    payload = anchor.get("locator_payload") or {}
    locator_type = anchor.get("locator_type")
    if locator_type not in {"csv", None} and "row_id" not in payload:
        return None
    if "row_id" not in payload:
        return None
    text = anchor.get("excerpt_or_value")
    if not isinstance(text, str):
        return None
    try:
        values = next(csv.reader([text]))
    except (csv.Error, StopIteration):
        return None
    row: dict[str, Any] = {"__row_id": payload.get("row_id"), "__text": text}
    for key, aliases in _COLUMN_ALIASES.items():
        index = _column(columns, aliases)
        if index is not None and index < len(values):
            row[key] = values[index].strip()
    return row


def _rows(claim: dict, anchors: dict[str, Any], files: list[dict]) -> list[dict]:
    rows: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for ref in claim.get("evidence_refs") or claim.get("refs") or []:
        anchor_id = ref.get("anchor_id") if isinstance(ref, dict) else ref
        anchor = anchors.get(anchor_id) if isinstance(anchor_id, str) else None
        if not isinstance(anchor, dict):
            continue
        path = str((anchor.get("locator_payload") or {}).get("path") or "")
        row = _row_from_anchor(anchor, _columns_for(files, path))
        if row is None:
            continue
        # A rule that counts source rows must count DISTINCT rows. Citing the
        # same payment row twice is still one payment; otherwise a worker can
        # turn a verbatim row into a "duplicate payment" by repeating its
        # anchor. Two anchors resolving to the same (path, row_id) are also one
        # source row. Rows without a usable identity fall back to the anchor id
        # so an opaque anchor is never silently merged.
        row_id = str(row.get("__row_id") or "")
        row["__path"] = path
        identity = (path, row_id) if path and row_id else (path, str(anchor_id or ""))
        if identity in seen:
            continue
        seen.add(identity)
        rows.append(row)
    return rows


def _anchor_texts(claim: dict, anchors: dict[str, Any]) -> list[str]:
    texts: list[str] = []
    for ref in claim.get("evidence_refs") or claim.get("refs") or []:
        anchor_id = ref.get("anchor_id") if isinstance(ref, dict) else ref
        anchor = anchors.get(anchor_id) if isinstance(anchor_id, str) else None
        if isinstance(anchor, dict):
            text = anchor.get("excerpt_or_value")
            if isinstance(text, str) and text.strip():
                texts.append(text)
    return texts


def _check(claim_id: str, layer: str, rule: str, status: str, *, reason: str,
           support_status: str | None = None, sufficiency_status: str | None = None,
           inputs: dict | None = None) -> dict[str, Any]:
    record = {
        "check_id": f"{layer.lower()}:{claim_id}:{rule}",
        "layer": layer,
        "rule": rule,
        "status": status,
        "reason": reason,
        "inputs": inputs or {},
    }
    if support_status is not None:
        record["support_status"] = support_status
    if sufficiency_status is not None:
        record["sufficiency_status"] = sufficiency_status
    return record


def _identity(value: Any) -> str:
    """Normalize contract/invoice identifiers: INV-002 == INV002 == inv_002."""
    return re.sub(r"[^0-9A-Za-z]", "", str(value or "")).upper()


def _duplicate_rule(claim: dict, anchors: dict[str, Any], files: list[dict]) -> dict | None:
    statement = str(claim.get("statement") or "")
    if not any(marker in statement.lower() for marker in _DUPLICATE_MARKERS):
        return None
    claim_id = str(claim.get("claim_id") or "")
    rows = _rows(claim, anchors, files)
    if not rows:
        return None
    contract_match = _CONTRACT_ID_RE.search(statement)
    invoice_match = _INVOICE_RE.search(statement)
    wanted_contract = f"C{contract_match.group(1)}" if contract_match else None
    wanted_invoice = f"INV{invoice_match.group(1)}" if invoice_match else None
    paid = [row for row in rows if str(row.get("status") or "").lower() not in {"refund", "refunded", "void", "cancel", "cancelled"}]
    # A claim may cite context rows (other invoices/payments) alongside the
    # duplicate pair it is about. Only cited rows that CARRY the claimed
    # identity may decide the claim; an unrelated context row must not turn a
    # real duplicate into a contradiction (RC14: the real Standard review's
    # "INV-002 appears twice" cited P-001/P-004 context rows and was dropped).
    scoped = paid
    if wanted_contract and any(_identity(row.get("contract")) for row in paid):
        scoped = [row for row in scoped if _identity(row.get("contract")) == _identity(wanted_contract)]
    if wanted_invoice and any(_identity(row.get("invoice")) for row in scoped):
        scoped = [row for row in scoped if _identity(row.get("invoice")) == _identity(wanted_invoice)]
    if (wanted_contract or wanted_invoice) and len(scoped) < 2:
        return {
            "support_status": CONTRADICTED,
            "sufficiency_status": INSUFFICIENT,
            "reason": (
                f"only {len(scoped)} paid row(s) match the claimed "
                f"{wanted_contract or 'contract'}/{wanted_invoice or 'invoice'}; "
                "a duplicate requires at least two"
            ),
            "rule": "duplicate_payment",
            "refs": [],
            "decisive": True,
        }
    # A duplicate must be two rows in the SAME source register. One payment row
    # plus its ledger counterpart also produce two matching invoice rows, but
    # they are the same payment seen twice, not a duplicate payment. Cross-
    # source corroboration is not a duplicate (RC14: the same defect class as
    # the repeated-anchor P1, on the file axis instead of the anchor axis).
    by_source: dict[str, list[dict]] = {}
    for row in scoped:
        by_source.setdefault(str(row.get("__path") or ""), []).append(row)
    for path, group in sorted(by_source.items()):
        pairs = {(_identity(row.get("contract")), _identity(row.get("invoice"))) for row in group}
        if len(group) >= 2 and len(pairs) == 1:
            return {
                "support_status": SUPPORTED,
                "sufficiency_status": SUFFICIENT,
                "reason": (
                    f"{len(group)} paid rows in {path or 'the cited source'} "
                    f"share contract/invoice {sorted(pairs)[0]}"
                ),
                "rule": "duplicate_payment",
                "refs": [],
                "decisive": True,
            }
    return {
        "support_status": CONTRADICTED,
        "sufficiency_status": INSUFFICIENT,
        "reason": (
            f"{len(scoped)} paid row(s) across {len(by_source)} source(s): "
            "no single cited source carries two matching paid rows"
        ),
        "rule": "duplicate_payment",
        "refs": [],
        "decisive": True,
    }


def _contract_cap(text: str) -> Decimal | None:
    """The amount a contract clause states as its cap/total, from context."""
    amounts = list(_AMOUNT_RE.finditer(text))
    for match in amounts:
        start = max(match.start() - 24, 0)
        context = text[start:match.end()].lower()
        if any(marker in context for marker in _CAP_MARKERS):
            return _money(match.group(1).replace(",", "") + "." + (match.group(2) or "0"))
    return None


def _excess_rule(claim: dict, anchors: dict[str, Any], files: list[dict]) -> dict | None:
    statement = str(claim.get("statement") or "")
    lowered = statement.lower()
    if not any(marker in lowered for marker in _EXCESS_MARKERS):
        return None
    rows = _rows(claim, anchors, files)
    contract_match = _CONTRACT_ID_RE.search(statement)
    wanted_contract = f"C{contract_match.group(1)}" if contract_match else None
    # CR-027: match _duplicate_rule's hygiene — a row whose status says the
    # money did NOT stay paid (refund/void/cancelled) must not count toward
    # the paid total; and contract ids are compared normalized (_identity),
    # so C-01 == C01 == c_1 instead of an exact-string miss.
    paid_rows = [
        row for row in rows
        if _money(row.get("amount")) is not None
        and str(row.get("status") or "").lower() not in {"refund", "refunded", "void", "cancel", "cancelled"}
        and (wanted_contract is None or _identity(row.get("contract")) == _identity(wanted_contract))
    ]
    paid = sum((_money(row.get("amount")) for row in paid_rows), Decimal("0")) if paid_rows else None
    cap = None
    for text in _anchor_texts(claim, anchors):
        cap = _contract_cap(text)
        if cap is not None:
            break
    amounts = _amounts(statement)
    if paid is not None and cap is not None:
        excess = paid - cap
        if excess <= 0:
            return {
                "support_status": CONTRADICTED,
                "sufficiency_status": INSUFFICIENT,
                "reason": f"paid {_money_text(paid)} does not exceed cap {_money_text(cap)}",
                "rule": "contract_cap_excess",
                "refs": [],
                "decisive": True,
            }
        if any(_money_text(value) == _money_text(excess) for value in amounts):
            return {
                "support_status": SUPPORTED,
                "sufficiency_status": SUFFICIENT,
                "reason": (
                    f"recomputed {_money_text(paid)} - {_money_text(cap)} = "
                    f"{_money_text(excess)} matches the stated excess"
                ),
                "rule": "contract_cap_excess",
                "refs": [],
                "decisive": True,
            }
        return {
            "support_status": CONTRADICTED,
            "sufficiency_status": INSUFFICIENT,
            "reason": (
                f"stated amounts do not contain the recomputed excess "
                f"{_money_text(excess)} (= {_money_text(paid)} - {_money_text(cap)})"
            ),
            "rule": "contract_cap_excess",
            "refs": [],
            "decisive": True,
        }
    # No anchor arithmetic possible: at least reject an internally impossible
    # three-amount statement (a-b=c must hold for one orientation).
    if len(amounts) >= 3:
        consistent = any(
            amounts[i] == amounts[j] + amounts[k]
            for i in range(len(amounts))
            for j in range(len(amounts))
            for k in range(len(amounts))
            if len({i, j, k}) == 3
        )
        if not consistent:
            return {
                "support_status": CONTRADICTED,
                "sufficiency_status": INSUFFICIENT,
                "reason": "the stated amounts are not arithmetically consistent (no a = b + c)",
                "rule": "contract_cap_excess",
                "refs": [],
                "decisive": True,
            }
    return None


def _approval_rule(claim: dict, anchors: dict[str, Any], files: list[dict] | None = None) -> dict | None:
    statement = str(claim.get("statement") or "")
    if not any(marker in statement.lower() for marker in _APPROVAL_MARKERS):
        return None
    # CR-018: a cited approval record ALWAYS wins — it is checked BEFORE any
    # hedge handling, so a hedged "C01 无审批记录，资料未见，不足以认定" that cites
    # an anchor saying "C01 审批通过" is CONTRADICTED and can never be promoted
    # to SUPPORTED by the documentation-gap branch below.
    match = _CONTRACT_ID_RE.search(statement)
    contract = f"C{match.group(1)}" if match else None
    texts = _anchor_texts(claim, anchors)
    if contract and any(contract in text and any(marker in text.lower() for marker in _APPROVED_MARKERS) for text in texts):
        return {
            "support_status": CONTRADICTED,
            "sufficiency_status": INSUFFICIENT,
            "reason": f"an approval record for {contract} is present in the cited material",
            "rule": "approval_absence",
            "refs": [],
            "decisive": True,
        }
    if any(marker in statement for marker in _APPROVAL_HEDGE_MARKERS):
        # "No record in the supplied set" is a limitation, not proof of absence.
        # CR-018: it must NOT be auto-promoted to decisive SUPPORTED/SUFFICIENT
        # by keyword match alone — that would bypass the evaluator's scrutiny.
        # Returning None leaves the verdict to the independent Evidence/Domain
        # evaluator (and to the non-hedged absence cap below when unhedged).
        return None
    return {
        "support_status": UNRESOLVED,
        "sufficiency_status": INSUFFICIENT,
        "reason": "absence of an approval record in the supplied set cannot prove that approval never happened",
        "rule": "approval_absence",
        "refs": [],
        "decisive": False,
        # The evaluator must not promote "no record supplied" to "never
        # approved"; this is a hard epistemic limit, not a missing rule.
        "force_support": UNRESOLVED,
        "force_sufficiency": INSUFFICIENT,
    }


def _date_rule(claim: dict, anchors: dict[str, Any], files: list[dict]) -> dict | None:
    statement = str(claim.get("statement") or "")
    dates = _DATE_RE.findall(statement)
    if not dates:
        return None
    rows = _rows(claim, anchors, files)
    row_dates = [str(row.get("date") or "") for row in rows if row.get("date")]
    if row_dates and not any(value in row_dates for value in dates):
        return {
            "support_status": CONTRADICTED,
            "sufficiency_status": INSUFFICIENT,
            "reason": f"stated date(s) {dates} do not match the cited row date(s) {sorted(set(row_dates))}",
            "rule": "date_match",
            "refs": [],
            "decisive": True,
        }
    return None


def _total_rule(claim: dict, anchors: dict[str, Any], files: list[dict]) -> dict | None:
    statement = str(claim.get("statement") or "")
    if not any(marker in statement.lower() for marker in _TOTAL_MARKERS):
        return None
    rows = _rows(claim, anchors, files)
    # A sum is only meaningful over ONE source. The real Standard review's
    # ledger-vs-register claim cited both payments.csv and ledger.csv; summing
    # the payment rows and comparing that to the ledger subtotal produced a
    # false contradiction (RC14). Mixed-source totals are left to the
    # independent evaluator instead of being decided by arithmetic that does
    # not model the claim's subject.
    row_paths = {str(row.get("__path") or "") for row in rows if row.get("__path")}
    if len(row_paths) > 1:
        return None
    values = [_money(row.get("amount")) for row in rows]
    values = [value for value in values if value is not None]
    amounts = _amounts(statement)
    if not values or not amounts:
        return None
    total = sum(values, Decimal("0"))
    if any(_money_text(value) == _money_text(total) for value in amounts):
        return {
            "support_status": SUPPORTED,
            "sufficiency_status": SUFFICIENT,
            "reason": f"recomputed row total {_money_text(total)} matches the stated total",
            "rule": "total_recompute",
            "refs": [],
            "decisive": True,
        }
    return {
        "support_status": CONTRADICTED,
        "sufficiency_status": INSUFFICIENT,
        "reason": f"recomputed row total {_money_text(total)} does not match the stated total(s)",
        "rule": "total_recompute",
        "refs": [],
        "decisive": True,
    }


def deterministic_support(
    claim: dict,
    anchors: dict[str, Any],
    files: list[dict],
) -> dict[str, Any]:
    """Run every deterministic L3 rule; a contradiction always wins."""
    results = []
    for rule in (_duplicate_rule, _excess_rule, _approval_rule, _date_rule, _total_rule):
        try:
            outcome = rule(claim, anchors, files)
        except Exception as exc:  # a rule must never crash a review
            outcome = {
                "support_status": UNRESOLVED,
                "sufficiency_status": UNRESOLVED,
                "reason": f"deterministic rule error: {type(exc).__name__}",
                "rule": rule.__name__,
                "refs": [],
                "decisive": False,
            }
        if outcome is not None:
            results.append(outcome)
    if not results:
        return {
            "support_status": UNRESOLVED,
            "sufficiency_status": UNRESOLVED,
            "reason": "no deterministic L3 rule applies to this claim",
            "rule": None,
            "refs": [],
            "decisive": False,
            "results": [],
        }
    contradicted = [item for item in results if item["support_status"] == CONTRADICTED]
    if contradicted:
        chosen = contradicted[0]
    else:
        supported = [item for item in results if item["support_status"] == SUPPORTED]
        chosen = supported[0] if supported else results[0]
    return {**chosen, "results": results, "decisive": bool(chosen.get("decisive"))}


def evaluate_support(
    claim: dict,
    anchors: dict[str, Any],
    files: list[dict],
    *,
    evaluator_verdict: dict | None = None,
) -> dict[str, Any]:
    """Combine deterministic L3 and the independent evaluator's L3/L4.

    Deterministic contradiction/confirmation outranks a model's opinion for the
    facts arithmetic/structure can decide. Otherwise the evaluator decides, and
    a claim neither can settle stays unresolved/insufficient.
    """
    deterministic = deterministic_support(claim, anchors, files)
    verdict = evaluator_verdict if isinstance(evaluator_verdict, dict) else {}
    support = verdict.get("support")
    sufficiency = verdict.get("sufficiency")
    if support not in SUPPORT_VALUES:
        support = None
    if sufficiency not in SUFFICIENCY_VALUES:
        sufficiency = None
    if deterministic["support_status"] == CONTRADICTED:
        support, sufficiency = CONTRADICTED, INSUFFICIENT
        reason = deterministic["reason"]
    elif deterministic.get("force_support"):
        # A rule that establishes an epistemic limit ("absence of a record is
        # not proof of absence") outranks a model that claims support.
        support = deterministic["force_support"]
        sufficiency = deterministic.get("force_sufficiency") or INSUFFICIENT
        reason = deterministic["reason"]
    elif deterministic["support_status"] == SUPPORTED and deterministic.get("decisive"):
        support, sufficiency = SUPPORTED, SUFFICIENT
        reason = deterministic["reason"]
    elif support is None:
        support = UNRESOLVED
        sufficiency = sufficiency or UNRESOLVED
        reason = deterministic["reason"] if deterministic["support_status"] != UNRESOLVED else (
            "the Evidence/Domain evaluator did not settle this claim"
        )
    else:
        reason = str(verdict.get("reason") or deterministic["reason"])
    if support == CONTRADICTED:
        sufficiency = INSUFFICIENT
    elif support == SUPPORTED and sufficiency not in SUFFICIENCY_VALUES:
        sufficiency = UNRESOLVED
    supporting_refs: list[str] = []
    for ref in (verdict.get("supporting_refs") or []):
        if isinstance(ref, str) and ref not in supporting_refs:
            supporting_refs.append(ref)
    if not supporting_refs:
        for ref in claim.get("evidence_refs") or claim.get("refs") or []:
            anchor_id = ref.get("anchor_id") if isinstance(ref, dict) else ref
            if isinstance(anchor_id, str) and anchor_id in anchors and anchor_id not in supporting_refs:
                supporting_refs.append(anchor_id)
    checks = []
    support_status = SUPPORTED if support == SUPPORTED else (
        CONTRADICTED if support == CONTRADICTED else (
            INSUFFICIENT if support == INSUFFICIENT else UNRESOLVED
        )
    )
    checks.append(_check(
        str(claim.get("claim_id") or ""), "L3", "support", "verified", inputs={
            "statement": claim.get("statement"),
            "deterministic": deterministic.get("results") or [],
            "evaluator": support,
        }, reason=reason,
        support_status=support_status,
    ))
    checks.append(_check(
        str(claim.get("claim_id") or ""), "L4", "sufficiency", "verified" if sufficiency == SUFFICIENT else "unresolved",
        inputs={"support_status": support, "refs": supporting_refs},
        reason=reason,
        sufficiency_status=sufficiency or UNRESOLVED,
    ))
    return {
        "support_status": support,
        "sufficiency_status": sufficiency or UNRESOLVED,
        "reason": reason,
        "supporting_refs": supporting_refs,
        "counter_refs": [ref for ref in (verdict.get("counter_refs") or []) if isinstance(ref, str)],
        "checks": checks,
        "deterministic_rule": deterministic.get("rule"),
        "deterministic_decisive": bool(deterministic.get("decisive")),
    }


def _support_dir(run_dir: Path, snapshot_sha256: str) -> Path:
    return Path(run_dir) / "review" / "support" / (snapshot_sha256 or "no-snapshot")[:16]


def _support_path(run_dir: Path, claim_id: str, snapshot_sha256: str) -> Path:
    safe = hashlib.sha256(claim_id.encode("utf-8")).hexdigest()[:12] + "-" + re.sub(
        r"[^A-Za-z0-9_.-]+", "_", claim_id
    )
    return _support_dir(run_dir, snapshot_sha256) / f"{safe}.json"


def _atomic(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:12]}.tmp")
    with open(tmp, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    try:
        dir_fd = os.open(path.parent, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)


def record_support(
    run_dir: Path | str,
    *,
    claim: dict[str, Any],
    snapshot_sha256: str,
    support_status: str,
    sufficiency_status: str,
    reason: str,
    supporting_refs: list[str] | None = None,
    counter_refs: list[str] | None = None,
    checks: list[dict] | None = None,
    rubric_hash: str | None = None,
    evaluator_source: str = "deterministic",
) -> dict[str, Any]:
    """Publish one immutable L3/L4 record and append its completion event."""
    if support_status not in SUPPORT_VALUES:
        raise SupportError(f"invalid support_status: {support_status}")
    if sufficiency_status not in SUFFICIENCY_VALUES:
        raise SupportError(f"invalid sufficiency_status: {sufficiency_status}")
    run_dir = Path(run_dir)
    claim_id = str(claim.get("claim_id") or "")
    if not claim_id:
        raise SupportError("a support record requires a claim_id")
    content = {
        "schema_version": SUPPORT_SCHEMA_VERSION,
        "rule_version": SUPPORT_RULE_VERSION,
        "claim_id": claim_id,
        "statement_hash": statement_hash(str(claim.get("statement") or "")),
        "snapshot_sha256": snapshot_sha256,
        "support_status": support_status,
        "sufficiency_status": sufficiency_status,
        "reason": reason,
        "supporting_refs": list(supporting_refs or []),
        "counter_refs": list(counter_refs or []),
        "checks": checks or [],
        "rubric_hash": rubric_hash,
        "evaluator_source": evaluator_source,
    }
    support_hash = _sha256(content)
    record = {**content, "support_hash": support_hash}
    path = _support_path(run_dir, claim_id, snapshot_sha256)
    if path.exists():
        existing = json.loads(path.read_text(encoding="utf-8"))
        if existing.get("support_hash") == support_hash and existing == record:
            return existing
        raise SupportError(
            f"claim {claim_id} already has a different L3/L4 record for snapshot "
            f"{snapshot_sha256[:12]}…; a new snapshot is required"
        )
    _atomic(path, record)
    from ..runtime.events import append

    try:
        relative = path.relative_to(run_dir).as_posix()
    except ValueError:
        relative = path.name
    append(
        run_dir / "events.jsonl",
        "CLAIM_SUPPORT_RECORDED",
        {
            "claim_id": claim_id,
            "statement_hash": record["statement_hash"],
            "snapshot_sha256": snapshot_sha256,
            "support_status": support_status,
            "sufficiency_status": sufficiency_status,
            "support_hash": support_hash,
            "artifact_path": relative,
            "evaluator_source": evaluator_source,
        },
        idempotency_key=f"claim-support:{run_dir.name}:{snapshot_sha256}:{claim_id}",
        stream_id=run_dir.name,
        run_id=run_dir.name,
        visibility="private",
    )
    return record


def load_support(
    run_dir: Path | str, claim_id: str, snapshot_sha256: str
) -> dict[str, Any] | None:
    """Read the frozen record, proving it matches its event and its own hash."""
    run_dir = Path(run_dir)
    path = _support_path(run_dir, claim_id, snapshot_sha256)
    if not path.exists():
        return None
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SupportError(f"support record is unreadable: {exc}") from exc
    if not isinstance(record, dict):
        raise SupportError("support record is not an object")
    body = {key: value for key, value in record.items() if key != "support_hash"}
    if record.get("support_hash") != _sha256(body):
        raise SupportError(f"support record {claim_id} does not match its own hash")
    from ..runtime.events import replay

    stream = run_dir / "events.jsonl"
    matched = None
    if stream.exists():
        for event in replay(stream):
            payload = event.event.get("payload") or {}
            if (
                event.event.get("kind") == "CLAIM_SUPPORT_RECORDED"
                and payload.get("claim_id") == claim_id
                and payload.get("snapshot_sha256") == snapshot_sha256
            ):
                matched = payload
    if matched is None:
        raise SupportError(
            f"support record {claim_id} has no CLAIM_SUPPORT_RECORDED event for this snapshot"
        )
    if matched.get("support_hash") != record.get("support_hash"):
        raise SupportError(f"support record {claim_id} does not match its frozen event")
    return record


def support_for_claims(
    run_dir: Path | str, snapshot: dict | None
) -> dict[str, dict]:
    """All readable support records for the reviewed snapshot, keyed by claim id."""
    if not isinstance(snapshot, dict) or not snapshot.get("snapshot_sha256"):
        return {}
    out: dict[str, dict] = {}
    for claim in snapshot.get("claims") or []:
        claim_id = claim.get("claim_id")
        if not isinstance(claim_id, str):
            continue
        try:
            record = load_support(run_dir, claim_id, snapshot["snapshot_sha256"])
        except SupportError:
            raise
        if record is not None:
            out[claim_id] = record
    return out
