# Judge Verification Record

Run `20261206-045731-e65dc84e` · strategy `debate` · review depth `Deep` · workspace `Document`
Blind state at time of writing: `SEALED`. No identity file was read.

## 1. Verification layers used

Four independent layers were applied. They are recorded separately because they
do **not** agree on every slot.

| # | Layer | Command / artifact | Scope |
|---|---|---|---|
| L-a | Legacy per-finding verify | `arena.py verify <run_id> --slot <S> --finding <id>` | 28 findings, all slots |
| L-b | Judge's own excerpt check | host re-read of `skill-work3/input/` vs every `excerpt_or_value` | 61 refs |
| L-c | Deterministic evidence layer | `review/report.json → evidence_domain.deterministic` | 28 claims, 61 ref checks |
| L-d | Deep Evidence/Domain batch | `review/l3l4/evidence-domain.json` + `review/report.json → evidence_domain.claims` | 22 claims (post-correction snapshot v2) |

Input integrity: the three input SHA-256 values were recomputed on the host and
match `judge/packet/input-manifest.json` exactly
(`6311a8d2…`, `1eaa06d2…`, `fab26d9e…`), so the material judged is byte-identical
to the material the workers received.

## 2. L-a — legacy per-finding verify (all 28 findings)

Every finding in every slot returned `status: verified`, with
`excerpt_matched: true`, `locator_matched: true`, `locator_supported: true` on
every check.

| slot | findings verified | checks | result |
|---|---|---|---|
| A | F-01…F-07 (7) | 19 | all verified |
| B | F-01…F-07 (7) | 14 | all verified |
| C | F1…F6 (6) | 15 | all verified |
| D | F-001…F-008 (8) | 13 | all verified |

## 3. L-b — judge's independent excerpt check

All 61 `excerpt_or_value` strings across the four `result.json` files were
searched verbatim in the corresponding input file. **0 failures.** Every quoted
excerpt exists exactly as written in the supplied material. No candidate
fabricated a locator, cell, row, or excerpt.

## 4. L-c — deterministic evidence layer (authoritative for anchor binding)

`ref_checks: 61`, `referenced_anchors: 46`, `resolved: 7` unique anchors,
`unresolved: 0` at the layer level, `tool_rounds: 61`.

Per-claim outcome:

| slot | claims | verified | unresolved | checks performed |
|---|---|---|---|---|
| A | 7 | 7 | 0 | 19 |
| B | 7 | 7 | 0 | 14 |
| **C** | **6** | **0** | **6** | **0** |
| D | 8 | 8 | 0 | 13 |

Every one of C's 15 evidence refs failed with
`{"anchor_id": null, "reason": "anchor id does not resolve against the frozen dictionary"}`
— 1 + 2 + 3 + 2 + 4 + 3 = 15, exactly C's ref count. C is the only candidate that
supplied **no `anchor_id` and no `input_snapshot_id` on any ref**, and the only
one that prefixed `relative_path` with `input/` (e.g. `input/contract.md`),
which does not match the frozen anchor dictionary's path key (`contract.md`).
Because no ref resolved, **zero** L1–L4 checks were executed for C: the layer
could not test C's citations at all, it did not refute them.

## 5. L-d — Deep Evidence/Domain batch and correction

The Deep chain ran baseline → claims v1 → 5 disputes → 2 challengers →
correction → claims v2 → one Evidence/Domain batch → chief arbitration.

- `review/correction/correction.json`: `action: "withdraw"`,
  `withdrawn_claim_ids: ["C:F1","C:F2","C:F3","C:F4","C:F5","C:F6"]`.
  Snapshot v1 `3b88b555…` → v2 `538cc8a0…`.
  Rationale recorded by the chain: C's claims carry unresolved citations, and
  each C statement duplicates a claim already carried by A, B and D with
  verified anchors, so withdrawal removes every unresolved citation without
  losing supported content. `accepted_new_claims: []`, `refused_new_claims: []`.
- Evidence/Domain batch (`evaluator_source: http_api`) over snapshot v2:
  `claims_required: 22`, `claims_answered: 22`, `uncovered_claims: []`,
  `unsupported_citations: []`, `refused_claims: []`.
  All 22 answered claims: `support: supported`, `sufficiency: sufficient`,
  `counter_refs: []`.
- C's 6 claims appear in `review/l3l4/evidence-domain.json` with
  `support_status: null`, `sufficiency_status: null`, `reason: null`,
  `supporting_refs: []` — present as records, never evaluated.
- 5 disputes, 2 challengers each: **no challenger raised a challenge** and no
  counter-evidence was offered (`unmatched_challenges: []`,
  `minority_opinions: []`).
- Chief arbitration: all 5 disputes `resolution: "accepted"` — A:F-04, A:F-06,
  B:F-03, B:F-05, D:F-007.
- `report.json`: `completed: true`, `incomplete: false`,
  `deterministic_failure: false`, `rank: null`.

## 6. The one material verification divergence

**L-a says C is verified. L-c says C is unresolved. Both are true statements
about different things, and the difference decides the run.**

- L-a resolves `relative_path` + `locator` + `excerpt` against the source file
  directly. It tolerates the `input/` prefix and does not require an anchor id,
  so C passes.
- L-c is the frozen-anchor dictionary layer that the Deep chain depends on. With
  `anchor_id: null` on all 15 refs, nothing binds, so no check can run and the
  claim is `unresolved`.

