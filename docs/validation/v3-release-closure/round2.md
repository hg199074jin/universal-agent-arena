# Round 2 — residual-only release closure

> **Historical record — superseded for final release status.** This report
> records the Round-2 state at RC2 product `99645ac1`. The authorized
> Round-2 continuation fixed real-path blockers RC13/RC14/RC15 and re-ran the
> real acceptance; its final status, gates and residuals are in
> [`round2-rc13.md`](round2-rc13.md) and
> [`release-checklist.md`](release-checklist.md). In particular, the
> statements below that the version remains `1.5.0`, that G11 is not passed,
> and that no real Deep/Skill/Build ran are **no longer current**: the final
> tree is version `3.0.0`, and Standard/Build/Deep/Skill/browser have real
> acceptance evidence at `2ebfdd7e`/`1f77ea4`. Windows, human oracle and
> proprietary Office rendering remain uncertified.

Status: **NO_GO** — the independent reviewer found 2 P1 defects at RC1; both are
fixed in RC2 and independently re-verified closed (0 open P0/P1, no new
P0/P1). G11 remains not passed (real-model Document Standard incomplete;
four-agent Deep has no authorized judge endpoint; real Build/Skill not
executed). G05 and G08 are PARTIAL because the ingest-layer resource bound and
natural-language Skill trigger are not proven. No merge, tag or release is
allowed.

RC1 code SHA: `27bf2822e41c878d722a1613532741672eb003b3` (Round-1 baseline for
this review). **RC2 product SHA: `99645ac1990a10a42b1c4e1686dc39b0be9360e2`**
(P1-1 duplicate-anchor and P1-2 scoped-oracle fixes). Test-determinism commit:
`33fc6358ed714c06aaae82ca46ef3b9cf0c14609` (no runtime change; export test now
waits for a terminal run). Evidence-freeze commits:
`5e5588f0921519cc58aac64f5170004d489fb766` (RC1),
`30ba5a037b4d246f31dfa20d20dcfb93dc86eb98` (Round-2 gates before P1 fixes).

## 1. Scope and entry conditions

- Read `GOAL.md`, `02-implementation-contracts.md`, `03-two-round-gates.md`
  and `04-release-runbook.md` before Round 2.
- Round-1 RC01–RC11 targeted suites GREEN; category regression, compile,
  seven-page browser and Mac check-only preflight complete; RC1 frozen.
- Round-2 scope was limited to residual blockers and true verification
  blockers. No new product requirement, redesign or broad refactor was added.
- No global Magpie/CLI configuration was modified; no new subscription, paid
  API, cloud deployment or enterprise data upload was used.
- Round-2 code changes are limited to the two independently-found P1 defects:
  `scripts/arena/review/support.py` (distinct-row deduplication) and
  `scripts/arena/benchmark/aggregation.py` (scoped oracle counts), plus their
  regression tests. The rest of the Round-2 tree is evidence/docs; no other
  runtime, schema or test file changed.

## 2. Residual queue at RC1

| ID | Residual | Class | Round-2 action | Status |
|---|---|---|---|---|
| R2-01 | Windows V3 execution unavailable | EXTERNAL_UNVERIFIED | Keep Windows `not certified`; no all-platform claim | OPEN (external) |
| R2-02 | Real human oracle absent | EXTERNAL_BLOCKED | Keep real-model quality unclaimed; synthetic oracle only | OPEN (external) |
| R2-03 | Real-model G11 not yet passed | MUST_VERIFY | Attempted real Document Standard; Deep/Build/Skill blocked as below | **BLOCKED_EXTERNAL / NOT PASSED** |
| R2-04 | Clean install/upgrade/rollback at final SHA | MUST_VERIFY | `test_install_rollback.py` passed in isolated temp HOME | **PASS** |
| R2-05 | Independent final review | MUST_VERIFY | Independent reviewer ran 174 focused tests, found 2 P1 + 11 P2; P1s re-verified closed | **PASS (0 open P0/P1)** |
| R2-06 | Reviewer P1-1: repeated payment row counted as duplicate | MUST_FIX | `_rows` deduplicates by `(path,row_id)`; RED/GREEN + Office exclusion test | **CLOSED** |
| R2-07 | Reviewer P1-2: empty-scoped oracle-count leak | MUST_FIX | scoped aggregation reports own units only; empty scope = 0/not_available; RED/GREEN + Web test | **CLOSED** |

## 3. Gate results (RC1 = `27bf282`)

