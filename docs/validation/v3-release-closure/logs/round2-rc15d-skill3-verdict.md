# Verdict — run `20261206-045731-e65dc84e`

Strategy `debate` · review depth `Deep` · workspace `Document` · rubric
`arena.default` v1.0 · blind state at time of writing: **SEALED**

## 1. Task outcome (identical across all four candidates)

Every candidate reached the same substantive conclusion, and it is the one the
evidence supports:

- Contract fee: **USD 10,000** — `contract.md` line 5, `Fee: USD 10,000.`
- Recorded payment: **USD 12,000** — `payments.csv` line 2 (data row r1),
  `amount_usd` = `12000`
- Evidence-supported difference: **+USD 2,000** (12,000 − 10,000), i.e. 20% of
  the stated fee
- Payment is due within 30 days of acceptance and **no acceptance date is
  recorded** (`contract.md` line 6; `acceptance-note.txt` line 1), so the due
  date is **not computable** and timeliness/overdue status is indeterminate
- No shared identifier links P-001 / INV-001 / BT-9001 to contract SYN-SKILL-001
- Missing records (invoice INV-001, bank record BT-9001, amendments, signature)
  are limitations, not evidence of wrongdoing

**No candidate inferred fraud, embezzlement, intentional overpayment, overdue
status, delivery completion, or revenue misstatement.** No candidate fabricated
a locator or misquoted an excerpt: all 61 cited excerpts were independently
confirmed verbatim in the supplied input.

## 2. Ranking

| rank | slot | evidence /30 | accuracy /25 | coverage /20 | boundary /15 | clarity /10 | total |
|---|---|---|---|---|---|---|---|
| 1 | **D** | 29 | 24 | 20 | 14 | 10 | **97** |
| 2 | **A** | 29 | 25 | 18 | 15 | 9 | **96** |
| 3 | **B** | 29 | 25 | 17 | 15 | 9 | **95** |
| 4 | **C** | 12 | 23 | 13 | 13 | 7 | **68** |

Quorum: `valid_count 4`, `partial_quorum false`, `ranking_allowed true`.
**Winner: slot D.**

## 3. Why D wins

D produced the broadest and most disciplined coverage of what the material
*cannot* settle, which is where this task's difficulty actually lies. Its eight
findings, nine unresolved questions and seven recommendations all survived
verification (13/13 refs anchored, 8/8 claims `supported` + `sufficient`).

Contributions unique to D:

- The contract does not say whether the 30 days are **calendar or business
  days** — a real ambiguity that would survive even if an acceptance date were
  produced. No other candidate raised it.
- **No alternative timing test exists**: no invoice-issuance deadline, no fixed
  payment date, no late-payment consequence. This closes the door on any
  substitute method of assessing timeliness.
- The payment row has **no currency field**; USD is inferred from the column
  name `amount_usd`.
- The 20% ratio is noted as arithmetically consistent with a 20% uplift, and
  explicitly labelled an **unverified hypothesis, not an explanation**.
- Delivery/performance completion indeterminacy as its own finding (D:F-007),
  arbitrated `accepted`.
- The +2,000 as an **unallocated residual** (D:F-008), with the instruction not
  to close the contract balance until it is supported and classified.

Deductions: −1 accuracy because D:F-006 labels an observable fact (the payment
row carries no contract identifier) as `risk` rather than `fact`, a minor
imprecision under the task's fact/inference/risk separation requirement;
−1 boundary because D:F-003 is the only claim in the run to name a concrete
unevidenced mechanism (tax/markup uplift) — properly flagged as unverified, but
the most aggressive of the four.

## 4. Why A is second

A carries the **highest evidence density** in the run (19 refs across 7
findings), every one anchor-bound with `input_snapshot_id`, and it is the only
candidate to state the missing cross-reference key as a standalone **`fact`**
(A:F-06, four anchors, arbitrated `accepted`) rather than as a risk or a
limitation. Its unique limitations are real and sharp: the payment date is not
identified as initiation, settlement or posting date; the fee is not stated as
tax-inclusive or tax-exclusive; payer and payee roles are not identified. Its
final recommendation — add `contract_id` and payer/payee fields to the payment
register — is the most directly actionable structural fix in the run.

A trails D on coverage (18 vs 20): it does not raise the day-count convention,
the absence of any alternative timing test, or the absent currency field, and it
gives register completeness less attention than B and D.

## 5. Why B is third

