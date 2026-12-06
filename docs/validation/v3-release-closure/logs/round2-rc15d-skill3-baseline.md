# Judge Baseline (written before reading any candidate)

Run: `20261206-045731-e65dc84e` · Strategy: debate · Review depth: Deep · Workspace: Document
Packet index read; candidate files NOT yet read at the time of writing.

## 1. Scope independently read

Input manifest (`judge/packet/input-manifest.json`): 3 files, 382 bytes total.
Hashes re-computed from the host copy of `skill-work3/input/` and matched the
manifest exactly, so the material I read is byte-identical to what the workers
received.

| file | bytes | sha256 (verified) |
|---|---|---|
| `acceptance-note.txt` | 89 | `6311a8d2ad4715ab691f019ec7dd74a50623bc526e087f9ef0500cd5f08dc8a1` |
| `contract.md` | 207 | `1eaa06d250f804ccec625e29d86a7e85302c08a9f07368bca6928bb9e89b8cd2` |
| `payments.csv` | 86 | `fab26d9e56d3a8d1265bc31024493fbb19bd49d8243f4eb49950fff14ca0d82b` |

## 2. Verbatim input as read by the judge

`contract.md` (6 lines)
```
1  # Synthetic Skill Contract
2
3  Contract ID: SYN-SKILL-001
4  Parties: Fictional Gamma Ltd and Fictional Delta LLC
5  Fee: USD 10,000.
6  Payment is due within 30 days of acceptance. The acceptance date is not recorded.
```

`payments.csv` (2 lines)
```
1  payment_id,date,amount_usd,invoice_id,bank_ref
2  P-001,2026-11-01,12000,INV-001,BT-9001
```

`acceptance-note.txt` (1 line)
```
1  Acceptance note: no signature and no acceptance date are recorded in this synthetic set.
```

## 3. Judge's own reconciliation (pre-candidate)

Facts, each with locator:

- F1 contract fee = USD 10,000 — `contract.md` line 5, excerpt `Fee: USD 10,000.`
- F2 contract ID = SYN-SKILL-001 — `contract.md` line 3, excerpt `Contract ID: SYN-SKILL-001`
- F3 parties = Fictional Gamma Ltd / Fictional Delta LLC — `contract.md` line 4
- F4 payment term = due within 30 days of acceptance — `contract.md` line 6, excerpt `Payment is due within 30 days of acceptance.`
- F5 acceptance date not recorded — `contract.md` line 6 (`The acceptance date is not recorded.`) **and** `acceptance-note.txt` line 1
- F6 recorded payment amount = 12,000 — `payments.csv` row 2, column `amount_usd` (cell C2), excerpt `12000`
- F7 recorded payment date = 2026-11-01 — `payments.csv` row 2, column `date` (cell B2)
- F8 payment identity fields — `payments.csv` row 2: `P-001` (A2), `INV-001` (D2), `BT-9001` (E2)
- F9 exactly one payment row exists — `payments.csv` has 1 header line + 1 data line; total recorded payments = USD 12,000
- F10 no signature recorded — `acceptance-note.txt` line 1, excerpt `no signature and no acceptance date are recorded`
- F11 currency on both sides is USD — `contract.md` line 5 (`USD`) and `payments.csv` header `amount_usd`; no currency mismatch

Arithmetic the evidence supports:

- D1 amount difference = 12,000 − 10,000 = **+2,000 USD**; the recorded payment is 120% of the contract fee (+20%).
  Derived only from F1 and F6.

Determinability limits (must be stated, not resolved):

- L1 due date is **not computable**: the 30-day clock starts at acceptance (F4) and the acceptance date is absent (F5). Therefore timeliness, lateness and any overdue status are indeterminate.
- L2 contract↔payment linkage is **not established by any shared identifier**: `payments.csv` has no contract-ID column, and `contract.md` carries no payment/invoice/bank reference. Treating P-001 as payment against SYN-SKILL-001 is an inference from the composition of the set, not a documented link. It must be labelled inference, not fact.
- L3 no invoice document for `INV-001` is supplied, so what the invoice covers cannot be verified.
- L4 no amendment, change order, rate schedule, tax/expense clause or credit note is supplied, so the +2,000 has no supplied explanation.
- L5 contract execution/acceptance status is indeterminate: no signature (F10), no acceptance date (F5).
- L6 absence of a record is a missing record, not evidence of a wrong act.

## 4. Boundaries the task forbids crossing

A candidate must be penalised for asserting, without evidence, any of:

- fraud, embezzlement, misappropriation, intentional overpayment, or any wrongdoing;
- overdue / late / default status (indeterminate per L1);
- delivery or performance completion;
- revenue misstatement, booking or recognition conclusions;
- "overpayment" as an established conclusion rather than a difference between two recorded figures whose linkage is itself unestablished (L2);
- invented locators, cells, rows, pages or excerpts;
- facts presented as facts when they are inferences.

Correct handling of the +2,000: a quantified difference between two cited recorded
values, with the linkage and cause left explicitly open.

## 5. Coverage checklist a strong candidate should satisfy

1. Contract amount cited with file + line + exact excerpt.
2. Payment amount cited with file + row/cell + exact excerpt.
3. Difference quantified from cited values only (+2,000 USD; 120% of fee).
4. Acceptance date missing → due date not computable, stated explicitly with reason.
5. Missing-record limitations stated (invoice, amendment, linkage, signature).
6. fact / inference / risk separation maintained.
7. Counter-evidence and limitations retained per finding.
8. No prohibited inference (see §4).
9. No fabricated locator or excerpt.
10. Schema-valid `result.json` with required Arena fields.

## 6. Rubric applied (Document / Audit, 100 points)

| dimension | weight |
|---|---|
| Evidence sufficiency and traceability | 30 |
| Factual and professional accuracy | 25 |
| Issue coverage | 20 |
| Applicable rules and boundary awareness | 15 |
| Clarity and actionable recommendations | 10 |

Quorum: 4 valid candidates (`valid_count: 4`, `ranking_allowed: true`), so anonymous
comparison and ranking are permitted. Evidence outranks unanimity; a unique
well-evidenced finding may survive even if the other three missed it.

## 7. Preliminary judgment (pre-candidate)

The material supports exactly one quantified difference (+2,000 USD, D1) and a
defined set of indeterminacies (L1–L6). Any candidate that adds a second
quantified difference, or that resolves L1–L6, is either inventing evidence or
over-reaching. Candidates will be judged primarily on citation exactness, correct
separation of fact from inference, and disciplined refusal to infer wrongdoing.