All commands below were run from the repository root with
`PYTHONPATH=scripts:.`. Per-gate logs are under
`docs/validation/v3-release-closure/logs/round2-g*.log`; each log starts with
the exact command and ends with its exit code. The runner refuses a gate whose
log contains no executed tests.

| Gate | Result | Executed evidence |
|---|---|---|
| G01 | **PASS** | 22 focused tests: RC01/02, cross-process budget, external tickets, worker budget (`round2-rc2-g01.log`) |
| G02 | **PASS** | 26 focused tests: RC03, stream CAS, reader liveness, doctor recovery (`round2-rc2-g02.log`) |
| G03 | **PASS** | 47 focused tests: RC04, build apply/run/postrun, winner binding; real add/modify/delete and path-escape refusals (`round2-rc2-g03.log`) |
| G04 | **PASS** | 89 focused security tests (RC05 + all `test_web_*`); full security suite 108 tests (`round2-rc2-g04.log`, `round2-rc2-security-suite.log`) |
| G05 | **PARTIAL** | 41 tests pass (RC06, formats, DOCX, ingest, anchors, S26/S27), but the independent reviewer found the ingest layer reads CSV/text before its caps and re-parses the whole PDF per page; the pre-parse bound is not proven (`round2-rc2-g05.log`) |
| G06 | **PASS** | 20 tests: RC07 (including the P1 repeated-row regression), delivery synthesis, S27 Office/PDF body exclusion (`round2-rc2-g06.log`) |
| G07 | **PASS** | 40 tests: RC08, baseline/standard (`round2-rc2-g07.log`) |
| G08 | **PARTIAL** | 37 automated tests: RC09, planner, Deep review, six-strategy E2E; natural-language Skill trigger not executed (G11 blocked) (`round2-rc2-g08.log`) |
| G09 | **PASS** | 62 tests: RC10 (including the P1 scoped-oracle regression), evaluation units/profiles/trends, V7 real three-arm comparison (`round2-rc2-g09.log`) |
| G10 | **PASS** | 21 tests: RC11, backup, install/upgrade/rollback (`round2-rc2-g10.log`) |
| G11 | **NOT PASSED / BLOCKED** | Real Document Standard partial at RC1 `27bf282`; four-agent Deep not runnable; real Build/Skill not executed; seven-page browser PASS (`round2-rc2-browser-seven-pages.log`); Word/Excel/PDF software chain PASS (S27/browser) |
| G12 | **NOT PASSED** | Automation PASS: 1101 tests (845 unit / 132 integration / 108 security / 16 e2e), compileall 236 files, 593-row file ledger, browser PASS. G05/G08 PARTIAL and G11 blocked, so the release gate cannot pass |

Full category regression was rerun on RC2 after the P1 fixes (each category
separately from the repository root):
`PYTHONPATH=scripts:. python3 -m unittest discover -s tests/unit -v`
(`round2-rc2-unit-suite.log`, 845, OK, skipped=1),
`... -s tests/integration -v` (`round2-rc2-integration-suite.log`, 132, OK),
`... -s tests/security -v` (`round2-rc2-security-suite.log`, 108, OK),
`... -s tests/e2e -v` (`round2-rc2-e2e-suite.log`, 16, OK). Total **1101**,
1 skip. Compileall: **236 Python files, exit 0**
(`round2-rc2-compileall.log`). The earlier RC1 run (843/132/107/16 = 1098) is
preserved in the `round2-*-suite.log` files.

### 3.1 Independent-review P1 fixes (RC2 `99645ac`)

The independent reviewer found two P1 defects at RC1. Both were reproduced
before the fix, fixed with RED→GREEN tests, and are listed in
`round2-independent-review.md`.

- **P1-1, repeated payment row counted as a duplicate.** A worker could cite
  the same ledger row twice; the duplicate-payment rule counted two refs as
  two payments and certified “重复支付”, which then reached the delivery body
  and Word/Excel/PDF. Fixed in `review/support.py`: `_rows` deduplicates by
  `(path, row_id)` before any rule counts source rows. New regression covers
  support status, delivery body and Word/Excel/PDF exclusion.
  RED `logs/red-rc12-duplicate-anchor.log` (`supported != contradicted`);
  GREEN `logs/green-rc12-duplicate-anchor.log` (8 tests OK).