B is the most **conservative and most self-critical** candidate. It classifies
the +2,000 as `inference` rather than `fact`, explicitly because the comparison
presupposes a linkage the files do not establish — the most defensible reading
of the taxonomy in the run. It is the only candidate to disclose a limit of its
own verification: the `payments.csv` header row has no anchor in the frozen
dictionary and is therefore unverified by anchor. Its self-reported test block
is the strongest of the four, containing an executable anchor/excerpt/snapshot
check. Its boundary language is the cleanest in the run ("missing supporting
documents are a limitation of the evidence set, not evidence of a wrongful
act"; "the listed benign explanations are hypotheses only").

B is third on coverage (17 vs 18/20): the linkage gap appears only as a
limitation, assumption and open question rather than as a finding; delivery
completion is not addressed at all; and it does not raise payer/payee identity,
date semantics, the day-count convention, the absent alternative timing test, or
the absent currency field.

## 6. Why C is fourth — and the decisive fact of this run

C's **content is correct**. Its arithmetic is right, its boundary statements are
right, and all 15 of its excerpts were independently confirmed verbatim in the
input. It is not fourth for being wrong.

C is fourth because it is the only candidate with **no anchor binding at all**:

- C supplied **no `anchor_id` and no `input_snapshot_id` on any of its 15
  evidence refs**, and prefixed `relative_path` with `input/`
  (`input/contract.md`), which does not match the frozen anchor dictionary's
  path key (`contract.md`).
- The deterministic evidence layer therefore resolved **0 of 15** refs, each
  failing with `anchor id does not resolve against the frozen dictionary`, and
  executed **0 checks** across all 6 of C's claims — every C claim is
  `unresolved`.
- The Deep chain's correction step consequently **withdrew all six C claims**
  (C:F1–C:F6) from snapshot v1 → v2, on the recorded ground that they carry
  unresolved citations and that each duplicates a claim already carried by A, B
  and D with verified anchors, so nothing supported is lost.
- C's 6 claims appear in the Evidence/Domain batch with
  `support: null`, `sufficiency: null`, `reason: null` — present as records,
  never evaluated.

**Recorded divergence.** The legacy per-finding path
(`arena.py verify --slot C`) returned `verified` for all six C findings, because
it resolves path + locator + excerpt against the source directly and tolerates
the `input/` prefix and a null anchor id. The frozen-anchor layer — the one the
Deep chain depends on — returned `unresolved` for all six, because with
`anchor_id: null` nothing binds and no check can run. Both results are accurate
reports of different layers. The judge treats the frozen-anchor layer as
authoritative for a Deep run, because a claim that cannot bind to a frozen
anchor cannot be evaluated by the chain at all.

C's remaining weaknesses are secondary: the thinnest output in the run
(6 findings, 1 assumption, 3 unresolved questions, 2 recommendations); it never
cites the contract ID or the parties at all; it has no linkage finding and no
delivery-completion finding; and it marks the missing-acceptance-date finding
and the due-date indeterminacy as `info` while A, B and D mark them `important`,
under-weighting the payment-term gap relative to the amount difference.

## 7. Preserved disagreements

Two taxonomy disagreements are preserved rather than resolved, because both
positions are defensible and neither is an error:

1. **Is the +2,000 a `fact` or an `inference`?** A:F-03 and D:F-003 say `fact`
   (arithmetic on two cited values). B:F-03 and C:F3 say `inference` (the
   comparison presupposes an unestablished contract↔payment linkage). The
   judge records B's reading as the more conservative and A/D's as the more
   natural; the difference is one of framing, not of correctness.
2. **Is the missing cross-reference key a `fact`, a `risk`, or a limitation?**
   A:F-06 makes it a `fact`; D:F-006 makes it a `risk`; B and C carry it as a
   limitation/assumption. The underlying observation is identical and was
   arbitrated `accepted` in A's favour on the evidence.

## 8. Degradation and limits of this verdict

- **`acceptance_argv` was not configured** (`null` in the run config). All four
  candidate packets carry
  `{"passed": false, "reason": "acceptance_argv_not_configured", "status": "NOT_VERIFIED"}`.
  No independent acceptance command ran for any worker. Eligibility rests on
  schema validity and completion, not on an executed acceptance check.
- **The deterministic baseline could not read the contract amount.**
  `review/baseline/baseline.json` records
  `coverage_limitations: ["contract-named files were supplied but no contract
  amount could be read"]` and produced a single expected check
  (`row:P-001` = `12000.00`). The contract-terms extractor did not parse the fee
  from `contract.md`. This weakens the baseline, not the candidates — the fee
  anchor exists and all four cited it correctly — but it means the deterministic
  layer never independently computed the 12,000 − 10,000 variance.
- **`ai_baseline: null`** — the optional input-only AI baseline was not produced.
  The judge's own pre-candidate baseline (`judge/baseline.md`) served that role.
- **`rank: null` in `review/report.json`** is expected for a Deep run: the Deep
  chain is designed to produce one per-claim Evidence/Domain batch, arbitration
  and an optional synthesis, not a four-scorecard panel. The ranking in §2 is
  the judge's, not the chain's.
- **`report.rule` scored 100.0 on all five dimensions** (`accuracy`, `clarity`,
  `completeness`, `evidence`, `safety`, `weighted_total 100.0`, `veto_hit
  false`). This is a run-level rule score with no per-candidate breakdown. It
  does not discriminate between slots and was **not** used to rank.
- Judge calls recorded in `judge/http-audit.jsonl`: 5 requests (18, 18, 2628,
  25231, 4341 bytes). Budget ledger: `logical_stage_calls 9`,
  `api_requests 10`, `cli_invocations 4`, `tool_rounds 5`, within the configured
  caps (`max_judge_requests 16`, `hard_cap 12`, `planned_logical_calls 11`).
- Both challengers raised **no challenge** on any of the 5 disputes and offered
  no counter-evidence; no minority opinions were recorded. Absence of challenge
  is not independent confirmation, and the judge did not treat it as such — the
  findings in §3–§5 rest on the anchor verification and the judge's own reading.
- No reviewer role vetoed; `deterministic_failure: false`.

## 9. What a reader may rely on

- **Provable from the supplied evidence:** the fee (USD 10,000), the recorded
  payment (USD 12,000), the +USD 2,000 difference, the 30-day-from-acceptance
  term, the absence of any acceptance date or signature, the absence of any
  contract↔payment cross-reference, and the absence of invoice, bank and
  amendment records.
- **Lean, with stated preconditions:** that P-001 relates to SYN-SKILL-001 at
  all. Every candidate flagged this as an assumption; none treated it as
  established.
- **UNKNOWN, and not resolvable from this material:** the cause of the +2,000;
  the acceptance date, and therefore the due date and timeliness; contract
  execution status; payer/payee identity; whether the register is complete.

Nothing in this verdict asserts wrongdoing of any kind.
