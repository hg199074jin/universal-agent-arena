# Independent Round-2 review record

Reviewer: independent general-purpose reviewer agent (separate context, no
repository edits). Model-family independence cannot be proven; the record is
based on independently executed commands and raw output, not implementer
claims.
Scope: RC1 `27bf2822e41c878d722a1613532741672eb003b3` against baseline
`8513b7844b87739e0df4bb4df9dc0e5293ff5d71`; product runtime, tests, delivery
gates, benchmark aggregation, Web authz, backup/restore, evidence logs, G11.
Date: 2026-12-05.

## Verdict at RC1

**NO — 0 open P0, 2 open P1.** Product code was unchanged during the review
(`git diff 27bf282 -- scripts/arena` empty). Both P1s were reproduced with
independent commands. RC1 is therefore not releasable even before the G11
block is considered.

## P1-1 — one payment row cited twice is certified as a duplicate payment

Files: `scripts/arena/review/support.py:160-171` (`_rows` did not deduplicate
evidence references), `:235-244` (the duplicate rule counted references, not
distinct source rows).

Reproduction at RC1:

```bash
cd <repo> && PYTHONPATH=scripts:. python3 - <<'PY'
from arena.review.support import evaluate_support
a = {"anchor_id":"A","file_id":"F","locator_type":"csv",
     "locator_payload":{"path":"ledger.csv","row_id":"r4"},
     "excerpt_or_value":"P004,2025-02-02,C03,INV003,3800.00,paid"}
c = {"claim_id":"A:F-2",
     "statement":"C03/INV003 存在重复支付，同一发票被支付两次。",
     "evidence_refs":[{"anchor_id":"A"},{"anchor_id":"A"}]}
out = evaluate_support(c, {"A":a},
    [{"relative_path":"ledger.csv",
      "columns":["id","date","contract","invoice","amount","payment_status"]}])
print(out["support_status"], out["sufficiency_status"], out["reason"])
PY
```

Observed at RC1: `supported sufficient 2 paid rows share contract/invoice
('C03', 'INV003')`.

End-to-end reproduction with the RC07 fixture: a worker cites `r4` twice,
review records a `supported/sufficient` immutable support record, the operator
accepts it, and `build_delivery(..., "fusion")` plus Word/Excel/PDF export all
contain `C03/INV003 存在重复支付，同一发票被支付两次。`. This violates
RC07/G06: a verbatim-but-wrong duplicate claim must be rejected, not delivered.

Fix in RC2 `99645ac`: `_rows` now deduplicates by `(path, row_id)` (falling back
to anchor id), so repeated citations of one source row count once. New
regression: `tests/unit/review/test_release_closure_rc07.py::
test_repeating_the_same_payment_row_is_not_a_duplicate`, covering support,
delivery body and Word/Excel/PDF exclusion. RED at RC1:
`logs/red-rc12-duplicate-anchor.log` (fails `supported != contradicted`);
GREEN: `logs/green-rc12-duplicate-anchor.log` (8 tests OK).

## P1-2 — empty-scoped `/history/metrics` leaks the global oracle count

Files: `scripts/arena/benchmark/aggregation.py:1644-1645` returned global
`oracle_points`/`caller_oracle_points` when `scope=[]`;
`scripts/arena/web/app.py:1852-1864` passes `scope=sorted(session.run_ids)` for
a scoped read-only session, so a session with zero authorized runs received the
global count.

Reproduction at RC1:

```bash
cd <repo> && PYTHONPATH=scripts:. python3 - <<'PY'
import tempfile
from pathlib import Path
import arena.benchmark.aggregation as a
a.resolve_oracle_points = lambda _root: ["P1", "P2", "P3"]
r = a.evaluate(Path(tempfile.mkdtemp()), cohort="production", scope=[])
print("oracle_points", r["oracle_points"], "caller_oracle_points",
      r["caller_oracle_points"], "units", r["units_total"], "scope", r.get("scope"))
PY
```

