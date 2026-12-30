"""WP1 / F-R02: the independent, content-bearing baseline (Baseline v2).

RED (b78a032): ``freeze_baseline`` hashed four strings — task, input snapshot,
rubric, extractor — and nothing else. Two candidates on the same inputs got the
same 32-hex value, but the record contained no business fact, no evidence
reference and no check, so "the baseline agrees with the candidate" could not
be tested. Missing inputs degraded to ``""`` and were still reported as a
frozen baseline.

This module now DERIVES the baseline from the frozen inputs only:

* ``verified_facts`` — deterministic recomputations over the frozen evidence
  (contract terms, payment rows, duplicate-payment and over-cap arithmetic);
* ``expected_checks`` — for every fact, the checks that reconcile the numbers
  its STATEMENT prints against a recomputation from the frozen rows. A check
  built from the same expression that produced the number can never fail; this
  one compares two independent representations (prose vs. raw anchors), so a
  statement that misstates the arithmetic is REJECTED and the baseline turns
  incomplete instead of shipping an unfalsifiable "verified" fact;
* ``risk_hypotheses`` — risks the supplied material can only suggest, never
  prove (e.g. "no approval record was supplied");
* ``evidence_refs`` — real anchor ids from ``evidence/anchors.json``;
* ``coverage_limitations`` / ``unresolved`` — what the input cannot answer.

Candidate material, worker output, identities and oracles are never read here:
the derivation only opens ``task.md``, ``evidence/manifest-summary.json`` and
``evidence/anchors.json``. A model pass is optional, runs at most once, and its
output is recorded as ``proposed_facts`` (unverified) — a model never writes
truth into the baseline.

File mapping (10 §4): the documented ``baseline-v2.json`` artifact is stored as
``review/baseline/baseline.json`` with ``schema_version: 2`` — the existing
path is kept so every current consumer reads ONE authoritative file instead of
two views that could diverge.
"""
from __future__ import annotations

import hashlib
import csv
import json
import math
import os
import re
import uuid
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from ..evidence.checks import (
    CHECK_RULE_VERSION,
    check_decimal_total,
    check_row_amount,
    check_stated_amounts,
    check_text_amount,
)

BASELINE_SCHEMA_VERSION = 2
BASELINE_RULE_VERSION = "arena.review.baseline/2.0"
CONTRACT_RULE_VERSION = "arena.review.contract-terms/1.0"
#: RC08: the generic layer is versioned separately from the domain extractor.
#: A future change to the task/input/coverage rules must move this version so a
#: frozen baseline cannot be silently re-derived with different semantics.
GENERIC_RULE_VERSION = "arena.review.generic-baseline/1.0"

#: Non-semantic fields excluded from the baseline's content identity: its own
#: hash, the freeze timestamp, and the CANDIDATE hash (09 §C: a candidate never
#: changes the shared baseline's identity).
_BASELINE_HASH_EXCLUDED = ("baseline_hash", "frozen_at", "candidate_hash")

_CONTRACT_FILE_MARKERS = ("contract", "agreement", "合同")
_APPROVAL_FILE_MARKERS = ("approval", "approve", "审批")
_PAYABLE_ONCE_MARKERS = ("仅", "一次", "单次", "once", "only", "single", "sole")
_APPROVED_MARKERS = ("审批通过", "已批准", "已审批", "approved", "approval granted")
_MONEY_RE = re.compile(r"(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+)\.(\d{2})(?!\d)")
_CONTRACT_ID_RE = re.compile(r"(?<![A-Za-z0-9])C(\d{1,4})(?![0-9])")

_ID_COLUMNS = ("id", "payment_id", "entry_id", "row_id")
_AMOUNT_COLUMNS = ("amount", "amount_cny", "amount_usd", "paid_amount", "金额")
_CONTRACT_COLUMNS = ("contract", "contract_id", "合同")
_INVOICE_COLUMNS = ("invoice", "invoice_id", "发票")
_STATUS_COLUMNS = ("payment_status", "status", "状态")

#: A payment whose status carries one of these did NOT leave the account. The
#: English and Chinese markers are both matched case-insensitively.
_UNPAID_MARKERS = ("refund", "void", "cancel", "revers", "退回", "冲销", "作废", "撤销", "取消")


def _canonical(payload: Any) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _money(text: Any) -> Decimal | None:
    """First currency amount (two decimals) in a line, or None — never guessed."""
    if not isinstance(text, str):
        return None
    match = _MONEY_RE.search(text)
    if match is None:
        return None
    try:
        return Decimal(f"{match.group(1).replace(',', '')}.{match.group(2)}")
    except InvalidOperation:
        return None


def _contract_id(text: Any) -> str | None:
    if not isinstance(text, str):
        return None
    match = _CONTRACT_ID_RE.search(text)
    return f"C{match.group(1)}" if match else None


def _money_text(value: Decimal) -> str:
    return f"{value.quantize(Decimal('0.01')):.2f}"


def _row_key(anchor: dict) -> tuple[int, str]:
    row_id = str((anchor.get("locator_payload") or {}).get("row_id") or "")
    digits = re.sub(r"\D", "", row_id)
    return (int(digits) if digits else 0, row_id)


def _load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _anchors_by_path(anchors: dict[str, Any]) -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = {}
    for anchor in anchors.values():
        if not isinstance(anchor, dict):
            continue
        payload = anchor.get("locator_payload") or {}
        path = payload.get("path")
        if not isinstance(path, str):
            continue
        grouped.setdefault(path, []).append(anchor)
    for items in grouped.values():
        items.sort(
            key=lambda item: (
                int((item.get("locator_payload") or {}).get("line_start") or 0),
                _row_key(item),
            )
        )
    return grouped


def _is_contract_file(path: str) -> bool:
    stem = Path(path).stem.lower()
    return any(marker in stem for marker in _CONTRACT_FILE_MARKERS)


def _is_approval_file(path: str) -> bool:
    stem = Path(path).stem.lower()
    return any(marker in stem for marker in _APPROVAL_FILE_MARKERS)


def _column(columns: list[str], aliases: tuple[str, ...]) -> str | None:
    lowered = {column.strip().lower(): column for column in columns}
    for alias in aliases:
        if alias in lowered:
            return lowered[alias]
    return None


def _derive_contract_terms(anchors_by_path: dict[str, list[dict]]) -> tuple[dict[str, dict], list[str]]:
    """Contract id -> agreed amount, from contract-named text files only.

    Restricting to contract-named files is deliberate: a payment note that
    mentions "C01 5,000.00" is a payment, not a contract cap. If no contract
    file exists the baseline records the limitation instead of inventing one.
    """
    terms: dict[str, dict] = {}
    limitations: list[str] = []
    contract_files = [path for path in sorted(anchors_by_path) if _is_contract_file(path)]
    if not contract_files:
        limitations.append("no contract-named file was supplied; contract terms are unresolved")
        return terms, limitations
    for path in contract_files:
        for anchor in anchors_by_path[path]:
            line = anchor.get("excerpt_or_value")
            contract_id = _contract_id(line)
            amount = _money(line)
            if contract_id is None or amount is None or contract_id in terms:
                continue
            terms[contract_id] = {
                "contract_id": contract_id,
                "amount": amount,
                "payable_once": any(marker in str(line).lower() for marker in _PAYABLE_ONCE_MARKERS),
                "statement": str(line).strip(),
                "anchor_id": anchor.get("anchor_id"),
                "relative_path": path,
            }
    if not terms:
        limitations.append("contract-named files were supplied but no contract amount could be read")
    return terms, limitations


