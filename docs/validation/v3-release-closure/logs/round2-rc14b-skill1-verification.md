# Verification

Anonymous evidence verification, run with
`arena.py verify <run_id> --slot <A-D> --finding <id>` against the frozen input
snapshot. Every candidate finding was checked — not only the ones that decide
the ranking.

## What `verify` actually proves

For each `evidence_ref` the runner re-checks, server-side and without exposing
identities:

1. the path is relative, contains no `..`, and names a file inside the approved
   input manifest;
2. the source file's SHA-256 still equals the frozen manifest hash
   (`source_changed_since_freeze` would reject it);
3. the quoted excerpt literally occurs in that file;
4. the declared `line N` / `row N` / `section` locator points at the line that
   actually contains the excerpt (`locator_matched`).

A ref passes only when all four hold. `unresolved` means the locator form is not
machine-checkable; `rejected` means a mismatch.

## Result: 31 / 31 findings verified, 62 / 62 evidence refs verified

| Slot | Finding | Status | Refs | Locators checked |
|---|---|---|---|---|
| A | F-001 | verified | 1 | contract.md line 5 |
| A | F-002 | verified | 1 | payments.csv row 2 (data row r1) |
| A | F-003 | verified | 2 | contract.md line 5; payments.csv row 2, column amount_usd |
| A | F-004 | verified | 1 | contract.md line 6 |
| A | F-005 | verified | 1 | acceptance-note.txt line 1 |
| A | F-006 | verified | 2 | contract.md line 6; acceptance-note.txt line 1 |
| A | F-007 | verified | 3 | contract.md line 6; payments.csv row 2; acceptance-note.txt line 1 |
| A | F-008 | verified | 2 | contract.md line 3; payments.csv row 2 |
| A | F-009 | verified | 1 | payments.csv row 2, columns invoice_id and bank_ref |
| A | F-010 | verified | 2 | contract.md line 5; payments.csv row 2 |
| B | F-01 | verified | 4 | contract.md lines 3, 4, 5, 6 |
| B | F-02 | verified | 1 | payments.csv row 2, all five columns |
| B | F-03 | verified | 2 | contract.md line 5; payments.csv row 2, cell col 3 amount_usd |
| B | F-04 | verified | 3 | contract.md line 6; acceptance-note.txt line 1; payments.csv row 2, cell col 2 date |
| B | F-05 | verified | 3 | contract.md lines 3, 4; payments.csv row 2 |
| B | F-06 | verified | 4 | contract.md lines 5, 6; payments.csv row 2; acceptance-note.txt line 1 |
| C | F-01 | verified | 1 | contract.md line 5 |
| C | F-02 | verified | 1 | payments.csv line 2, row r1, cell C2 |
| C | F-03 | verified | 1 | payments.csv line 1 (header row) |
| C | F-04 | verified | 2 | contract.md line 5; payments.csv line 2, cell C2 |
| C | F-05 | verified | 2 | contract.md line 5; payments.csv line 2, cell C2 |
| C | F-06 | verified | 1 | contract.md line 6 |
| C | F-07 | verified | 1 | acceptance-note.txt line 1 |
| C | F-08 | verified | 3 | contract.md line 6; acceptance-note.txt line 1; payments.csv line 2 |
| C | F-09 | verified | 2 | contract.md lines 3, 4 |
| C | F-10 | verified | 2 | contract.md line 3; payments.csv line 2 |
| C | F-11 | verified | 1 | payments.csv line 2 (sole data row) |
| C | F-12 | verified | 2 | contract.md line 5; payments.csv line 2, cell C2 |
| D | F1 | verified | 3 | contract.md line 5; payments.csv rows 1, 2 |
| D | F2 | verified | 3 | contract.md line 5; payments.csv rows 1, 2 |
| D | F3 | verified | 4 | contract.md line 6; acceptance-note.txt line 1; payments.csv rows 1, 2 |

Zero `rejected`, zero `unresolved`. No candidate cited a file outside the
approved manifest, no candidate cited a cell, row, page or section that does not
exist, and no source file changed after the freeze.

## Judge-side independent re-derivation (not delegated to `verify`)

- Input identity: the three input files hash to
  `6311a8d2…dc8a1` (acceptance-note.txt), `1eaa06d2…8cd2` (contract.md),
  `fab26d9e…d82b` (payments.csv) — byte-identical to `judge/packet/input-manifest.json`.
- Arithmetic: 12,000 − 10,000 = 2,000; 2,000 ÷ 10,000 = 20.00%;
  2,000 ÷ 12,000 = 16.67%; 12,000 ÷ 10,000 = 120.00%. Every percentage any
  candidate published reproduces exactly.
- Locator semantics: `payments.csv` row 1 is the header, row 2 the only data
  row; the third field of row 2 is the `amount_usd` cell, so "cell C2" (C),
  "col 3" (B) and "column amount_usd" (A) all name the same value `12000`.
- Due-date logic: the contract term is acceptance date + 30 days; no acceptance
  date exists in the set, so no due date is computable and no timeliness
  classification is available. All four candidates state this; none converts it
  into an overdue claim.

## Boundary audit (task-forbidden inferences)

A keyword sweep of all four `result.json` files for *fraud, embezzlement,
overpayment, overdue, misstatement, intentional, deliberate, misappropriation,
falsification* found **only negated or limiting uses** — for example "no intent,
error, fraud, or overpayment conclusion is drawn" (A), "does not assert or imply
fraud, embezzlement, intentional overpayment, overdue status…" (B), "no such
inference is made" (C), "does not establish an improper or intentional
overpayment" (D). No candidate asserts a motive, a wrong act, delivery
completion, or revenue misstatement. This was the acceptance criterion most
likely to be violated, and it was not violated by any slot.

## Degradation recorded

- `judge/packet/candidate-*/verification.json` is identical for all four slots:
  `{"passed": false, "reason": "acceptance_argv_not_configured", "status": "NOT_VERIFIED"}`.
  The run has no independent acceptance command (Document workspace,
  `acceptance_argv: null` in the frozen config), so there is **no** independent
  re-execution of any candidate's work. Schema validity and the evidence checks
  above are the only machine gates; candidate C's `tests` block is
  `self_reported: true` and is therefore **not** treated as acceptance.