C's *content* is textually accurate — L-b confirms all 15 of its excerpts
verbatim, and its arithmetic and boundary statements are correct. What C lacks is
**traceability into the frozen anchor dictionary**, which is precisely what the
Deep chain requires in order to evaluate a claim at all. The chain therefore
withdrew all six C claims rather than scoring them.

This is recorded as a traceability failure, not as a factual error and not as
dishonesty. It is also the reason the judge does not treat L-a's "verified" as
sufficient for slot C.

## 7. Verified findings that survive (evidence-supported, per slot)

Common to all four candidates, and confirmed by the judge's own baseline:

- contract fee USD 10,000 — `contract.md` line 5, `Fee: USD 10,000.`
  (anchor `Ab7e89e8f67cb4ac8`)
- recorded payment USD 12,000 — `payments.csv` line 2 / data row r1,
  `amount_usd` = `12000` (anchor `A485078d57ebb84d0`)
- difference +USD 2,000 = 12,000 − 10,000; 20% of the fee
- payment term "within 30 days of acceptance", acceptance date not recorded —
  `contract.md` line 6 (`A27aacf86221ca019`) and `acceptance-note.txt` line 1
  (`Ac7333c0a22770775`) → due date not computable, timeliness indeterminate
- no shared identifier links P-001 / INV-001 / BT-9001 to SYN-SKILL-001
- no invoice, bank record, amendment or signature supplied
- no finding of fraud, embezzlement, intentional overpayment, overdue status,
  delivery completion or revenue misstatement — **no candidate crossed this
  boundary**

Unique, evidence-supported contributions:

- **A:F-06** — the missing cross-reference key stated as a standalone `fact`
  with 4 anchors; arbitrated `accepted`.
- **A:F-02 limitation** — `2026-11-01` is not identified as initiation,
  settlement or posting date. No other candidate raised this.
- **A:F-01 limitations** — fee not stated as tax-inclusive/exclusive; payer and
  payee roles not identified.
- **B:F-03** — the +2,000 classified as `inference` rather than `fact`,
  explicitly because the comparison presupposes the unestablished linkage. Most
  conservative taxonomy in the run.
- **B:F-03 limitation** — discloses that the `payments.csv` header row has no
  anchor in the frozen dictionary and is therefore unverified by anchor. Only
  candidate to disclose a limit of its own verification.
- **B:F-07** — cites `contract.md` line 1 `# Synthetic Skill Contract`
  (`A187eee1b933b926f`), the only use of that anchor.
- **D:F-005 limitations** — the contract does not say whether the 30 days are
  calendar or business days; and no alternative timing test exists (no
  invoice-issuance deadline, fixed payment date, or late-payment consequence).
  Neither point was raised by any other candidate.
- **D:F-002 limitation** — the row has no currency field; USD is inferred from
  the column name `amount_usd`.
- **D:F-003 limitation** — the 20% ratio is arithmetically consistent with a 20%
  uplift, explicitly labelled an unverified hypothesis and not an explanation.
- **D:F-007** — delivery/performance completion indeterminacy as its own
  finding; arbitrated `accepted`.
- **D:F-008** — USD 2,000 as an unallocated residual; "do not close the contract
  balance until the USD 2,000 is supported and classified".

## 8. Rejected / unsupported / unresolved

- **Rejected: none.** No candidate asserted a prohibited inference, invented a
  locator, misquoted an excerpt, or presented an assumption as a fact.
- **Withdrawn by the Deep chain: C:F1–C:F6** — see §5 and §6. Withdrawn for
  unresolved citations, not for being wrong.
- **Unresolved by evidence (genuinely indeterminate, correctly left open by
  every candidate):** the cause of the +2,000; whether P-001 belongs to
  SYN-SKILL-001; the acceptance date and therefore the due date and timeliness;
  contract execution status; payer/payee identity; completeness of the register.
- **Unresolved in the tooling:** `verification.json` in all four candidate
  packets reads
  `{"passed": false, "reason": "acceptance_argv_not_configured", "status": "NOT_VERIFIED"}`
  — the configured `acceptance_argv` is `null`, so **no independent acceptance
  command ran for any worker**. Eligibility was decided by other means
  (`valid_count: 4`, all `eligible: true`). This is a real degradation and is
  carried into the delivery report.
- **Deterministic baseline limitation:** `review/baseline/baseline.json`
  records `coverage_limitations: ["contract-named files were supplied but no
  contract amount could be read"]` and produced only one expected check
  (`row:P-001` = `12000.00`). The contract-terms extractor
  (`arena.review.contract-terms/1.0`) did not read the fee from `contract.md`.
  This weakens the deterministic baseline, not the candidates: the fee anchor
  `Ab7e89e8f67cb4ac8` exists and every candidate cited it correctly, and the
  Evidence/Domain batch still evaluated the fee claims as supported.
- `ai_baseline: null` — the optional input-only AI baseline was not produced.

## 9. Quorum

`valid_count: 4`, `partial_quorum: false`, `ranking_allowed: true`,
`status: READY_FOR_JUDGE`. Four valid candidates, so anonymous comparison and
ranking are permitted. No worker failed, produced text only, or violated the
schema; all four `result.json` files validate against
`schemas/worker-result.schema.json` with 0 errors.