def _derive_payments(
    anchors_by_path: dict[str, list[dict]], files: list[dict]
) -> tuple[list[dict], list[str]]:
    """Payment rows from every parsed CSV, mapped through its real columns."""
    payments: list[dict] = []
    limitations: list[str] = []
    for record in files:
        if record.get("type") != "csv" or record.get("parse_status") != "parsed":
            continue
        relative_path = record.get("relative_path")
        columns = [str(column) for column in (record.get("columns") or [])]
        if not relative_path or not columns:
            continue
        amount_column = _column(columns, _AMOUNT_COLUMNS)
        if amount_column is None:
            limitations.append(f"{relative_path}: no amount column recognised; rows are not counted")
            continue
        contract_column = _column(columns, _CONTRACT_COLUMNS)
        invoice_column = _column(columns, _INVOICE_COLUMNS)
        id_column = _column(columns, _ID_COLUMNS)
        status_column = _column(columns, _STATUS_COLUMNS)
        for anchor in anchors_by_path.get(relative_path, []):
            # CR-027: anchors are serialized with csv.writer — parse them back
            # with csv.reader, not a naive split(","). A quoted cell that
            # contains a comma split at the wrong positions and every such
            # row was silently skipped as "width mismatch".
            excerpt = str(anchor.get("excerpt_or_value") or "")
            try:
                cells = next(csv.reader([excerpt])) if excerpt else []
            except (csv.Error, StopIteration):
                cells = []
            if len(cells) != len(columns):
                limitations.append(f"{relative_path}: a row did not match the header width and was skipped")
                continue
            row = dict(zip(columns, (cell.strip() for cell in cells)))
            try:
                amount = Decimal(row[amount_column].replace(",", ""))
            except (InvalidOperation, ValueError):
                limitations.append(f"{relative_path}: a non-decimal amount was skipped")
                continue
            payments.append(
                {
                    "row_id": row.get(id_column) if id_column else (anchor.get("locator_payload") or {}).get("row_id"),
                    "amount": amount,
                    "contract": row.get(contract_column) if contract_column else None,
                    "invoice": row.get(invoice_column) if invoice_column else None,
                    "status": row.get(status_column) if status_column else None,
                    "anchor_id": anchor.get("anchor_id"),
                    "relative_path": relative_path,
                    "row_text": str(anchor.get("excerpt_or_value") or ""),
                    "amount_column_index": columns.index(amount_column),
                }
            )
    if not payments:
        limitations.append("no parsed payment rows were found; monetary facts are unresolved")
    return payments, limitations


def _derive_input_checks(
    terms: dict[str, dict], payments: list[dict]
) -> tuple[dict[str, dict], list[str]]:
    """``expected_checks`` — the evidence-level checks a fact must survive.

    This runs BEFORE the facts and reads only the raw frozen material: each
    contract line must actually state the amount attributed to it, and each
    payment row must actually carry the amount attributed to it in the column
    the parse claims to have used. Those are independent of the arithmetic that
    builds a fact, so they can falsify it — which is exactly what a copy of the
    fact's own checks could never do.
    """
    checks: dict[str, dict] = {}
    limitations: list[str] = []
    for contract_id in sorted(terms):
        term = terms[contract_id]
        check = check_text_amount(
            claim_id=f"term:{contract_id}",
            text=str(term.get("statement") or ""),
            expected=term["amount"],
        )
        checks[f"term:{contract_id}"] = check
    for payment in payments:
        row_id = payment.get("row_id")
        if not row_id:
            limitations.append("a payment row had no id; its amount could not be attributed")
            continue
        check = check_row_amount(
            claim_id=f"row:{row_id}",
            row_text=str(payment.get("row_text") or ""),
            column_index=int(payment.get("amount_column_index") or 0),
            expected=payment["amount"],
        )
        checks[f"row:{row_id}"] = check
    return checks, limitations


def _fact(
    *,
    fact_id: str,
    kind: str,
    statement: str,
    amount: Decimal | None,
    evidence_refs: list[Any],
    checks: list[dict],
    subject: str,
    status: str = "verified",
) -> dict:
    return {
        "fact_id": fact_id,
        "kind": kind,
        "statement": statement,
        "amount_decimal": _money_text(amount) if amount is not None else None,
        "subject": subject,
        "evidence_refs": [ref for ref in evidence_refs if isinstance(ref, str)],
        "check_ids": [check["check_id"] for check in checks],
        "checks": checks,
        "status": status,
    }


def _is_paid(status: Any) -> bool:
    """Whether a payment row's status means the money actually left.

    F12: the status column was parsed and then never applied, so a ``refunded``
    or ``void`` row with a positive amount was summed as if it had been paid and
    could manufacture a "verified" duplicate or over-cap fact. Only an explicit
    non-paid marker is excluded — an unrecognised status stays counted (and is
    reported as a limitation by the caller), because silently dropping a row
    would understate the payments instead.
    """
    if status is None:
        return True
    text = str(status).strip().lower()
    if not text:
        return True
    return not any(marker in text for marker in _UNPAID_MARKERS)


