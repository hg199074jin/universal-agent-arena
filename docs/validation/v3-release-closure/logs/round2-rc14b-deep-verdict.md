# Operator verdict — 20261206-032606-484aa482

Synthetic Document Deep review (strategy=debate, depth=Deep), four eligible
candidates, frozen role plan 11/12. The operator read the frozen baseline, the
ClaimSnapshot v2, the five arbitration records and the primary inputs before
this verdict; worker identities were still sealed.

## Result

- Review completed: **True**; no deterministic veto; no uncovered or refused
  claim.
- Evidence/Domain evaluator provenance: **http_api** (local `tad-main` route).
- Required claims answered: **36/36**; evaluator support **36/36 supported**
  (33 sufficient, 3 insufficient).
- Deterministic reference checks: **208**.
- Deep roles: 4 workers, baseline, two challengers, one correction, one
  Evidence/Domain batch, one chief arbitration pass. The two challengers
  raised no counter-challenge on the five top disputes; the chief preserved
  the limitations instead of inventing disagreement. The correction added one
  new claim (`review:NEW-1`) with new anchor evidence; it was re-evaluated by
  the same Evidence/Domain batch.
- Operator decisions: **32 accepted**, **1 rejected**, **3 left unresolved**
  (the supported-but-insufficient claims B:F-08, D:F-004, D:F-009, whose
  factual premises are verified but whose conclusions the supplied set cannot
  settle).

## Evidence-backed content

The claims record, within the supplied synthetic documents: payments total USD
130,000 against a USD 120,000 contract fee (USD 10,000 excess); INV-002 is
recorded twice for USD 30,000 with distinct dates and bank references; the
supplied ledger has only the BT-002 INV-002 entry and no BT-003/P-003 entry;
Accounts Receivable debits total USD 100,000 while the revenue credit is USD
120,000 (USD 20,000 imbalance); full revenue was recognised on 2026-11-30
without documented acceptance, delivery, or invoice evidence; the CSV and XLSX
registers agree row-for-row; and the memo's four observations match the primary
documents. All six input files were independently re-read by the operator;
the arithmetic is reproducible from the frozen files.

## Boundaries and operator findings

- The three insufficient claims are **not delivered as facts**; they remain
  visible as unresolved questions. No claim establishes fraud, an actual
  duplicate transfer, overdue status, delivery completion or revenue
  misstatement.
- `review:NEW-1` is rejected. Its text-typed-date fact is verified, but its
  blanket phrase "no cross-format or cross-document value discrepancy"
  conflicts with the P-003/BT-003 ledger gap acknowledged in the same
  sentence. The claim is not deliverable without rewording.
- Operator spot checks with `arena verify` on raw candidate findings (A:F01,
  B:F-03, C:F-06, D:F-005) returned `rejected` because several raw locator
  strings ("data row 1; file line 2") and composite XLSX excerpts do not match
  the verifier's exact locator/excerpt shape. The claim-level anchor records
  (row ids, cell values, contract line) are exact and were re-read directly;
  the review's ClaimSnapshot, not the raw candidate citation strings, is the
  delivered source. This is recorded as a citation-format limitation, not a
  business contradiction.
- No ranking is produced. The four candidates were evaluated as one shared
  evidence base; the review chain did not select a winner, and the operator
  does not substitute a vote-based ranking for evidence.

The operator read the claim set and the underlying anchors; the arithmetic is
independently reproducible from the frozen files.
