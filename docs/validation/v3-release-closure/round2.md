# Round 2 — residual-only release closure

Status: **NO_GO** — automated G01–G10 suites pass on RC1 (G08 is PARTIAL because the natural-language Skill trigger was not executed), but G11 is not
passed (real-model Document Standard incomplete; four-agent Deep has no
authorized judge endpoint; real Build/Skill not executed). No merge, tag or
release is allowed. Independent review: PENDING.

RC1 code SHA: `27bf2822e41c878d722a1613532741672eb003b3` (product, tests and
Round-1 evidence). Round-2 evidence was produced against this SHA; no runtime
file changed in Round 2, so this remains the final code SHA for the NO_GO
record. Evidence-freeze commit: `5e5588f0921519cc58aac64f5170004d489fb766`.

## 1. Scope and entry conditions

- Read `GOAL.md`, `02-implementation-contracts.md`, `03-two-round-gates.md`
  and `04-release-runbook.md` before Round 2.
- Round-1 RC01–RC11 targeted suites GREEN; category regression, compile,
  seven-page browser and Mac check-only preflight complete; RC1 frozen.
- Round-2 scope was limited to residual blockers and true verification
  blockers. No new product requirement, redesign or broad refactor was added.
- No global Magpie/CLI configuration was modified; no new subscription, paid
  API, cloud deployment or enterprise data upload was used.
- Round-2 working-tree changes are evidence-only: `git diff --name-only
  5e5588f` lists only `docs/validation/**` (logs, ledger, checklist, review
  record, file-review tool) and the regenerated browser screenshots; no
  `scripts/`, `schemas/` or `tests/` file changed.

## 2. Residual queue at RC1

| ID | Residual | Class | Round-2 action | Status |
|---|---|---|---|---|
| R2-01 | Windows V3 execution unavailable | EXTERNAL_UNVERIFIED | Keep Windows `not certified`; no all-platform claim | OPEN (external) |
| R2-02 | Real human oracle absent | EXTERNAL_BLOCKED | Keep real-model quality unclaimed; synthetic oracle only | OPEN (external) |
| R2-03 | Real-model G11 not yet passed | MUST_VERIFY | Attempted real Document Standard; Deep/Build/Skill blocked as below | **BLOCKED_EXTERNAL / NOT PASSED** |
| R2-04 | Clean install/upgrade/rollback at final SHA | MUST_VERIFY | `test_install_rollback.py` passed in isolated temp HOME | **PASS** |
| R2-05 | Independent final review | MUST_VERIFY | Independent reviewer runs on RC1; actual negative commands required | PENDING |

## 3. Gate results (RC1 = `27bf282`)

All commands below were run from the repository root with
`PYTHONPATH=scripts:.`. Per-gate logs are under
`docs/validation/v3-release-closure/logs/round2-g*.log`; each log starts with
the exact command and ends with its exit code. The runner refuses a gate whose
log contains no executed tests.

| Gate | Result | Executed evidence |
|---|---|---|
| G01 | **PASS** | 22 focused tests: RC01/02, cross-process budget, external tickets, worker budget (`round2-g01.log`) |
| G02 | **PASS** | 26 focused tests: RC03, stream CAS, reader liveness, doctor recovery (`round2-g02.log`) |
| G03 | **PASS** | 47 focused tests: RC04, build apply/run/postrun, winner binding; real add/modify/delete and path-escape refusals (`round2-g03.log`) |
| G04 | **PASS** | 88 focused security tests (RC05 + all `test_web_*`); full security suite 107 tests (`round2-g04.log`, `round2-security-suite.log`) |
| G05 | **PASS** | 41 tests: RC06, formats, DOCX, ingest, anchors, S26 full chain, S27 Office bundle (`round2-g05.log`) |
| G06 | **PASS** | 19 tests: RC07, delivery synthesis, S27 Office/PDF body exclusion (`round2-g06.log`) |
| G07 | **PASS** | 40 tests: RC08, baseline/standard (`round2-g07.log`) |
| G08 | **PARTIAL** | 37 automated tests: RC09, planner, Deep review, six-strategy E2E; natural-language Skill trigger not executed (G11 blocked) (`round2-g08.log`) |
| G09 | **PASS** | 61 tests: RC10, evaluation units/profiles/trends, V7 real three-arm comparison (`round2-g09.log`) |
| G10 | **PASS** | 21 tests: RC11, backup, install/upgrade/rollback (`round2-g10.log`) |
| G11 | **NOT PASSED / BLOCKED** | Real Document Standard partial; four-agent Deep not runnable; real Build/Skill not executed; seven-page browser PASS (`round2-browser-seven-pages.log`); Word/Excel/PDF software chain PASS (S27/browser) |
| G12 | **NOT PASSED** | Automation PASS: 1098 tests (843 unit / 132 integration / 107 security / 16 e2e), compileall 236 files, file-review 572 rows, browser PASS. Independent review and G11 still open, so the release gate cannot pass |

Full category regression on RC1 (each run separately from the repository root):
`PYTHONPATH=scripts:. python3 -m unittest discover -s tests/unit -v`
(`round2-unit-suite.log`, 843, OK, skipped=1),
`... -s tests/integration -v` (`round2-integration-suite.log`, 132, OK),
`... -s tests/security -v` (`round2-security-suite.log`, 107, OK),
`... -s tests/e2e -v` (`round2-e2e-suite.log`, 16, OK). Total **1098**, 1 skip.
Compileall: **236 Python files, exit 0** (`round2-compileall.log`).

## 4. G11 — why it is not passed

The real-model attempt used an external synthetic Document task/config (small
contract, ledger and payments files; no enterprise data). Sanitized evidence:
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
  narrow layout, logout. Run `20261205-141450-03e29910`; Word
  `e3480aab...`, PDF `6db25c83...`; parsed after download.
- S27 Office bundle: DOCX/XLSX/PDF are real files, parsed by
  pandoc/openpyxl/pdftotext, structurally validated, and rendered to pixels
  (Quick Look / pdftoppm). This is software capability, not a real-model
  delivery.

## 5. Independent review

PENDING. An independent reviewer (not the implementer) is reviewing the RC1
diff, key invariants and negative cases, and must actually execute commands.
The final verdict cannot be GO without its raw record of 0 open P0/P1 and
support for the G11 NO_GO conclusion.

## 6. Release decision

- Verdict: **NO_GO** for V3.0.0 stable on this SHA.
- No merge to `main`, no `v3.0.0` tag, no GitHub Release, and no release push
  was performed.
- RC1 remains the candidate. Minimum recovery before a future release review:
  1. provide an authorized `judge_http_api` endpoint/config (without exposing
     credentials) and complete a real four-agent Deep run within 11+1;
  2. restore a working `agy` authentication/non-interactive path, or formally
     change the approved worker set through the user's design authority;
  3. give opencode enough time or a faster route to finish within the worker
     deadline;
  4. execute real Build (independent test + approved apply) and the natural-
     language Skill flow;
  5. rerun G11 and the full gates on the resulting SHA, then obtain an
     independent 0-P0/P1 sign-off.
- Do not start a third round automatically. These items are external/operator
  decisions, not permission to lower the gate.

## 7. Residual P2 / non-blocking observations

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

## 8. Evidence-integrity note

The first execution of the per-gate runner used a wrong relative `cd` and ran
no tests while printing false PASS lines. That run was discarded; the runner
now checks the repository root and refuses a log with no executed tests. All
gate results above come from the corrected rerun with real `Ran N tests`/`OK`
summaries and exit codes.