def _derive_facts(
    terms: dict[str, dict], payments: list[dict], input_checks: dict[str, dict] | None = None
) -> tuple[list[dict], list[str]]:
    """Verified facts: anomalies AND the reconciliations that clear a contract.

    Two shapes, both real business facts derived from the frozen rows:

    * ``duplicate_payment`` / ``contract_cap_exceeded`` — the anomaly;
    * ``contract_reconciled`` — the contract was paid exactly what it owes.
      Without this, "no findings" is unrepresentable: ``verified_facts`` would
      only ever hold anomalies, so a clean ledger could never reach
      ``content_status: complete`` and every review of clean input would be
      permanently un-freezable. The spec's "an empty value cannot be marked
      PASS" targets empty INPUTS, not the absence of anomalies.

    Each fact carries a check that reconciles the amounts its STATEMENT prints
    against a recomputation from the frozen rows — an independent
    representation, so a misstated fact is rejected rather than "verified".

    ``input_checks`` are evidence-level checks derived from the raw frozen
    material BEFORE any arithmetic ran. A fact inherits them and can only be
    ``verified`` when all of them verify, so a fact whose source row or
    contract line disagrees with the frozen material is recorded as
    ``rejected`` and turns the baseline incomplete.
    """
    facts: list[dict] = []
    limitations: list[str] = []
    input_checks = input_checks or {}
    by_contract: dict[str, list[dict]] = {}
    for payment in payments:
        if not payment.get("contract"):
            continue
        if not _is_paid(payment.get("status")):
            # F12: a refunded/void row is not money paid. Summing it could
            # manufacture a duplicate or over-cap fact that never happened.
            limitations.append(
                f"{payment.get('row_id') or '?'} has status {payment.get('status')!r} "
                "and was not counted as paid"
            )
            continue
        by_contract.setdefault(str(payment["contract"]), []).append(payment)

    def _support(contract_id: str, rows: list[dict]) -> tuple[list[dict], str]:
        """The input checks backing a fact, and the status they permit."""
        keys = [f"term:{contract_id}"] + [f"row:{row['row_id']}" for row in rows if row.get("row_id")]
        found = [input_checks[key] for key in keys if key in input_checks]
        if any(check["status"] != "verified" for check in found):
            return found, "rejected"
        return found, "verified"

    for contract_id in sorted(by_contract):
        rows = by_contract[contract_id]
        term = terms.get(contract_id)
        total = sum((row["amount"] for row in rows), Decimal("0"))
        if term is None:
            limitations.append(
                f"{contract_id}: payments exist but no contract term was found; cap arithmetic is unresolved"
            )
            continue
        term_amount: Decimal = term["amount"]
        # Same contract AND same invoice paid more than once against a
        # single-payment obligation is the duplicate-payment pattern. Equal
        # amounts on different invoices are never treated as duplicates.
        grouped: dict[str, list[dict]] = {}
        for row in rows:
            if row.get("invoice"):
                grouped.setdefault(str(row["invoice"]), []).append(row)
        duplicate_reported = False
        for invoice in sorted(grouped):
            group = grouped[invoice]
            if len(group) < 2 or not term["payable_once"]:
                continue
            group_total = sum((row["amount"] for row in group), Decimal("0"))
            excess = group_total - term_amount
            if excess <= 0:
                continue
            duplicate_reported = True
            ids = "、".join(str(row.get("row_id") or "?") for row in group)
            statement = (
                f"{contract_id} 合同约定该发票仅应支付 {_money_text(term_amount)} 元；"
                f"{ids} 均对应 {invoice}，实际支付合计 {_money_text(group_total)} 元，"
                f"超出应付金额 {_money_text(excess)} 元。"
            )
            support, status = _support(contract_id, group)
            amount_check = check_stated_amounts(
                claim_id=f"duplicate:{contract_id}:{invoice}",
                statement=statement,
                expected_amounts=[term_amount, group_total, excess],
            )
            facts.append(
                _fact(
                    fact_id=f"F-DUP-{contract_id}-{invoice}",
                    kind="duplicate_payment",
                    statement=statement,
                    amount=excess,
                    evidence_refs=[term["anchor_id"], *(row.get("anchor_id") for row in group)],
                    checks=[*support, amount_check],
                    subject=f"{contract_id}/{invoice}",
                    status=status if amount_check["status"] == "verified" else "rejected",
                )
            )
        if duplicate_reported:
            continue
        excess = total - term_amount
        if excess > 0:
            statement = (
                f"{contract_id} 合同约定最高支付金额 {_money_text(term_amount)} 元，"
                f"未见合同变更，实际支付 {_money_text(total)} 元，"
                f"超出上限 {_money_text(excess)} 元。"
            )
            support, status = _support(contract_id, rows)
            amount_check = check_stated_amounts(
                claim_id=f"cap:{contract_id}",
                statement=statement,
                expected_amounts=[term_amount, total, excess],
            )
            facts.append(
                _fact(
                    fact_id=f"F-CAP-{contract_id}",
                    kind="contract_cap_exceeded",
                    statement=statement,
                    amount=excess,
                    evidence_refs=[term["anchor_id"], *(row.get("anchor_id") for row in rows)],
                    checks=[*support, amount_check],
                    subject=contract_id,
                    status=status if amount_check["status"] == "verified" else "rejected",
                )
            )
            continue
        # Paid exactly what the contract owes, with no duplicate pattern: this
        # contract RECONCILES. Recording it keeps "nothing wrong here" a fact
        # of the material instead of an empty list.
        statement = (
            f"{contract_id} 合同约定支付 {_money_text(term_amount)} 元，"
            f"实际支付 {_money_text(total)} 元，未发现超额或重复支付。"
        )
        support, status = _support(contract_id, rows)
        amount_check = check_stated_amounts(
            claim_id=f"reconciled:{contract_id}",
            statement=statement,
            expected_amounts=[term_amount, total],
        )
        facts.append(
            _fact(
                fact_id=f"F-REC-{contract_id}",
                kind="contract_reconciled",
                statement=statement,
                amount=Decimal("0.00"),
                evidence_refs=[term["anchor_id"], *(row.get("anchor_id") for row in rows)],
                checks=[*support, amount_check],
                subject=contract_id,
                status=status if amount_check["status"] == "verified" else "rejected",
            )
        )
    return facts, limitations


def _derive_risks(
    payments: list[dict], anchors_by_path: dict[str, list[dict]]
) -> tuple[list[dict], list[str], list[str]]:
    """Risks the supplied material can suggest but cannot establish as fact.

    An absent approval record is a DOCUMENTATION GAP, never proof that no
    approval happened (FP-X2 must stay a false claim).

    F-R02 (independent review finding): a gap may only be raised for a contract
    the approval material actually speaks to. Two legitimate shapes:

    * the contract is NAMED in the approval material and carries no approval
      marker -> gap backed by the sentences that name it;
    * the approval material is an ENUMERATION of approvals (>=2 distinct paid
      contracts carry an approval marker) and omits this contract -> gap backed
      by the enumeration itself (the list that leaves it out).

    Anything else is a COVERAGE LIMITATION, not a per-contract risk: borrowing a
    sentence about another contract as evidence for this one is exactly the
    "citation exists != supports" failure, so it is never done.
    """
    risks: list[dict] = []
    limitations: list[str] = []
    unresolved: list[str] = []
    approval_files = [path for path in sorted(anchors_by_path) if _is_approval_file(path)]
    paid_contracts = sorted({str(payment["contract"]) for payment in payments if payment.get("contract")})
    if not paid_contracts:
        return risks, limitations, unresolved
    if not approval_files:
        # Nothing in the supplied set addresses approval at all: one honest
        # document-level gap, never a per-contract claim about any of them.
        limitations.append("no approval record file was supplied")
        risks.append(
            {
                "risk_id": "R-APPROVAL-MISSING",
                "kind": "documentation_gap",
                "statement": (
                    "本次资料未提供任何审批记录，无法核对付款审批情况，"
                    "不足以认定实际未经审批，需进一步核实。"
                ),
                "evidence_refs": [],
                "status": "unresolved",
                "limitations": ["absence of a record in the supplied set is not proof of absence"],
            }
        )
        unresolved.append("no approval record file was supplied for any contract")
        return risks, limitations, unresolved

    approval_anchors = [anchor for path in approval_files for anchor in anchors_by_path[path]]
    mentioning_by_contract: dict[str, list[dict]] = {}
    approved_contracts: set[str] = set()
    # F18: an enumeration is a DOCUMENT that lists approvals. Counting approved
    # contracts across the whole anchor pool let two independent one-line notes
    # ("C01 approved", "C02 approved") masquerade as a list that "omits" C04 —
    # and the risk then cited both notes as proof of omission. An enumeration
    # must live in ONE approval document that approves >=2 contracts.
    approved_contracts_by_file: dict[str, set[str]] = {}
    for contract_id in paid_contracts:
        mentioning = [
            anchor
            for anchor in approval_anchors
            if contract_id in str(anchor.get("excerpt_or_value") or "")
        ]
        mentioning_by_contract[contract_id] = mentioning
        for anchor in mentioning:
            if not any(
                marker in str(anchor.get("excerpt_or_value") or "").lower()
                for marker in _APPROVED_MARKERS
            ):
                continue
            approved_contracts.add(contract_id)
            path = str((anchor.get("locator_payload") or {}).get("path") or "")
            approved_contracts_by_file.setdefault(path, set()).add(contract_id)

    # An approval LIST records approvals for several contracts in one document;
    # omitting one from such a list is a real, citable gap.
    enumerating_files = {
        path for path, contracts in approved_contracts_by_file.items() if len(contracts) >= 2
    }
    enumeration = bool(enumerating_files)
    enumeration_anchors = [
        anchor
        for contract_id in sorted(approved_contracts)
        for anchor in mentioning_by_contract.get(contract_id, [])
        if str((anchor.get("locator_payload") or {}).get("path") or "") in enumerating_files
        and any(marker in str(anchor.get("excerpt_or_value") or "").lower() for marker in _APPROVED_MARKERS)
    ]

    for contract_id in paid_contracts:
        mentioning = mentioning_by_contract[contract_id]
        if mentioning:
            if contract_id in approved_contracts:
                continue
            statement = (
                f"所提供资料中未见 {contract_id} 的审批记录，"
                "不足以认定实际未经审批，需进一步核实。"
            )
            evidence = mentioning
        elif enumeration:
            statement = (
                f"所提供审批记录清单未包含 {contract_id}，"
                "不足以认定实际未经审批，需进一步核实。"
            )
            evidence = enumeration_anchors
        else:
            # The approval material neither names this contract nor forms an
            # enumeration: a coverage limit, never a risk with borrowed evidence.
            limitations.append(
                f"审批资料未涉及 {contract_id}，无法据现有资料判断其审批情况"
            )
            continue
        risks.append(
            {
                "risk_id": f"R-APPROVAL-{contract_id}",
                "kind": "documentation_gap",
                "statement": statement,
                "evidence_refs": [
                    anchor.get("anchor_id")
                    for anchor in evidence
                    if isinstance(anchor.get("anchor_id"), str)
                ][:20],
                "status": "unresolved",
                "limitations": ["absence of a record in the supplied set is not proof of absence"],
            }
        )
        unresolved.append(f"{contract_id}: approval record not present in the supplied material")
    return risks, limitations, unresolved