Observed at RC1: `oracle_points 3 caller_oracle_points 3 units 0 scope []`.
A scoped session with no authorized runs could learn the global oracle-point
count through `/api/v1/history/metrics`, contrary to RC05/02-D (“empty scoped
sessions must not leak other cases/counts/content/identity/paths/costs”).

Fix in RC2 `99645ac`: scoped evaluation reports only its own unit oracle total;
an empty scope reports 0 and `oracle_state="not_available"` without exposing
whether a global oracle exists. New tests:
`tests/unit/review/test_release_closure_rc10.py::
test_scoped_empty_evaluation_does_not_leak_global_oracle_count` and
`tests/security/test_release_closure_rc05.py::
test_empty_scoped_metrics_does_not_leak_global_oracle_count`. RED at RC1:
`logs/red-rc12-scoped-oracle-leak.log` (`3 != 0`); GREEN:
`logs/green-rc12-scoped-oracle-leak.log` (4 tests OK).

## P2 findings (non-blocking, recorded)

1. Ingest reads CSV/text before applying caps and re-parses the whole PDF per
   page; bounded parsing is not proven at the ingest layer
   (`evidence/ingest.py`, `evidence/formats.py`).
2. Identical state-transition retry raises `StateError` instead of returning the
   original event (`runtime/lifecycle.py:80-102`); contract B1 expects safe
   retry.
3. Support-record crash window: an existing identical artifact is returned
   without ensuring its `CLAIM_SUPPORT_RECORDED` event exists
   (`review/support.py:631-638`).
4. Delivery winner selection reads `judge/scorecard.json` without re-checking
   `freeze.json`; a post-freeze scorecard edit could change the delivered slot
   (`delivery/synthesis.py:696-706`, `:944-958`).
5. Build approval requires `operation_set_sha256` but does not recompute it
   (`delivery/build_apply.py:439-464`); `plan_hash` still covers operations.
6. `/api/v1/agents` does not apply the scoped run set and can expose other
   runs’ IDs/model evidence (`web/app.py:1073-1076`, `:1977-2007`).
7. `_set_run_state` catches every exception, including corrupt-stream errors,
   and writes the compatibility view; critical consumers still fail closed.
8. Committed RC1 logs contain local temp/project paths (not credentials); a
   release package must not include them.
9. Round-1 claimed test counts did not match the committed GREEN logs
   (RC01/02 11 vs 8, RC03 12 vs 11, RC04 8 vs 12, RC06 7 vs 8, RC07 9 vs 7,
   RC10 17 vs 16). Tests pass; the citation was inaccurate.
10. Some RED “newtests” logs fail at the old interface/import, not at the
    business defect (RC01/02, RC04, RC06, RC07, RC09). The separate probes do
    show the old business behavior; the newtests logs alone do not.
11. Three score-validation tests were removed from
    `tests/unit/review/test_followup_v4_deep_delivery.py`; `validate_scores`
    remains, but invalid-score coverage was reduced.

## Gate assessment at RC1

| Gate | Assessment |
|---|---|
| G01 | PASS_AUTOMATED — RC01/02 8, S10 5, S11 8; unknown-no-resend and cross-process pass |
| G02 | PASS_AUTOMATED — RC03 11, S12 CAS 3; torn tail/immutability/stale delivery pass |
| G03 | PASS_AUTOMATED — RC04 12 + build apply/winner binding 30; real add/modify/delete and refusals pass |
| G04 | FAIL at RC1 — P1-2 empty-scope oracle-count leak |
| G05 | FAIL / NOT VERIFIED — ingest layer caps not proven |
| G06 | FAIL at RC1 — P1-1 repeated-anchor duplicate claim reaches delivery/Office |
| G07 | PASS_AUTOMATED — RC08 9 |
| G08 | PASS_AUTOMATED (synthetic) — RC09 8; real four-CLI Deep not run |
| G09 | PASS_AUTOMATED — RC10 17; full key, empty/missing oracle, partial precision |
| G10 | PASS_AUTOMATED — RC11 10 + install/rollback 3 |
| G11 | FAIL — 2/4 valid workers, agy blocked, opencode timeout, no judge endpoint, no Build/Skill |
| G12 | FAIL — G11 + P1s + evidence inaccuracies |