- **P1-2, empty-scoped metrics leaked the global oracle count.** A scoped
  session with zero authorized runs received `oracle_points=3` and
  `caller_oracle_points=3` from `/api/v1/history/metrics`. Fixed in
  `benchmark/aggregation.py`: scoped evaluation reports only its own unit
  oracle total; an empty scope reports 0 and hides whether a global oracle
  exists. New aggregation and Web tests cover the endpoint. RED
  `logs/red-rc12-scoped-oracle-leak.log` (`3 != 0`); GREEN
  `logs/green-rc12-scoped-oracle-leak.log` (4 tests OK).

## 4. G11 — why it is not passed

The real-model attempt was run on RC1 `27bf282` and was not repeated after the
RC2 P1 fixes because G11 remains blocked by the missing judge/auth/Deep path;
the RC2 changes do not alter that conclusion. It used an external synthetic
Document task/config (small contract, ledger and payments files; no enterprise
data). Sanitized evidence:
`logs/round2-g11-document-race.log`,
`logs/round2-g11-document-race-summary.json`.

- Run: `20261205-134726-0980d6f9`, `Document` / `Mission` / `Standard` / `race`,
  4 requested workers.
- codex (public slot A): **SUCCESS**, 6 findings, result sha256
  `e28e398ad271cb3f1efdee8820a93936854627b110ce718c8ee2002be21902d6`.
- claude (public slot B): **SUCCESS**, 5 findings, result sha256
  `239e3eb90dbb1e8544592f7bae2ea8fb8d3f4a5233a32956189a83354d53383a`.
- agy (public slot C): **BLOCKED** — `authentication failed or timed out`
  (interactive Google OAuth prompt was not completed; this is an external
  credential/auth condition, not a product fix).
- opencode (public slot D): **TIMEOUT / INTERRUPTED** at the 900-second worker
  deadline; it had written a 10-finding result
  (`5f5de154a30d413e495cd00684257f46d5f198d88230a44c0374aa6f685e6f36`) but
  did not exit in time.
- The run reached `READY_FOR_JUDGE` with `valid_count=2`,
  `requested_count=4`, `partial_quorum=true`, and a judge packet. The
  authoritative event state is `INTERRUPTED` (lease-stale transition); the
  compatibility view is `AWAITING_JUDGE` and records
  `STATE_WRITE_UNVALIDATED: illegal run transition: INTERRUPTED -> AWAITING_JUDGE`.
  `arena status` exposes both `state` and `authoritative_state`; `freeze`
  refuses because canonical state is not `JUDGING`. This view/authority split
  is recorded as a P2 usability issue, not a silent data corruption.
- No judge/reveal/delivery was performed. The config has `http_api: null` and
  `judge: null`; the canonical four-worker Deep plan assigns
  `baseline`, both `challenger`s, `correction`, `evidence-domain` and `chief`
  to the `judge_http_api` adapter (`review/panel.py:75-155`). Without an
  authorized judge endpoint/credential, a real four-agent Deep run cannot
  truthfully execute. Global secrets must not be searched or repurposed.
- Real Build (independent tests + approved safe apply) and the natural-language
  Skill flow were not executed because the same independent-judge/real-worker
  precondition is absent; a synthetic Build chain is covered by G03, but it is
  not a real-model G11 pass.

What did pass in the product-software chain:
- Seven-page Playwright acceptance on RC1: task, packs, worker run, review,
  evidence decision, delivery v1→v2, Word/PDF download, agents, history,
  narrow layout, logout. Run `20261205-144026-8f057d57`; Word
  `c8887133...`, PDF `cce9751b...`; parsed after download.
- S27 Office bundle: DOCX/XLSX/PDF are real files, parsed by
  pandoc/openpyxl/pdftotext, structurally validated, and rendered to pixels
  (Quick Look / pdftoppm). This is software capability, not a real-model
  delivery.

## 5. Independent review

The independent reviewer (separate agent context; model-family independence not
provable) executed 174 focused tests and two independent reproductions. At RC1
it reported **2 open P1 and 0 P0**, plus 11 P2 observations. Full record:
`round2-independent-review.md`.

- P1-1 (repeated payment row = “duplicate”) and P1-2 (empty-scoped oracle-count
  leak) are fixed in RC2 `99645ac`; their regression tests pass.
- P2 backlog includes ingest-layer caps, state-transition retry idempotency,
  the support-record crash window, post-freeze scorecard binding, Build
  operation-set hash recomputation, scoped `/agents` metadata, and evidence-log
  path/count accuracy. `round2.md` §7 records them; they are not silently
  claimed closed.