def _rubric_hash(rubric: dict[str, Any]) -> str:
    """The ONE rubric hash every artefact uses (32 hex, per the v1 id width).

    F11: ``claims._rubric_hash`` produced 64 hex for the identical rubric, so a
    snapshot's ``rubric_hash`` never matched the baseline's and an auditor
    chaining hashes hit a false mismatch. This is the single definition;
    ``claims`` imports it rather than re-deriving its own.
    """
    return _sha256_hex(_canonical(rubric))[:32]


def _rubric_for_run(run_dir: Path) -> dict[str, Any]:
    """The rubric this run's baseline was derived with.

    The workspace type is the only input ``build_rubric`` takes, so reading it
    from the manifest reproduces exactly the rubric the frozen baseline bound
    its ``rubric_hash`` to.
    """
    from .rubric import build_rubric

    manifest = _load_json(Path(run_dir) / "manifest.json")
    workspace_type = str((manifest or {}).get("workspace_type") or "Document")
    return build_rubric(workspace_type)


def _derived_input_hash(summary: dict, files: list[dict]) -> str:
    """A real hash of the frozen input manifest (never an empty placeholder)."""
    if not summary or not files:
        return ""
    return _sha256_hex(
        _canonical(
            {
                "input_snapshot_id": summary.get("input_snapshot_id"),
                "extractor_version": summary.get("extractor_version"),
                "files": sorted(
                    (str(record.get("relative_path")), str(record.get("sha256"))) for record in files
                ),
            }
        )
    )


_TASK_EXCERPT_LIMIT = 4000
_ACCEPTANCE_HEADING_RE = re.compile(
    r"(验收|acceptance|accept criteria|completion criteria|完成标准|要求)", re.IGNORECASE
)
_BULLET_RE = re.compile(r"^\s*(?:[-*+]|\d{1,3}[.)、])\s+(.+?)\s*$")
_REQUIREMENT_MARKER_RE = re.compile(
    r"(必须|须|不得|应当|应|需要|must|shall|should|required|acceptance|验收)", re.IGNORECASE
)
_BUILD_HEAD_RE = re.compile(r"^[0-9a-f]{40}$")


def _read_text_bounded(path: Path, cap: int = 256 * 1024) -> tuple[str, bool]:
    """Read at most ``cap`` bytes; never pull an unbounded task into memory."""
    try:
        with path.open("rb") as handle:
            data = handle.read(cap + 1)
    except OSError:
        return "", False
    return data[:cap].decode("utf-8", errors="replace"), len(data) > cap


def _task_requirements(task_text: str) -> list[dict[str, str]]:
    """Extract the task's own acceptance requirements, deterministically.

    These are the ONLY statement-level propositions the generic layer knows
    before any candidate exists. They stay ``pending``: the baseline has no
    candidate content to check them against, so they can never be reported as
    verified facts or as findings.
    """
    requirements: list[dict[str, str]] = []
    seen: set[str] = set()

    def _add(statement: str) -> None:
        statement = statement.strip().strip("`").strip()
        if not statement or statement in seen:
            return
        seen.add(statement)
        requirements.append({
            "requirement_id": f"REQ-{len(requirements) + 1:03d}",
            "statement": statement,
            "source": "task.md",
            "status": "pending",
        })

    in_section = False
    section_level = 0
    for line in task_text.splitlines():
        heading = re.match(r"^(#{1,6})\s+(.+?)\s*$", line)
        if heading:
            level = len(heading.group(1))
            if _ACCEPTANCE_HEADING_RE.search(heading.group(2)):
                in_section = True
                section_level = level
            elif in_section and level <= section_level:
                in_section = False
            continue
        if not in_section:
            continue
        bullet = _BULLET_RE.match(line)
        if bullet:
            _add(bullet.group(1))
    if requirements:
        return requirements[:50]
    # No headed section: only explicit requirement-marked bullets qualify.
    for line in task_text.splitlines():
        bullet = _BULLET_RE.match(line)
        if bullet and _REQUIREMENT_MARKER_RE.search(bullet.group(1)):
            _add(bullet.group(1))
    return requirements[:50]


def _generic_task(task_text: str, task_hash: str, truncated: bool) -> dict[str, Any]:
    requirements = _task_requirements(task_text)
    return {
        "sha256": task_hash,
        "excerpt": task_text[:_TASK_EXCERPT_LIMIT],
        "truncated": truncated,
        "requirements": requirements,
    }


def _generic_inputs(
    files: list[dict], anchors_by_path: dict[str, list[dict]], *, total_anchors: int = 0
) -> tuple[list[dict], list[dict], dict, list[str]]:
    """Inventory + deterministic input facts + format coverage.

    A parsed file with a frozen hash is a real verified baseline fact even when
    the task has no financial content and the material contains no anomaly.
    That is what makes "reviewed the memo, found nothing" representable without
    pretending a finding exists.
    """
    inputs: list[dict] = []
    facts: list[dict] = []
    limitations: list[str] = []
    formats: set[str] = set()
    unsupported: list[str] = []
    anchor_total = 0
    for record in sorted(files, key=lambda item: str(item.get("relative_path") or "")):
        path = str(record.get("relative_path") or "")
        anchors = anchors_by_path.get(path, [])
        anchor_ids = [str(anchor.get("anchor_id")) for anchor in anchors if anchor.get("anchor_id")]
        anchor_total += len(anchor_ids)
        parsed = record.get("parse_status") == "parsed"
        entry = {
            "file_id": record.get("file_id"),
            "relative_path": path,
            "sha256": record.get("sha256"),
            "format": record.get("type"),
            "parse_status": record.get("parse_status"),
            "anchor_count": len(anchor_ids),
        }
        inputs.append(entry)
        if parsed:
            formats.add(str(record.get("type") or "text"))
            facts.append({
                "fact_id": f"input:{record.get('file_id') or path}",
                "kind": "input_inventory",
                "statement": (
                    f"输入文件 {path} 已冻结（sha256 {record.get('sha256')}，"
                    f"格式 {record.get('type')}），并在输入快照中产生 {len(anchor_ids)} 个可定位锚点。"
                ),
                "file_id": record.get("file_id"),
                "relative_path": path,
                "format": record.get("type"),
                "anchor_count": len(anchor_ids),
                "evidence_refs": anchor_ids[:20],
                "status": "verified",
            })
            if not anchor_ids:
                limitations.append(f"{path}: parsed but produced no locatable evidence anchor")
        else:
            unsupported.append(path)
            limitations.append(
                f"{path}: parse_status={record.get('parse_status')} (the file contributes no anchor)"
            )
    coverage = {
        "file_count": len(files),
        "parsed_files": len(files) - len(unsupported),
        "formats": sorted(formats),
        "unsupported_files": unsupported,
        # A fixture/legacy snapshot may carry anchors without a path mapping;
        # the frozen snapshot still HAS locatable evidence, so coverage counts
        # the real anchor dictionary size, never a fabricated per-file mapping.
        "anchor_count": max(anchor_total, total_anchors),
    }
    return inputs, facts, coverage, limitations


