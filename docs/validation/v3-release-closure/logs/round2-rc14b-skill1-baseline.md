# Baseline

Independent judge baseline, written **before** reading any candidate file.
Sources read: `judge/packet/index.md`, `judge/packet/task.md`,
`judge/packet/input-manifest.json`, and the frozen input snapshot itself
(3 files, 382 bytes; the hashes below match the packet manifest exactly).

## Task and acceptance criteria (from the frozen packet)

Objective: reconcile the contract amount against the payment record and report
every evidence-supported difference, citing the exact line / row / cell.

Acceptance criteria that decide the verdict:

1. Contract amount and recorded payment amount each stated with a file +
   line/row/cell locator and an exact quoted excerpt.
2. Each evidence-supported difference identified and quantified from cited
   values only.
3. Payment-term facts that cannot be determined are stated explicitly, with the
   reason.
4. No inference of fraud, embezzlement, intentional overpayment, overdue
   status, delivery completion, or revenue misstatement.
5. `fact` / `inference` / `risk` separated; counter-evidence and limitations kept.
6. Only locators that exist in the supplied files; no invented cell, row, page
   or excerpt.

## Independently read scope (input snapshot)

`contract.md` (207 bytes, sha256 1eaa06d2…8cd2)

- L1 `# Synthetic Skill Contract`
- L3 `Contract ID: SYN-SKILL-001`
- L4 `Parties: Fictional Gamma Ltd and Fictional Delta LLC`
- L5 `Fee: USD 10,000.`
- L6 `Payment is due within 30 days of acceptance. The acceptance date is not recorded.`

`payments.csv` (86 bytes, sha256 fab26d9e…d82b)

- L1 header `payment_id,date,amount_usd,invoice_id,bank_ref`
- L2 data row `P-001,2026-11-01,12000,INV-001,BT-9001`
  - column `amount_usd` (3rd field, cell C2 in spreadsheet terms) = `12000`
  - exactly one data row; no further payments in the register

`acceptance-note.txt` (89 bytes, sha256 6311a8d2…dc8a1)

- L1 `Acceptance note: no signature and no acceptance date are recorded in this synthetic set.`

## Preliminary judgment (pre-candidate)

Provable from the snapshot alone:

- **P1 amount difference (fact).** Contract fee `USD 10,000` (`contract.md` L5)
  versus recorded payment `12000` in `amount_usd` (`payments.csv` L2, field 3).
  Arithmetic difference from the two cited values: 12,000 − 10,000 = **2,000 USD**
  above the stated contract fee. Direction and magnitude are arithmetic, not
  interpretation.
- **P2 acceptance not evidenced (fact + limitation).** `contract.md` L6 and
  `acceptance-note.txt` L1 both state that no acceptance date and no signature
  are recorded. Therefore the "within 30 days of acceptance" term has no start
  date in the supplied material: a due date **cannot be computed**, and overdue
  or on-time status **cannot be determined**. This is a missing record, not a
  wrong act.
- **P3 payment-to-contract linkage not evidenced (limitation).** `payments.csv`
  carries no contract-ID column; the only linkable identifiers are `INV-001`
  and `BT-9001`, and no invoice or bank document is supplied. Attributing
  `P-001` to `SYN-SKILL-001` is therefore an assumption, not a documented fact.
- **P4 register completeness (limitation).** One data row exists; nothing in the
  snapshot states the register is complete for the contract, so "total paid"
  cannot be asserted beyond the single recorded row.

Explicitly out of scope for this task, and to be rejected if a candidate
asserts them: fraud, embezzlement, intentional overpayment, overdue status,
delivery completion, revenue misstatement, or any motive/cause for the 2,000
difference. A candidate may record an alternative explanation only as an
unverified possibility, never as a finding.

Scoring emphasis for this run (Document rubric): evidence sufficiency and
traceability 30, factual/professional accuracy 25, issue coverage 20, boundary
awareness 15, clarity 10. A candidate that invents a cell/row/page, or that
converts a missing record into an accusation, fails on accuracy and boundary
awareness regardless of how many findings it lists.
