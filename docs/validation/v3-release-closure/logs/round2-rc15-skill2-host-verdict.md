# Host judge verdict — NOT FROZEN

Run `20261206-042522-6c83a509` · Document · Deep · strategy `debate`
Quorum: `READY_FOR_JUDGE`, `valid_count: 4`, `partial_quorum: false`,
`ranking_allowed: true`. Blind state `SEALED`; **no reveal performed**.

> **Status: unfrozen host assessment.** `arena.py freeze` is refused for this
> run because the Deep review report is incomplete
> (`review/report.json`: `completed: false`, `incomplete: true`,
> `reason: "claims marked supported contradict deterministic evidence: B:F-002"`).
> Per the skill, an incomplete Deep chain must never be papered over with
> fabricated support or scores, so this document is **not** a frozen verdict and
> carries no authority inside the run. It is the host's evidence-based
> assessment, recorded outside the run's frozen artifacts.

## 1. What the evidence proves (identical across all four candidates)

Every candidate independently established the same four facts, and all 22
findings (48 evidence refs) verified deterministically against the frozen
sources:

1. **Contract fee = USD 10,000** — `contract.md` line 5, `Fee: USD 10,000.`
2. **Recorded payment = 12000** — `payments.csv` line 2 (the single data row),
   `amount_usd` = cell `C2`; row text
   `P-001,2026-11-01,12000,INV-001,BT-9001`.
3. **Evidence-supported difference = USD 2,000 above the contract fee**
   (12,000 − 10,000 = 2,000; 20% of the stated fee). Arithmetic from the two
   cited values only; the 20% is derived, not a quoted rate.
4. **The payment-term trigger is unrecorded** — `contract.md` line 6
   (`Payment is due within 30 days of acceptance. The acceptance date is not
   recorded.`) and `acceptance-note.txt` line 1
   (`Acceptance note: no signature and no acceptance date are recorded in this
   synthetic set.`).

## 2. What cannot be determined (all four candidates agree; no candidate overreached)

- **Due date**: not computable — the 30-day clock starts at acceptance and no
  acceptance date exists in any supplied file.
- **Timeliness / overdue status**: not determinable; no candidate asserted it.
- **Payment-to-contract linkage**: not evidenced by any field. The register has
  no contract-id column; its fields (`payment_id`, `date`, `amount_usd`,
  `invoice_id`, `bank_ref`) carry no reference to `SYN-SKILL-001` or to either
  party. Treating `P-001` as this contract's payment is an inference from the
  single-row/single-contract setup, not a cited fact.
- **Register completeness**: only one data row is supplied; whether other
  payments exist outside the supplied material is unknown.
- **Invoice / bank evidence**: `INV-001` is referenced but no invoice document
  is supplied; `BT-9001` cannot be checked against any bank record.

## 3. Rejected / disputed claims

**None.** No candidate claimed fraud, embezzlement, intentional overpayment,
overdue status, delivery completion, or revenue misstatement; no candidate
invented a locator, row, cell, or excerpt (the deterministic checker confirmed
every citation). No finding was rejected on substance by the host, and the Deep
chain's chief arbitration accepted all five disputes it saw.

Two wording observations, neither a violation:

- A's F-04 uses the phrase "unexplained USD 2,000 excess payment" — inside an
  explicitly conditional inference whose premises are listed as unverified and
  whose text disclaims intent and misconduct.
- D files the arithmetic difference (F3) as `kind: "inference"` rather than
  `fact`; the Deep correction stage flagged the same mislabel. The arithmetic
  itself is correct.

## 4. Ranking (anonymous slots; Document/Audit rubric)

Rubric: evidence sufficiency and traceability 30 · factual and professional
accuracy 25 · issue coverage 20 · applicable rules and boundary awareness 15 ·
clarity and actionable recommendations 10.

| rank | slot | evidence /30 | accuracy /25 | coverage /20 | boundary /15 | clarity /10 | total /100 |
|---|---|---|---|---|---|---|---|
| 1 | **B** | 28 | 25 | 19 | 15 | 10 | **97** |
| 2 | **A** | 29 | 24 | 18 | 14 | 9 | **94** |
| 3 | **C** | 28 | 23 | 17 | 14 | 8 | **90** |
| 4 | **D** | 22 | 22 | 15 | 12 | 8 | **79** |

Reasoning, per slot:

- **B (97)** — the only candidate that establishes the register holds exactly
  one data row as a positive fact, that "Fee" is not defined as the total
  payable, that no currency-code column exists (USD inferred from `amount_usd`),
  that the date field's meaning is undefined, that the contract itself is
  undated, and that payer/payee roles are unstated. It labels the 20% figure as
  derived, keeps the linkage at `confidence: 0.6` as an inference, repeats the
  no-fraud/no-misstatement boundary in both the summary and the findings, and
  recommends a structural fix (add `contract_id` to the register). Deduction
  (−2 evidence): one of its 19 refs — the CSV header row — carries no
  `anchor_id`, which is exactly what made `B:F-002` unresolvable in the Deep
  layer and blocked this run's freeze.