def _slot_by_worker(run_dir: Path | None) -> dict[str, str]:
    """Invert progress-map.json (slot -> worker) into worker -> public slot."""
    if run_dir is None:
        return {}
    mapping = _load_json(Path(run_dir) / "progress-map.json")
    if not isinstance(mapping, dict):
        return {}
    inverted: dict[str, str] = {}
    for slot, worker_id in mapping.items():
        if isinstance(slot, str) and slot and isinstance(worker_id, str) and worker_id:
            inverted[worker_id] = slot
    return inverted


def _anonymous_acceptance_ref(worker_id: str) -> str:
    """Deterministic opaque ref for a worker with no public slot mapping."""
    import hashlib as _hashlib

    return "attempt-" + _hashlib.sha256(worker_id.encode("utf-8")).hexdigest()[:12]


def _build_acceptance_results(
    manifest: dict[str, Any], run_dir: Path | None = None,
) -> dict[str, dict[str, Any]]:
    """Post-run acceptance results, keyed by ANONYMOUS identity (CR-004).

    The raw ``worker_id`` is blind candidate identity: it never keys content a
    judge sees. The public slot from ``progress-map.json`` is used when
    available; otherwise a deterministic opaque ref keeps the entry listable
    without disclosing which agent it belongs to.
    """
    results: dict[str, dict[str, Any]] = {}
    workers = manifest.get("workers")
    if not isinstance(workers, dict):
        return results
    slots = _slot_by_worker(run_dir)
    for worker_id in sorted(workers):
        worker = workers[worker_id]
        if not isinstance(worker, dict):
            continue
        verification = worker.get("postrun_verification")
        if not isinstance(verification, dict):
            continue
        key = slots.get(worker_id) or _anonymous_acceptance_ref(worker_id)
        results[key] = {
            "status": verification.get("status"),
            "passed": verification.get("passed"),
            "returncode": verification.get("returncode"),
            "argv_id": verification.get("argv_id"),
            "stdout_hash": verification.get("stdout_hash"),
            "isolated_post_run": verification.get("isolated_post_run"),
        }
    return results


def _generic_build(
    manifest: dict[str, Any], task_hash: str, run_dir: Path | None = None,
) -> dict[str, Any]:
    """The Build baseline: frozen spec + source HEAD + acceptance plan/results.

    A Build task has no invoices or contracts.  Its evidence is the immutable
    spec (``task.md``), the pinned source HEAD, and the frozen acceptance
    command with the per-candidate post-run results — all read from the run
    manifest, never from worker prose.
    """
    input_manifest = manifest.get("input_manifest")
    if not isinstance(input_manifest, dict):
        input_manifest = {}
    source_head = str(input_manifest.get("head") or manifest.get("source_head") or "")
    config = manifest.get("config")
    if not isinstance(config, dict):
        config = {}
    acceptance_argv = config.get("acceptance_argv")
    if not isinstance(acceptance_argv, list) or not acceptance_argv:
        acceptance_argv = []
    acceptance_argv = [str(part) for part in acceptance_argv]
    results = _build_acceptance_results(manifest, run_dir)
    clean = input_manifest.get("clean")
    checks = [
        {
            "check_id": "build:spec",
            "layer": "L2",
            "status": "verified" if task_hash else "unverified",
            "detail": "task.md is the frozen build spec",
        },
        {
            "check_id": "build:source_head",
            "layer": "L2",
            "status": "verified" if _BUILD_HEAD_RE.match(source_head) else "unverified",
            "detail": f"source HEAD pinned to {source_head or '<missing>'}",
        },
        {
            "check_id": "build:acceptance_plan",
            "layer": "L2",
            "status": "verified" if acceptance_argv else "unverified",
            "detail": "an independent acceptance command is configured",
        },
        {
            "check_id": "build:acceptance_result",
            "layer": "L2",
            "status": "verified" if results else "unverified",
            "detail": "post-run isolated acceptance results exist",
        },
    ]
    return {
        "rule_version": GENERIC_RULE_VERSION,
        "spec_sha256": task_hash,
        "source_head": source_head,
        "source_clean": clean,
        "source_status": input_manifest.get("status"),
        "acceptance_required": True,
        "acceptance_argv": acceptance_argv,
        "acceptance_fixture_dir": config.get("acceptance_fixture_dir"),
        "acceptance_results": results,
        "checks": checks,
    }


def _generic_baseline(
    run_dir: Path,
    *,
    manifest: dict[str, Any],
    files: list[dict],
    anchors_by_path: dict[str, list[dict]],
    task_hash: str,
    rubric: dict[str, Any] | None,
    total_anchors: int = 0,
) -> dict[str, Any]:
    task_text, truncated = _read_text_bounded(run_dir / "task.md")
    computed = _sha256_hex(task_text) if task_text else ""
    effective_task_hash = task_hash or computed
    limitations: list[str] = []
    if task_hash and computed and task_hash != computed:
        limitations.append("the supplied task hash does not match task.md")
    inputs, facts, coverage, input_limitations = _generic_inputs(
        files, anchors_by_path, total_anchors=total_anchors
    )
    limitations.extend(input_limitations)
    requirements = _task_requirements(task_text)
    pending_checks = [
        {
            "check_id": f"requirement:{requirement['requirement_id']}",
            "layer": "requirement",
            "claim_id": requirement["requirement_id"],
            "statement": requirement["statement"],
            "status": "unverified",
            "source": "task.md",
        }
        for requirement in requirements
    ]
    unknowns: list[str] = []
    if requirements:
        unknowns.append("no candidate content has been checked against the task requirements yet")
    if coverage["parsed_files"] and not coverage["anchor_count"]:
        unknowns.append("parsed input produced no locatable evidence anchor")
    workspace_type = str(manifest.get("workspace_type") or "Document")
    pack = manifest.get("pack") if isinstance(manifest.get("pack"), dict) else None
    generic: dict[str, Any] = {
        "rule_version": GENERIC_RULE_VERSION,
        "task": _generic_task(task_text, effective_task_hash, truncated),
        "inputs": inputs,
        "format_coverage": coverage,
        "verified_facts": facts,
        "pending_checks": pending_checks,
        "applicable_rules": {
            "rubric_hash": _rubric_hash(rubric) if rubric is not None else "",
            "pack_id": (pack or {}).get("pack_id"),
            "pack_hash": (pack or {}).get("pack_hash"),
        },
        "unknowns": unknowns,
        "coverage_limitations": list(limitations),
    }
    if workspace_type == "Build":
        generic["build"] = _generic_build(manifest, effective_task_hash, run_dir)
    return generic