After RC2 `99645ac`, P1-1 and P1-2 are CLOSED and independently
re-verified; G04 and G06 pass for those defects. G05 remains PARTIAL
(ingest-layer caps), G08 remains synthetic-only/PARTIAL, G11 remains FAIL,
and G12 remains NOT PASSED because G11 is blocked. The reviewer reported
0 open P0/P1 after re-verification; one narrowed P2 (authorized scoped run
with an incomplete unit still sees the global oracle denominator) remains.

## Commands executed (focused)

The reviewer ran 174 focused tests, all OK (except the two new P1 reproductions),
including RC01/02 (8), RC03 (11), RC04 (12), RC05 (3 at RC1), RC06 (8), RC07
(7 at RC1), RC08 (9), RC09 (8), RC10 (17 at RC1), RC11 (10), install/rollback
(3), S10/S11 (13), build apply/winner binding (30), and Web security batches
(17 + 18). The first four suites’ shell exit status was masked by a `tail`
pipeline, but unittest printed `OK`; the remaining suites recorded exit 0.
The reviewer did not run the aggregate `discover -s tests` suite.

## G11 conclusion

Supported. The real Document Standard race had codex and claude SUCCESS, agy
BLOCKED on authentication, opencode TIMEOUT at 900 seconds, no configured
`judge_http_api`, no four-agent Deep, no real Build and no natural-language
Skill. The partial 2/4 `READY_FOR_JUDGE` run is not a G11 pass.

The `AWAITING_JUDGE` view beside authoritative `INTERRUPTED` is the documented
compatibility-view behavior: `freeze` refuses unless canonical state is
`JUDGING`, so it is a P2 operator-clarity issue, not P0/P1 data corruption.

## Not verified

Real model quality, four-agent Deep, real Build apply, natural-language Skill,
Windows, proprietary Office rendering, full route-by-route authz, OOM behavior
for very large CSV/PDF inputs, and scorecard-tamper delivery behavior. The
reviewer read the code and ran the focused tests above; this is not a claim of
exhaustive runtime coverage.

## Re-verification after RC2 (`99645ac`)

The same reviewer independently re-ran the two reproductions and focused
suites at RC2.

- **P1-1: CLOSED.** Repeated-anchor support now returns
  `contradicted insufficient`; the end-to-end fixture shows the wrong claim
  absent from body and Word/Excel/PDF, while the genuine two-row duplicate
  remains deliverable. RC07: 8 tests OK.
- **P1-2: CLOSED for the reported empty-scope defect.** Empty scoped evaluation
  now returns `oracle_points=0`, `caller_oracle_points=0`,
  `quality.oracle_points=0`, `oracle_state=not_available`. RC05: 4 tests OK;
  RC10: 18 tests OK.
- **New P0/P1: none found. 0 open P0/P1: YES.**
- Diff `30ba5a0..99645ac`: five files, +95/-6, only the two product fixes and
  their tests; no unrelated product change or weakened assertion.
- Residual P2 (recorded, not fixed): a scoped session with an authorized run
  that has a mapping but no explicit completion can still receive the global
  oracle denominator through `_evaluate_unit`’s fallback. It is a narrowed
  count-disclosure issue tied to an incomplete authorized unit; promote it if
  strict per-case oracle scoping is required.
- Test determinism note: the full security suite exposed an unrelated
  `test_exports_without_version_pick_highest_integer` race (the fake runner
  appended events while the test snapshotted `expected_version`). The test now
  waits for a terminal/awaiting-judge state before creating deliveries; the
  product correctly refused the stale version. Security suite: 108 tests OK.