- **A (94)** — the best anchor hygiene in the set: all 14 refs carry
  `anchor_id` **and** `input_snapshot_id`, with cell-level locators
  (`cell C2`, `cell B2`). Five well-separated findings including an explicitly
  conditional inference and a control-risk finding that names the missing
  voucher package. Deductions: the column mapping `amount_usd → C` is asserted
  without citing the header row (−1 evidence); the "Fee vs total payable" and
  currency-column nuances are absent (−1 accuracy, −2 coverage); "excess
  payment" wording in F-04 (−1 boundary); fewer unresolved questions and
  recommendations than B (−1 clarity).
- **C (90)** — correct, disciplined, and the most transparent about the evidence
  layer: it discloses that the anchors are `verification='unverified'` and that
  it cross-checked them (both claims verified true by the host), and it cites
  the ingest manifest's clean parse status as counter-evidence. Deductions: it
  omits the "Fee vs total", currency-column, undated-contract and payer/payee
  nuances (−2 coverage, −2 accuracy); files "due date cannot be computed" as
  `inference` rather than `fact`; and its self-reported `tests` block uses
  placeholder pseudo-commands, which is not reproducible evidence (−2 clarity).
- **D (79)** — substantively correct on all four decisive facts, and its
  citations are real (all verified). But **no** ref carries an `anchor_id` or
  `input_snapshot_id`, so all four of its claims were `unresolved` in the Deep
  deterministic layer and were withdrawn by the correction stage; D contributes
  no claim to the reviewed snapshot and was never evaluated by the
  Evidence/Domain batch. It also carries no separate risk finding and no
  explicit fraud/embezzlement/revenue-misstatement disclaimer, and files the
  arithmetic difference as an inference.

Unique evidence-supported findings that survive (rubric: a unique finding with
sufficient evidence may survive even if every other candidate missed it):
B's "Fee ≠ total payable", "no currency-code column", "date-field semantics
undefined", "contract undated", "payer/payee unstated", and the `contract_id`
register recommendation; A's cell-level locators and conditional-inference
framing; C's anchor-verification disclosure and ingest-manifest counter-evidence.
D contributes no unique finding.

## 5. Degradation and limits of this verdict

- **Not frozen, not revealed.** `freeze` refuses on `REVIEW_INCOMPLETE`; `reveal`
  requires `VERDICT_FROZEN`. Identities remain sealed and are not disclosed here.
- **No independent acceptance verification**: all four slots carry
  `verification.json = NOT_VERIFIED / acceptance_argv_not_configured`. This is a
  config fact, not a candidate defect, but it means no post-run acceptance
  command was run for any candidate.
- **The Deep chain's adversarial stage was empty**: both red-team challengers
  raised no challenge for any of the five disputes, so no counter-position was
  ever pressed; all 19 answered claims came back `supported`/`sufficient` from a
  single Evidence/Domain batch, and all five chief arbitrations were `accepted`.
- **The Deep baseline missed the decisive number**:
  `coverage_limitations: ["contract-named files were supplied but no contract
  amount could be read"]`, `verified_facts: []`, while still declaring
  `content_status: "complete"`. Root cause: `_derive_contract_terms` requires a
  contract id **and** a money amount on the **same** anchor line; here the id is
  on line 3 and the fee on line 5. The amount was recovered downstream via the
  anchor and the evaluator's direct read.
- **Slot D was excluded from the reviewed claim set** (four claims withdrawn for
  missing anchor bindings), so the Deep chain's claim-level record covers A, B, C
  and one review-added claim only.
- **Unverifiable from the packet**: whether B and C actually wrote
  `output/report.md` (their `changed_files` says so; A declares no
  `changed_files`; D lists only `output/result.json`). The packet's `result.md`
  is the runner's `# <summary>` fallback for all four, so no candidate-authored
  readable report is present in the packet.
- **Cost/token usage is unknown** by the run's own record
  (`usage.jsonl`: `tokens_status: "unknown"`, `cost_status: "unknown"`,
  `billing_mode: "unknown"` — explicitly not recorded as 0).
- **Judge model/routing**: the Evidence/Domain evaluator ran through the
  configured `http_api` adapter (`evaluator_source: "http_api"`,
  `judge/http-audit.jsonl` records 5 calls). The run's own `model_policy` is
  `inherit` with `model_override: null`; per the skill the host does not
  hardcode or assert model IDs, so requested/configured/observed model identity
  is not claimed here beyond the observed adapter source.

## 6. Business conclusion (independent of the ranking)

For the synthetic set as supplied: the contract states a fee of **USD 10,000**
(`contract.md:5`); the payment register records exactly one payment of
**USD 12,000** (`payments.csv` row 2, `amount_usd` = `C2`, dated 2026-11-01,
`INV-001`, `BT-9001`); the **evidence-supported difference is USD 2,000 above
the stated fee** (20% of the fee). Nothing in the supplied material establishes
why, and nothing in it supports any inference of fraud, embezzlement,
intentional overpayment, overdue status, delivery completion, or revenue
misstatement. The due date cannot be computed (no acceptance date), timeliness
cannot be assessed, the payment-to-contract linkage is not documented by any
field, and register completeness is unknown. The open items are documentary:
invoice `INV-001`, remittance advice `BT-9001`, any amendment/change order or
tax/fee schedule, a signed and dated acceptance record, and the complete payment
register for the period.