def derive_baseline(
    run_dir: Path | str,
    *,
    rubric: dict[str, Any] | None = None,
    task_hash: str = "",
    input_snapshot_hash: str = "",
    extractor_version: str = "",
) -> dict[str, Any]:
    """Derive Baseline v2 content from the FROZEN inputs only.

    Returns the content dict (no hash, no candidate, no timestamp) so it can be
    hashed canonically and compared across candidates.

    RC08 adds the independent ``generic_baseline`` layer.  The domain extractor
    below (contracts / payments / approvals) is now an OPTIONAL component: a
    normal policy, code or Build task derives a complete baseline from the
    frozen task content, input inventory/format coverage and acceptance
    evidence without it.  Completeness means "the input was really captured and
    the checks that can be run on it did run" — NOT "an anomaly was found".
    """
    run_dir = Path(run_dir)
    manifest = _load_json(run_dir / "manifest.json")
    if not isinstance(manifest, dict):
        manifest = {}
    workspace_type = str(manifest.get("workspace_type") or "Document")
    summary = _load_json(run_dir / "evidence" / "manifest-summary.json")
    anchors_doc = _load_json(run_dir / "evidence" / "anchors.json")
    has_evidence = isinstance(summary, dict) and isinstance(anchors_doc, dict)

    files: list[dict] = []
    anchors_by_path: dict[str, list[dict]] = {}
    if has_evidence:
        files = [record for record in (summary.get("files") or []) if isinstance(record, dict)]
        anchors_by_path = _anchors_by_path(anchors_doc)

    generic = _generic_baseline(
        run_dir,
        manifest=manifest,
        files=files,
        anchors_by_path=anchors_by_path,
        task_hash=task_hash,
        rubric=rubric,
        total_anchors=len(anchors_doc) if isinstance(anchors_doc, dict) else 0,
    )

    if not has_evidence and workspace_type != "Build":
        # A Document task with no frozen evidence snapshot has nothing to
        # review.  Keep the original honest marker; the generic layer still
        # records the task text/requirements and the missing coverage.
        return {
            "schema_version": BASELINE_SCHEMA_VERSION,
            "rule_version": BASELINE_RULE_VERSION,
            "contract_rule_version": CONTRACT_RULE_VERSION,
            "check_rule_version": CHECK_RULE_VERSION,
            "generic_rule_version": GENERIC_RULE_VERSION,
            "task_hash": generic["task"]["sha256"],
            "input_snapshot_hash": input_snapshot_hash,
            "input_snapshot_id": None,
            "rubric_hash": _rubric_hash(rubric) if rubric is not None else "",
            "extractor_version": extractor_version,
            "verified_facts": [],
            "expected_checks": [],
            "risk_hypotheses": [],
            "evidence_refs": [],
            "coverage_limitations": ["no frozen evidence snapshot exists for this run"]
            + generic["coverage_limitations"],
            "unresolved": ["the baseline cannot be derived without a frozen evidence snapshot"],
            "sources": {"files": []},
            "generic_baseline": generic,
            "content_status": "incomplete:no_frozen_evidence",
            "complete": False,
        }

    extractor = extractor_version or (str(summary.get("extractor_version") or "") if has_evidence else "")
    input_snapshot_id = str(summary.get("input_snapshot_id") or "") if has_evidence else ""
    if not input_snapshot_hash and has_evidence:
        # The caller's empty string is NOT a valid input hash (the RED defect):
        # derive the real one from the frozen manifest when it is available.
        input_snapshot_hash = _derived_input_hash(summary, files)

    if has_evidence:
        terms, term_limitations = _derive_contract_terms(anchors_by_path)
        payments, payment_limitations = _derive_payments(anchors_by_path, files)
        input_checks, input_limitations = _derive_input_checks(terms, payments)
        facts, fact_limitations = _derive_facts(terms, payments, input_checks)
        risks, risk_limitations, unresolved = _derive_risks(payments, anchors_by_path)
    else:
        term_limitations = []
        payment_limitations = []
        input_limitations = []
        fact_limitations = []
        facts = []
        input_checks = {}
        risks = []
        risk_limitations = []
        unresolved = []

    coverage: list[str] = []
    for record in files:
        if record.get("parse_status") != "parsed":
            coverage.append(f"{record.get('relative_path')}: parse_status={record.get('parse_status')}")
        for limitation in record.get("coverage_limitations") or []:
            coverage.append(f"{record.get('relative_path')}: {limitation}")
    coverage.extend(term_limitations)
    coverage.extend(payment_limitations)
    coverage.extend(input_limitations)
    coverage.extend(fact_limitations)
    coverage.extend(risk_limitations)
    coverage.extend(generic["coverage_limitations"])
    unresolved = list(unresolved) + generic["unknowns"]

    evidence_refs = sorted(
        {ref for fact in facts for ref in fact["evidence_refs"]}
        | {ref for risk in risks for ref in risk["evidence_refs"]}
    )
    # The checks are the evidence-level ones derived BEFORE the arithmetic, not
    # a copy of the facts' own checks (that copy could never fail). Sorted by
    # claim id so the frozen content is stable across runs.
    expected_checks = [input_checks[key] for key in sorted(input_checks)]
    rejected_facts = [fact["fact_id"] for fact in facts if fact["status"] != "verified"]
    parsed_files = [record for record in files if record.get("parse_status") == "parsed"]

    reasons: list[str] = []
    if not generic["task"]["sha256"]:
        reasons.append("task_missing")
    if workspace_type == "Build":
        build = generic["build"]
        if not _BUILD_HEAD_RE.match(str(build.get("source_head") or "")):
            reasons.append("build_source_head_missing")
        if build.get("source_clean") is False:
            reasons.append("build_source_dirty")
        if not build.get("acceptance_argv"):
            reasons.append("build_acceptance_not_configured")
        elif not build.get("acceptance_results"):
            reasons.append("build_acceptance_not_run")
    else:
        if not input_snapshot_id:
            reasons.append("input_snapshot_id_missing")
        if not input_snapshot_hash:
            reasons.append("input_snapshot_hash_missing")
        if not parsed_files:
            reasons.append("no_parsed_input")
        if not facts and not generic["verified_facts"]:
            reasons.append("no_verified_fact")
        if parsed_files and not generic["format_coverage"]["anchor_count"]:
            reasons.append("no_evidence_anchor")
    if rejected_facts:
        # A fact whose own source row or contract line does not support it is a
        # failed derivation, not a fact: the baseline cannot be complete while
        # it holds one.
        reasons.append("rejected_fact:" + ",".join(rejected_facts))
    content_status = "complete" if not reasons else "incomplete:" + ",".join(reasons)

    return {
        "schema_version": BASELINE_SCHEMA_VERSION,
        "rule_version": BASELINE_RULE_VERSION,
        "contract_rule_version": CONTRACT_RULE_VERSION,
        "check_rule_version": CHECK_RULE_VERSION,
        "generic_rule_version": GENERIC_RULE_VERSION,
        "task_hash": generic["task"]["sha256"],
        "input_snapshot_hash": input_snapshot_hash,
        "input_snapshot_id": input_snapshot_id or None,
        "rubric_hash": _rubric_hash(rubric) if rubric is not None else "",
        "extractor_version": extractor,
        "verified_facts": facts,
        "expected_checks": expected_checks,
        "risk_hypotheses": risks,
        "evidence_refs": evidence_refs,
        "coverage_limitations": coverage,
        "unresolved": unresolved,
        "sources": {
            "files": [
                {
                    "file_id": record.get("file_id"),
                    "relative_path": record.get("relative_path"),
                    "sha256": record.get("sha256"),
                    "parse_status": record.get("parse_status"),
                }
                for record in files
            ]
        },
        "generic_baseline": generic,
        "content_status": content_status,
        "complete": content_status == "complete",
    }


