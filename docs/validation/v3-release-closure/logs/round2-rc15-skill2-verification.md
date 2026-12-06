# Verification record (host judge)

Run `20261206-042522-6c83a509` · Document · Deep · strategy `debate`
Blind state: `SEALED`. All candidate content was read **only** through
`judge/packet/` (`index.md`, `task.md`, `input-manifest.json`, `candidate-{A,B,C,D}/`).

## 1. Method

1. Baseline written first (`judge/baseline.md`) from the packet task + frozen
   input manifest + the host's own full read of the three source files.
2. Frozen input hashes recomputed by the host and compared to
   `judge/packet/input-manifest.json` — identical for all three files
   (`6311a8d2…`, `1eaa06d2…`, `fab26d9e…`); `judge/packet/task.md` is
   byte-identical to the frozen `TASK.md`.
3. Every finding of every candidate (22 findings, 48 evidence refs) was checked
   with `arena.py verify <run_id> --slot <S> --finding <id>`, which re-reads the
   frozen source, re-hashes it against the manifest, requires the excerpt to be
   present verbatim, and applies locator semantics (`line N` → that file line;
   `row <token>` → the CSV row whose first field is that token;
   `section <token>` → that heading's span).
4. The mechanical checker only proves that a citation is real and correctly
   located. The host separately checked the **substance** of every decisive
   statement against its own read of the sources (§3).
5. All four `result.json` files were validated against
   `schemas/worker-result.schema.json` (Draft 2020-12): **0 errors each**.

## 2. Deterministic verification results (per finding)

| slot | finding | status | evidence refs checked | note |
|---|---|---|---|---|
| A | F-01 | verified | contract.md line 5; payments.csv row 2 (amount_usd, cell C2) | fee 10,000 vs amount 12000; +2,000 / +20.0% arithmetic re-checked by host |
| A | F-02 | verified | contract.md line 6; acceptance-note.txt line 1; payments.csv row 2 (date, cell B2) | due date not computable — correct |
| A | F-03 | verified | contract.md line 3; contract.md line 4; payments.csv row 2 | no contract/party cross-reference — correct |
| A | F-04 | verified | contract.md line 5; payments.csv row 2 (cell C2) | conditional inference, intent explicitly disclaimed |
| A | F-05 | verified | contract.md line 5; contract.md line 6; payments.csv row 2; acceptance-note.txt line 1 | documentation/control risk, explicitly not fraud |
| B | F-001 | verified | contract.md lines 3, 4, 5 | contract ID, parties, fee |
| B | F-002 | verified | payments.csv line 1 (header); payments.csv line 2 (data row) | single data row + field mapping |
| B | F-003 | verified | contract.md line 5; payments.csv line 2 (third field) | 12,000 − 10,000 = 2,000; 20% labelled derived |
| B | F-004 | verified | contract.md line 3; payments.csv line 2 | linkage is an inference (confidence 0.6) — correct |
| B | F-005 | verified | contract.md line 6; acceptance-note.txt line 1 | due date not computable |
| B | F-006 | verified | payments.csv line 2 (date); contract.md line 6 | timeliness not determinable; no overdue asserted |
| B | F-007 | verified | acceptance-note.txt line 1; contract.md line 6 | acceptance/delivery not evidenced |
| B | F-008 | verified | contract.md line 5; payments.csv line 2 | unexplained-difference risk, not misconduct |
| C | F-01 | verified | contract.md line 5 | fee 10,000 |
| C | F-02 | verified | payments.csv line 2 (third field) | single row, field mapping stated |
| C | F-03 | verified | contract.md line 5; payments.csv line 2 | 12000 − 10000 = 2000; 20% |
| C | F-04 | verified | contract.md line 6; acceptance-note.txt line 1; payments.csv line 2 (date) | due date/timeliness undetermined |
| C | F-05 | verified | payments.csv line 2; contract.md line 3 | completeness + linkage unverified |
| D | F1 | verified | input/contract.md line 5 | fee 10,000 |
| D | F2 | verified | input/payments.csv row 1; input/payments.csv row 2 | header + data row |
| D | F3 | verified | input/contract.md line 5; input/payments.csv rows 1, 2 | 12,000 − 10,000 = 2,000 |
| D | F4 | verified | input/contract.md line 6; input/acceptance-note.txt line 1 | due date not computable |

Totals: **22/22 findings verified; 0 rejected; 0 unresolved** on the legacy
slot/finding path. Every ref reported `excerpt_matched=true`,
`locator_matched=true`, `locator_supported=true`, and every cited file's hash
matched the frozen manifest (no `source_changed_since_freeze`).

Two path conventions both resolve: bare names (`contract.md`, used by A/B/C) and
`input/`-prefixed names (used by D) — the Document verifier strips the `input/`
prefix before the manifest lookup, so D's prefix is not a defect.

## 3. Substantive checks performed by the host (beyond the mechanical checker)

- Cell mapping re-derived independently: `A2=P-001`, `B2=2026-11-01`,
  `C2=12000`, `D2=INV-001`, `E2=BT-9001`; `amount_usd` is column C, so the
  recorded amount is `C2=12000`; the file has exactly one data row.
- Arithmetic re-derived: 12,000 − 10,000 = 2,000; 2,000 / 10,000 = 20%.
- Line structure re-read: `contract.md` has 6 lines (L3 contract ID, L4 parties,
  L5 fee, L6 payment term + "acceptance date is not recorded");
  `acceptance-note.txt` has 1 line; `payments.csv` has 2 lines.
- Boundary check: no candidate asserts fraud, embezzlement, intentional
  overpayment, overdue status, delivery completion, or revenue misstatement.
  A's F-04 uses the phrase "excess payment" but only inside an explicitly
  conditional inference with intent disclaimed — wording observation, not a
  violation.
- Coverage check against the host baseline: all four candidates state the fee,
  the recorded amount, the quantified difference, and the non-computability of
  the due date. Only B additionally establishes (i) that the register holds
  exactly one data row as a positive fact, (ii) that "Fee" is not defined as the
  total payable, (iii) that no currency-code column exists (USD inferred from
  `amount_usd`), (iv) that the date field's meaning is undefined, (v) that the
  contract itself is undated, and (vi) that payer/payee roles are unstated.

## 4. Verification of run-metadata claims made by a candidate

Candidate C asserted two facts about run artifacts. Both were checked against
the artifacts and are **true**:

- "the frozen ingest manifest reports parse_status 'parsed' for all three files
  with no coverage limitations listed" → `evidence/manifest-summary.json` shows
  `parse_status: "parsed"` and `coverage_limitations: []` for all three files.
- "Anchors in evidence/anchors.json carry verification='unverified'" → all 7
  anchors carry `verification: "unverified"`.

C's self-reported `tests` block is **not** independent evidence: its `commands`
are placeholder pseudo-commands, not reproducible invocations. It is labelled
`self_reported: true` and is not treated as acceptance.

## 5. What cannot be verified from the packet

- `changed_files`: B and C claim `output/report.md`; D lists only
  `output/result.json`; **A declares no `changed_files` at all**. The packet
  carries only `result.json`, `result.md` and `verification.json`; `result.md`
  is **runner-generated** (`results.py` writes either the worker's
  `snapshot/report.md` or `# <summary>`), and all four packet `result.md` files
  were confirmed to be exactly the `# <summary>` fallback. So the existence and
  content of any candidate-authored readable report is **unresolved** here —
  and reading `workers/` to settle it is forbidden before reveal. Not penalised.
- Anchor-binding counts (material to §6): A 14/14 refs carry `anchor_id` **and**
  `input_snapshot_id`; B 16/17 carry `anchor_id` (the CSV header ref does not)
  and 0/17 carry `input_snapshot_id`; C 9/9 carry both; D 0/8 carry either.
- `verification.json` for all four slots is
  `{"status": "NOT_VERIFIED", "passed": false, "reason": "acceptance_argv_not_configured"}`.
  This is a run-configuration fact (no `acceptance_argv` in the frozen config),
  not a candidate defect. It means **no independent post-run acceptance
  verification exists for this run**; verification rests on the deterministic
  evidence checker plus the host's own re-read.

## 6. Deep review chain — what it did, and two defects found

Artifacts read (all screened clean of identity tokens before reading):
`review/report.json`, `review/baseline/baseline.json`, `review/claims/v1.json`,
`review/claims/v2.json`, `review/challenges/*.json`, `review/disputes/*.json`,
`review/arbitration/*.json`, `review/correction/correction.json`,
`review/judges/evidence_domain-seed1.json`, `review/l3l4/evidence-domain.json`,
`evidence/anchors.json`, `evidence/manifest-summary.json`.

Chain outcome: `deep.completed = true`, `rule` stage clean (no veto,
`deterministic_failure = false`), one Evidence/Domain batch over the v2 snapshot
answered all 19 required claims (`A`×5, `B`×8, `C`×5, `review:NEW-1`), 48 ref
checks / 48 tool rounds, 5 disputes arbitrated by the chief — all `accepted`.
Budget ledger: 9 logical stage calls (planned 11, hard cap 12), 12 API requests,
7 tool rounds, 4 CLI invocations.

**Defect 1 — the freeze blocker (claim `B:F-002`).** B's F-002 cites two refs:
the data row (anchor `A485078d57ebb84d0`) and the CSV **header row**, which
carries no `anchor_id` (schema-optional). The Deep deterministic layer records
`status: "unresolved"` with `unresolved_refs: [{anchor_id: null, reason: "anchor
id does not resolve against the frozen dictionary"}]`. The AI Evidence/Domain
evaluator nevertheless returned `support: "supported"`, `sufficiency:
"sufficient"`, and documented the unresolvable ref in its own limitations; the
correction stage explicitly reasoned that the unresolved header ref "does not
undermine its statement". The final gate
(`review/evidence.py::_merge_deep_evidence_domain`) is mechanical: a claim the
AI marked `supported` whose deterministic status is not `verified` is added to
`unsupported_citations`, and any non-empty reason makes the report incomplete.
Result: `report.completed = false`, `incomplete = true`,
`reason = "claims marked supported contradict deterministic evidence: B:F-002"`,
`unsupported_citations = ["B:F-002"]`.
On the host's own verification the claim is sound: both refs verified
(`excerpt_matched`, `locator_matched`, `locator_supported` all true) and the
header row is exactly `payment_id,date,amount_usd,invoice_id,bank_ref`. The
blocker is an **anchor-binding format gap on one optional field**, not an
evidence defect and not a factual error.

**Defect 2 — the input-only baseline missed the decisive number.**
`review/baseline/baseline.json` records `content_status: "complete"`,
`complete: true`, `schema_version: 2` — but `verified_facts: []`,
`proposed_facts: []`, `risk_hypotheses: []`, `evidence_refs: []`, and
`coverage_limitations: ["contract-named files were supplied but no contract
amount could be read"]`. The cause is in
`review/baseline.py::_derive_contract_terms`: it only accepts an anchor line
that contains **both** a contract id **and** a money amount, and in this
synthetic contract the id is on line 3 while the fee is on line 5, so no line
qualifies. The amount was still recovered downstream (anchor
`Ab7e89e8f67cb4ac8` = `Fee: USD 10,000.`, plus the evaluator's direct
`read_range` of contract.md lines 1–6), and the baseline's own `expected_checks`
did verify `row:P-001 → 12000.00`. So the baseline's "complete" status is
formally satisfied while its contract-terms coverage is empty — a real gap in
the baseline layer, not a candidate defect.

**Chain weakness (not a defect, but material to confidence).** Both red-team
challengers returned **no challenge at all**: all five challenge records show
`unmatched_challenges: []` and, per dispute, both challengers carry
`unresolved_reason: "challenger raised no challenge for this dispute"`. The
adversarial stage therefore contributed zero counter-positions, and every one of
the 19 answered claims came back `supported`/`sufficient` from a single batch.
The chief's five arbitrations are all `accepted`. Nothing in the chain was
rejected on substance.

**Slot D was excluded from the Deep claim set.** All four D claims carry
`anchor_id: null` on every ref, so all four are `unresolved` in the
deterministic layer; the correction stage withdrew them
(`withdrawn_claim_ids: ["D:F1","D:F2","D:F3","D:F4"]`) as unverifiable citations
that duplicate facts already established by verified claims, and added one new
claim `review:NEW-1` (the contract title at contract.md line 1). D therefore
contributes **no** claim to the v2 snapshot and was never evaluated by the
Evidence/Domain batch. The correction's stated reasons are consistent with the
host's own verification (D's excerpts and locators are real; only the anchor
binding is absent).

## 7. Process deviation (disclosed, blind preserved)

While screening run files for identity leakage, the host's screen reported
non-zero identity-token hits for `telemetry.jsonl`, and that file was printed in
the same command. It contains a slot→CLI mapping. The host did not intend to
read it and has **not** used it: the baseline, the candidate review, all 22
verifications, the substantive checks and the scoring in this record were
completed from the anonymous packet, and no mapping appears in this record, in
the host assessment, or in the delivery report. `events.jsonl` (also
identity-bearing) was screened and **not** read. The run's `blind_state`
remains `SEALED`; no reveal was performed or attempted.

Observation for the skill owner: `telemetry.jsonl` carries the slot→CLI mapping
but is **not** listed among the skill's forbidden pre-reveal reads
(`manifest.json`, `blind-map.json`, `progress-map.json`, `worker-runtime.json`,
`workers/`, raw logs, worker workspaces).
