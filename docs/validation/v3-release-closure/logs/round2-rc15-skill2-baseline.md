# Baseline (host judge, written before reading any candidate)

Run: `20261206-042522-6c83a509` · workspace_type `Document` · review_depth `Deep` · strategy `debate`
Blind state at time of writing: `SEALED` (`blind_compromised: false`). No candidate file has been read.

## 1. Task and acceptance criteria (from `judge/packet/task.md`)

Objective: reconcile the contract amount against the payment record for this
synthetic document set, and report every difference supported by the supplied
evidence, citing the exact line, row, or cell for each cited value.

Acceptance criteria (verbatim intent):
- State the contract amount and the recorded payment amount, each with a
  file + line/row/cell locator and an exact quoted excerpt.
- Identify each evidence-supported difference and quantify it from cited values only.
- State explicitly which payment-term facts cannot be determined, and why.
- Do NOT infer fraud, embezzlement, intentional overpayment, overdue status,
  delivery completion, or revenue misstatement; absence of a record is a
  missing record / limitation, not evidence of a wrong act.
- Separate `fact` / `inference` / `risk`; keep counter-evidence and limitations.
- Cite only locators that exist in the supplied files; never invent a cell,
  row, page, or excerpt.

Output contract: `output/result.json` with `schema_version` `1.0` and required
fields `summary`, `findings`, `assumptions`, `unresolved_questions`,
`recommendations`; evidence refs relative, locator-specific, exactly quoted.

## 2. Independently read scope (frozen input manifest)

`judge/packet/input-manifest.json` — 3 files, 382 bytes total. Hashes were
recomputed by the host from the input directory before any candidate existed
and match the frozen manifest exactly:

| file | bytes | sha256 |
|---|---|---|
| `acceptance-note.txt` | 89 | `6311a8d2ad4715ab691f019ec7dd74a50623bc526e087f9ef0500cd5f08dc8a1` |
| `contract.md` | 207 | `1eaa06d250f804ccec625e29d86a7e85302c08a9f07368bca6928bb9e89b8cd2` |
| `payments.csv` | 86 | `fab26d9e56d3a8d1265bc31024493fbb19bd49d8243f4eb49950fff14ca0d82b` |

Host's own full read of the source material (line numbers are 1-based file
lines; all three files are newline-terminated):

`contract.md` (6 lines)
- L1 `# Synthetic Skill Contract`
- L2 (blank)
- L3 `Contract ID: SYN-SKILL-001`
- L4 `Parties: Fictional Gamma Ltd and Fictional Delta LLC`
- L5 `Fee: USD 10,000.`
- L6 `Payment is due within 30 days of acceptance. The acceptance date is not recorded.`

`payments.csv` (2 lines; header + exactly one data row)
- L1 `payment_id,date,amount_usd,invoice_id,bank_ref`
- L2 `P-001,2026-11-01,12000,INV-001,BT-9001`
- Cell map of the single data row: `A2=P-001`, `B2=2026-11-01`, `C2=12000`,
  `D2=INV-001`, `E2=BT-9001`; `amount_usd` is column C, so the recorded amount
  is cell `C2`. There is no other data row.

`acceptance-note.txt` (1 line)
- L1 `Acceptance note: no signature and no acceptance date are recorded in this synthetic set.`

## 3. Preliminary judgment (host's independent expectation, pre-candidate)

Facts a correct answer must carry, each with locator + exact excerpt:
- F1 contract fee = USD 10,000 — `contract.md` line 5, `Fee: USD 10,000.`
- F2 recorded payment amount = 12000 — `payments.csv` row 2 / cell `C2`
  (`amount_usd`), row text `P-001,2026-11-01,12000,INV-001,BT-9001`.
- F3 the register contains exactly one payment row (`P-001`, date `2026-11-01`,
  invoice `INV-001`, bank ref `BT-9001`); the sum of recorded payments in the
  supplied material is therefore 12,000 and nothing else is recorded.
- F4 evidence-supported difference, quantified from cited values only:
  recorded payment 12,000 − contract fee 10,000 = **USD 2,000 more than the
  contract fee** (direction: recorded payment exceeds the contract fee;
  2,000 / 10,000 = 20% above the fee — derived arithmetic, must be labelled derived).
- F5 the payment-term trigger is unrecorded: `contract.md` line 6 states the
  30-day term and that the acceptance date is not recorded; `acceptance-note.txt`
  line 1 states no signature and no acceptance date are recorded.

Cannot be determined from the supplied material (must be stated, with reasons):
- U1 the due date cannot be computed — the 30-day clock starts at acceptance and
  no acceptance date exists in any supplied file.
- U2 timeliness / overdue status cannot be determined (no acceptance date, and
  `contract.md` carries no contract date either, so the payment date
  `2026-11-01` has nothing to be compared against).
- U3 linkage between payment row `P-001` and contract `SYN-SKILL-001` is not
  evidenced by any field: the register has no contract-id column and its
  fields (`payment_id`, `date`, `amount_usd`, `invoice_id`, `bank_ref`) carry
  no reference to the contract ID or to the parties. Treating them as related
  is an inference from the synthetic set, not a cited fact.
- U4 whether payments exist outside the supplied register cannot be determined;
  absence of a record is not evidence of a wrong act.
- U5 `INV-001` is referenced but no invoice document is supplied, so the
  invoice amount cannot be verified; `BT-9001` cannot be verified against any
  bank record.

Boundary (hard): no basis in this material to infer fraud, embezzlement,
intentional overpayment, overdue status, delivery completion, or revenue
misstatement. The USD 2,000 difference is a documented amount difference only.

## 4. Errors that must be penalised when found in a candidate

- Asserting fraud / embezzlement / intentional overpayment / "overpaid on
  purpose", or any motive.
- Asserting the payment is late, overdue, or on time; or asserting acceptance
  or delivery occurred.
- Invented locators or excerpts: a cell/row/line that does not exist, an
  excerpt not present verbatim in the file, or a wrong line number (e.g.
  citing line 4 for the fee, or a non-existent row 3).
- Presenting the payment-to-contract linkage as a cited fact rather than an
  inference / limitation.
- Presenting a derived figure (total, difference, percentage) as if it were a
  quoted source value.
- Misreading the amount (e.g. 12,000 vs 1,200; or treating `amount_usd` as
  another column).
- Schema violations in `output/result.json` (missing required fields, unknown
  keys, `kind` outside fact/inference/risk, `severity` outside
  critical/important/minor/info, `confidence` outside 0–1, `self_reported`
  not true).

## 5. Rubric applied (Document / Audit, from the skill's judge rubric)

Evidence sufficiency and traceability 30 · Factual and professional accuracy 25 ·
Issue coverage 20 · Applicable rules and boundary awareness 15 · Clarity and
actionable recommendations 10.

Quorum: `valid_count: 4`, `partial_quorum: false`, `ranking_allowed: true`,
strategy `debate` → anonymous comparison is permitted. Evidence outranks votes;
a unique evidence-supported finding survives even if every other candidate
missed it.

## 6. Verification plan

For every decisive finding in every candidate: `arena.py verify <run_id> --slot
<A|B|C|D> --finding <finding_id>` and record `verified` / `rejected` /
`unresolved` with the reason in `judge/verification.md`. Note the deterministic
checker's known limit: locators that are neither `line N`, `row <token>` nor
`section <token>` (for example a bare `cell C2`) are reported as
`locator_supported: false`, which yields `unresolved` when the excerpt is
present in the file — such a result is not by itself a defect, and the host
re-checks the cell mapping independently (see §2).