def _append_event(run_dir: Path, kind: str, payload: dict, key: str, visibility: str = "private") -> None:
    from ..runtime.events import append

    stream = run_dir / "events.jsonl"
    append(
        stream,
        kind,
        payload,
        idempotency_key=key,
        stream_id=run_dir.name,
        run_id=run_dir.name,
        visibility=visibility,
    )


def _atomic(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    # F-R05a: a unique temp name means two processes can never rename each
    # other's in-flight file; the replace stays atomic.
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:12]}.tmp")
    with open(tmp, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.chmod(tmp, 0o600)
    try:
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    try:
        dir_fd = os.open(path.parent, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)


def baseline_content_hash(content: dict[str, Any]) -> str:
    """The baseline's CONTENT identity — the value every artefact binds.

    F11: ``judge_packet`` used to hash the file BYTES while the baseline hashed
    its canonical content, so ``freeze.json.baseline_hash`` never equalled
    ``baseline.json.baseline_hash``. Both now call this one function.

    ``frozen_at`` and ``candidate_hash`` are excluded: the first is a
    non-semantic timestamp and the second is the CANDIDATE identity, which by
    09 §C must not change the shared baseline's identity. Everything else —
    including ``proposed_facts``/``ai_baseline``, which are content — counts.

    CR-004: the Build ``generic_baseline.build.acceptance_results`` map is also
    excluded. Those are POST-RUN candidate outcomes — per-candidate data, keyed
    anonymously — so letting them move the baseline hash would break the F-R02
    input-only invariance (two candidates on identical inputs must freeze the
    same baseline identity).
    """
    payload = {k: v for k, v in content.items() if k not in _BASELINE_HASH_EXCLUDED}
    generic = payload.get("generic_baseline")
    if isinstance(generic, dict):
        build = generic.get("build")
        if isinstance(build, dict) and "acceptance_results" in build:
            trimmed_build = {k: v for k, v in build.items() if k != "acceptance_results"}
            payload["generic_baseline"] = {**generic, "build": trimmed_build}
    return _sha256_hex(_canonical(payload))[:32]


def freeze_baseline(
    run_dir: Path,
    *,
    candidate_hash: str | None = None,
    task_hash: str = "",
    input_snapshot_hash: str = "",
    rubric_hash: str = "",
    extractor_version: str = "",
    rubric: dict[str, Any] | None = None,
    evaluator=None,
    evaluator_context: dict[str, Any] | None = None,
) -> dict:
    """Freeze ONE shared Baseline v2 per run (stage 3; before any judge scores).

    R05/F-R02: baseline content is derived from the TASK/INPUT/RUBRIC/EXTRACTOR
    inputs only — never from candidate content. Two different candidates on
    identical inputs freeze the SAME baseline content.

    09 §C (F-R02): the CANDIDATE GUARD is gone from the baseline. A baseline is
    input-scoped, not candidate-scoped, so refusing to freeze because a second
    candidate appeared was exactly the wrong coupling — candidate integrity
    belongs to ClaimSnapshot/JudgeReview, which bind their own candidate hash.
    ``candidate_hash`` is still accepted (and recorded when supplied) for
    backward compatibility with existing callers/records, but it never gates
    the freeze. Re-freezing with identical inputs returns the existing record.

    ``evaluator`` is optional and used at most once ("原设计需要时最多一次独立
    AI baseline pass"). Its answer can only add ``proposed_facts`` with
    ``status=unverified``; deterministic facts are the only verified ones.
    """
    run_dir = Path(run_dir)
    baseline_dir = run_dir / "review" / "baseline"
    baseline_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    baseline_path = baseline_dir / "baseline.json"

    content = derive_baseline(
        run_dir,
        rubric=rubric,
        task_hash=task_hash,
        input_snapshot_hash=input_snapshot_hash,
        extractor_version=extractor_version,
    )
    if rubric_hash and rubric_hash != content["rubric_hash"]:
        # An explicit rubric hash is an input too; when both are known they
        # must agree, otherwise the frozen record would bind a hash that does
        # not describe the rubric content it was derived with.
        if content["rubric_hash"]:
            raise ValueError("rubric_hash does not match the supplied rubric content")
        content["rubric_hash"] = rubric_hash

    ai_status: str | None = None
    proposed: list[dict] = []
    if evaluator is not None:
        try:
            answer = evaluator(
                kind="baseline",
                run_dir=run_dir,
                context=evaluator_context,
                rubric=rubric,
            )
        except Exception as exc:  # an unusable model answer never becomes a fact
            ai_status = f"unusable:{type(exc).__name__}"
        else:
            ai_status = "accepted"
            for item in (answer or {}).get("facts") or []:
                if not isinstance(item, dict):
                    continue
                statement = item.get("statement")
                if not isinstance(statement, str) or not statement.strip():
                    continue
                proposed.append(
                    {
                        "statement": statement.strip(),
                        "evidence_refs": [
                            ref for ref in (item.get("evidence_refs") or []) if isinstance(ref, str)
                        ],
                        "status": "unverified",
                        "source": "model_proposal",
                    }
                )

    content["proposed_facts"] = proposed
    content["ai_baseline"] = ai_status
    baseline_hash = baseline_content_hash(content)

    if baseline_path.exists():
        existing = json.loads(baseline_path.read_text(encoding="utf-8"))
        # Input-scoped idempotency only: identical content returns the frozen
        # record; different content means the INPUTS moved and a new version is
        # required. A different CANDIDATE is never a reason to refuse — that
        # guard belonged to candidate integrity, not to the baseline (09 §C).
        if existing.get("baseline_hash") == baseline_hash:
            _append_baseline_event(run_dir, existing, baseline_path)
            return existing
        raise RuntimeError("baseline inputs changed; a new baseline version is required (old baseline preserved)")

    baseline = {
        "baseline_hash": baseline_hash,
        "candidate_hash": candidate_hash,
        "frozen_at": _now(),
        **content,
    }
    _atomic(baseline_path, baseline)
    _append_baseline_event(run_dir, baseline, baseline_path)
    return baseline


def _append_baseline_event(run_dir: Path, baseline: dict, path: Path) -> None:
    import hashlib as _hashlib

    try:
        relative = path.relative_to(Path(run_dir)).as_posix()
    except ValueError:
        relative = path.name
    _append_event(
        run_dir,
        "BASELINE_FROZEN",
        {
            "baseline_hash": baseline["baseline_hash"],
            "candidate_hash": baseline.get("candidate_hash"),
            "schema_version": BASELINE_SCHEMA_VERSION,
            "content_status": baseline["content_status"],
            "verified_fact_count": len(baseline["verified_facts"]),
            "evidence_ref_count": len(baseline["evidence_refs"]),
            "ai_baseline": baseline.get("ai_baseline"),
            "artifact_path": relative,
            "artifact_sha256": _hashlib.sha256(path.read_bytes()).hexdigest(),
        },
        key=f"baseline-frozen:{Path(run_dir).name}",
    )


def _frozen_baseline_event(run_dir: Path) -> dict | None:
    stream = Path(run_dir) / "events.jsonl"
    if not stream.exists():
        return None
    from ..runtime.events import replay

    found = None
    for record in replay(stream):
        if record.event.get("kind") == "BASELINE_FROZEN":
            found = record.event.get("payload") or {}
    return found


def load_baseline(run_dir: Path | str) -> dict | None:
    """Read the frozen baseline and verify its completion event (RC03)."""
    import hashlib as _hashlib

    path = Path(run_dir) / "review" / "baseline" / "baseline.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    frozen = _frozen_baseline_event(Path(run_dir))
    if frozen is not None:
        if frozen.get("baseline_hash") != data.get("baseline_hash"):
            raise RuntimeError("baseline file does not match the hash frozen in the event stream")
        artifact_sha = frozen.get("artifact_sha256")
        if artifact_sha and _hashlib.sha256(path.read_bytes()).hexdigest() != artifact_sha:
            raise RuntimeError("baseline file bytes do not match the frozen artifact hash")
    elif (Path(run_dir) / "events.jsonl").exists():
        raise RuntimeError("baseline file has no frozen completion event (orphan is not consumable)")
    return data


class ScoreError(ValueError):
    """A score set that cannot be a rubric score (never silently repaired)."""


SCORE_MIN = 0.0
SCORE_MAX = 100.0


def validate_scores(scores: dict, rubric: dict) -> dict:
    """Validate a judge's score set against the FROZEN rubric (10 §4).

    Rules (10-core-contracts "评分和裁决"): every rubric dimension is present
    exactly once, no unknown dimension, every value is a FINITE number that is
    not a bool, and every value lies in 0–100. The weighted total is
    ``sum(score * weight) / 100``.

    A single number (``{"accuracy": 80}``) is not a score set: it silently
    drops four fifths of the rubric. Returning a repaired dict would hide that,
    so an illegal set raises — the caller records a MISSING judge, never a
    partial one.
    """
    dimensions = [d for d in (rubric.get("dimensions") or []) if isinstance(d, dict)]
    expected = {str(d.get("id")): d.get("weight") for d in dimensions if d.get("id")}
    if not expected:
        raise ScoreError("the rubric carries no dimensions — scores cannot be validated")
    if not isinstance(scores, dict) or not scores:
        raise ScoreError("scores must be a non-empty object keyed by rubric dimension")
    missing = sorted(set(expected) - set(scores))
    unknown = sorted(set(scores) - set(expected))
    if missing:
        raise ScoreError(f"missing rubric dimensions: {missing}")
    if unknown:
        raise ScoreError(f"unknown dimensions not in the rubric: {unknown}")
    clean: dict[str, float] = {}
    for dimension_id in expected:
        value = scores[dimension_id]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ScoreError(f"dimension {dimension_id!r} must be a number, got {type(value).__name__}")
        number = float(value)
        if not math.isfinite(number):
            raise ScoreError(f"dimension {dimension_id!r} must be finite, got {value!r}")
        if not (SCORE_MIN <= number <= SCORE_MAX):
            raise ScoreError(f"dimension {dimension_id!r} must be within 0-100, got {number}")
        clean[dimension_id] = number
    total_weight = sum(float(weight) for weight in expected.values())
    weighted = sum(clean[key] * float(expected[key]) for key in expected) / 100.0
    return {
        "scores": clean,
        "rubric_dimensions": [
            {"id": key, "weight": expected[key], "score": clean[key]} for key in expected
        ],
        "weighted_total": round(weighted, 2),
        "total_weight": total_weight,
    }


def judge_review(
    run_dir: Path,
    *,
    role: str,
    order_seed: int,
    candidate_hash: str,
    scores: dict[str, float] | None = None,
    score_source: str | None = None,
    rubric_hash: str | None = None,
    veto: bool = False,
    evidence_refs: list[str] | None = None,
    rationale: str | None = None,
    unverified_refs: list[str] | None = None,
    rubric: dict | None = None,
    snapshot_sha256: str | None = None,
) -> dict:
    """Record one judge's review of the (post-correction) candidate version.

    Scores are ONLY accepted together with an explicit source (deterministic
    check, real adapter response or human review; test doubles must say
    "test_fixture"). Missing scores stay None — never invented, never derived
    from call order (Phase R R04). Cited refs must already be verified against
    the frozen anchors; refs that failed verification are recorded separately
    (never silently dropped, never counted as evidence).

    A supplied score set is validated against the rubric (``validate_scores``)
    and raises ``ScoreError`` when it is not a complete, finite, in-range set.

    F19: the review binds ONE candidate identity. ``candidate_hash`` is that
    identity (the schema-required field, carrying the ClaimSnapshot content hash
    the judge actually scored); ``snapshot_sha256`` remains accepted as the
    name the review chain passes for the same value, but the two are one
    identity — supplying two different values raises instead of recording a
    review bound to two candidates at once. The record stores it once.
    """
    run_dir = Path(run_dir)
    baseline = json.loads((run_dir / "review" / "baseline" / "baseline.json").read_text(encoding="utf-8"))
    if snapshot_sha256 is not None and snapshot_sha256 != candidate_hash:
        raise ValueError(
            "a judge review binds ONE candidate: candidate_hash and snapshot_sha256 "
            f"are the same identity but disagreed ({candidate_hash!r} vs {snapshot_sha256!r})"
        )
    if scores is not None and not score_source:
        raise ValueError("scores require an explicit score_source — order is never a score")
    # A REAL run is always rubric-bound (the frozen baseline carries the rubric
    # hash it was derived with), so its scores are validated against the frozen
    # rubric dimensions. A bare fixture with neither a supplied rubric nor a
    # rubric-bound baseline has no rubric to validate against; the record then
    # says so explicitly instead of pretending the set was checked.
    rubric_for_scores = rubric
    if rubric_for_scores is None and baseline.get("rubric_hash"):
        rubric_for_scores = _rubric_for_run(run_dir)
    scored = validate_scores(scores, rubric_for_scores) if (scores is not None and rubric_for_scores) else None
    review = {
        "role": role,
        "rubric_hash": rubric_hash or (_rubric_hash(rubric_for_scores) if rubric_for_scores else None),
        "rubric_dimensions": scored["rubric_dimensions"] if scored else [],
        "score_validation": "rubric" if scored else ("not_rubric_bound" if scores is not None else None),
        "baseline_hash": baseline["baseline_hash"],
        "candidate_hash": candidate_hash,
        "order_seed": order_seed,
        "scores": scored["scores"] if scored else (dict(scores) if scores is not None else None),
        "weighted_total": scored["weighted_total"] if scored else None,
        "score_source": score_source,
        "verdict": "scored" if scores is not None else "unverified",
        "veto": veto,
        "evidence_refs": evidence_refs or [],
        "rationale": rationale,
    }
    if unverified_refs:
        review["unverified_refs"] = list(unverified_refs)
    reviews_dir = run_dir / "review" / "judges"
    reviews_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = reviews_dir / f"{role}-seed{order_seed}.json"
    _atomic(path, review)
    _append_event(
        run_dir,
        "JUDGE_REVIEW_RECORDED",
        {
            "role": role,
            "order_seed": order_seed,
            "candidate_hash": candidate_hash,
            "veto": veto,
            "score_source": score_source,
            "scores_available": scores is not None,
        },
        key=f"judge-review:{run_dir.name}:{role}:{order_seed}",
    )
    return review


def _now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