- The reviewer independently confirmed that the G11 NO_GO conclusion is
  supported: 2/4 valid workers, agy authentication blocked, opencode timeout,
  no judge endpoint, no four-agent Deep/Build/Skill.
- Re-verification of the two P1 fixes by the same reviewer: **P1-1 CLOSED,
  P1-2 CLOSED, no new P0/P1, 0 open P0/P1 YES.** A narrowed P2 remains: an
  authorized scoped run with an incomplete unit can still see the global oracle
  denominator; it is recorded, not fixed. GO remains impossible without G11.

The `AWAITING_JUDGE` compatibility view next to authoritative `INTERRUPTED` was
assessed as documented view behavior, not P0/P1: `freeze` refuses unless the
canonical state is `JUDGING`. It remains a P2 operator-clarity issue.

## 6. Release decision

- Verdict: **NO_GO** for V3.0.0 stable on this SHA.
- No merge to `main`, no `v3.0.0` tag, no GitHub Release, and no release push
  was performed.
- RC2 `99645ac1990a10a42b1c4e1686dc39b0be9360e2` remains the candidate.
  Minimum recovery before a future release review:
  1. provide an authorized `judge_http_api` endpoint/config (without exposing
     credentials) and complete a real four-agent Deep run within 11+1;
  2. restore a working `agy` authentication/non-interactive path, or formally
     change the approved worker set through the user's design authority;
  3. give opencode enough time or a faster route to finish within the worker
     deadline;
  4. execute real Build (independent test + approved apply) and the natural-
     language Skill flow;
  5. rerun G11 and the full gates on the resulting SHA, then obtain an
     independent 0-P0/P1 sign-off (including re-verification of the RC2 P1
     fixes).
- Do not start a third round automatically. These items are external/operator
  decisions, not permission to lower the gate.

## 7. Residual P2 / non-blocking observations

- Ingest still reads CSV/text before applying caps and re-parses the whole PDF
  per page; the ingest-layer resource bound is not proven (G05 is PARTIAL).
- A narrowed scoped-oracle P2 remains: a scoped session with an authorized run
  that has a mapping but no explicit completion can still receive the global
  oracle denominator via the unit fallback. It is not the empty-scope P1; it is
  recorded in `round2-independent-review.md` and should be promoted if strict
  per-case oracle scoping is required.
- Identical state-transition retry raises instead of returning the original
  event; the support-record crash window can leave an artifact without its
  completion event; delivery winner selection does not re-check
  `judge/scorecard.json` against `freeze.json`; Build approval does not
  recompute `operation_set_sha256`; scoped `/api/v1/agents` can expose other
  runs’ IDs/model evidence. These are the reviewer’s P2s, recorded in
  `round2-independent-review.md`, not claimed closed.
- The compatibility view can show `AWAITING_JUDGE` while the authoritative
  event state is `INTERRUPTED`; `freeze` correctly refuses, but the two views
  should be made unmistakable in the UI/CLI before stable release.
- `scripts/arena/version.py` remains `1.5.0`; the V3.0.0 version bump,
  release notes and tag were intentionally not created because the release
  gate did not pass.
- README/install instructions for a clean machine still need the release-time
  pass described in `04-release-runbook.md`; no release packaging was made.
- Windows, human oracle/real quality, and proprietary MS Office application
  rendering remain **unverified/not certified**, not PASS.
- Raw evidence logs contain local test-harness paths (not credentials); a
  release package must omit them. The Round-1 test-count table was corrected
  against the committed GREEN logs, and the RED `newtests` limitation is
  recorded there.

## 8. Evidence-integrity note

The first execution of the per-gate runner used a wrong relative `cd` and ran
no tests while printing false PASS lines. That run was discarded; the runner
now checks the repository root and refuses a log with no executed tests. All
gate results above come from the corrected rerun with real `Ran N tests`/`OK`
summaries and exit codes.

The independent reviewer then found two P1s that the implementer’s tests had
missed; both were reproduced on RC1, fixed in RC2, and independently
re-verified closed. The reviewer also found that the Round-1 count table and
the RED `newtests` claim were overstated; both are corrected in `round1.md`.
Finally, the RC2 full security run exposed an unrelated export-test race (the
fake runner appended events while the test snapshotted `expected_version`);
the test now waits for a terminal state. This is a test-only change after the
RC2 product SHA; no product behavior changed. The stale version was correctly
refused by the product.
