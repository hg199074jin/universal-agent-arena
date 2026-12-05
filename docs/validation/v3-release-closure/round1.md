# Round 1 — whole-repository remediation record

Status: implementation complete; full category regression, compile, seven-page
browser acceptance and Mac real-model preflight executed; RC1 freeze recorded
after the final Round-1 commit.
Baseline/handoff: `8513b7844b87739e0df4bb4df9dc0e5293ff5d71`.
Audit baseline: `5708fa4395b9923dda2a41269a2a5ed1f57a3022` (RED probes were run from
the detached worktree `/private/tmp/arena-rc-baseline`; the product worktree is
`feat/arena-v3-program`).
RC1 code SHA: **`27bf2822e41c878d722a1613532741672eb003b3`** (all product, test and
evidence changes). The file-review ledger and this record are frozen in the
immediately following evidence commit on `feat/arena-v3-program`; no product
file changes after the RC1 code SHA.

## 1. Method

- Read `docs/implementation/v3-release-closure/GOAL.md` and all seven closure
  documents before changing code; `02-implementation-contracts.md` is the
  behaviour contract.
- For each RC group: reproduce the defect first (probe and/or new failing
  test), record the RED output under `logs/`, implement the smallest complete
  fix, then run the focused GREEN suite. RED logs are named
  `red-<group>-*`; GREEN logs are `green-<group>.log`.
- Do not weaken an acceptance to make a test green. Where older tests encoded
  the pre-fix semantics (e.g. precision from a partial review, worker-raw
  scoring), the fixture was completed to the real contract instead of deleting
  the assertion.
- Whole-repository file ledger: `file-review.jsonl` (one row per current file;
  see §5). Binary artifacts are content-hashed, not treated as executable.

## 2. RC01–RC11 results

| ID | Contract area | Implementation evidence | RED evidence | GREEN evidence | Status |
|---|---|---|---|---|---|
| RC01/02 | Exactly-once external calls; frozen budget/recovery/deadline | `runtime/tickets.py`, `runtime/budget_plan.py`, `adapters/http_api.py`, `runner.py`, `strategy/budget.py`; reserve-then-send, `EXTERNAL_INTENT`/`EXTERNAL_RESULT`, unknown-never-retry, `BUDGET_PLAN_FROZEN`, projection from events | `red-rc01-02-probe-at-5708fa4.log`, `red-rc01-02-newtests-at-5708fa4.log` | `green-rc01_02.log` (8 tests) | PASS_AUTOMATED |
| RC03 | Event/artifact transactions, immutable claims/baseline/delivery | `runtime/events.py`, `runtime/lifecycle.py`, `review/claims.py`, `review/baseline.py`, `delivery/version.py`, `delivery/synthesis.py`, `delivery/export.py`, `web/app.py`; transactional transitions, CAS, atomic writes, stale-version refusal | `red-rc03-newtests-at-5708fa4.log` | `green-rc03.log` (11 tests) | PASS_AUTOMATED |
| RC04 | Build approval/apply binding, safe paths | `delivery/build_apply.py`, `delivery/winner_binding.py`, `scripts/arena.py`, `web/app.py`; plan-v2 approval, real add/modify/delete, symlink/path/git-HEAD checks, refusal of stale/foreign plans | `red-rc04-newtests-at-5708fa4.log`, `red-rc04-probe-at-5708fa4.log` | `green-rc04.log` (12 tests) | PASS_AUTOMATED |
| RC05 | Web capability scoping, deny-by-default | `web/app.py`, `web/auth.py`, `web/handles.py`; `FULL_OPERATOR` vs `SCOPED_READ_ONLY`, route-level capability checks, CSRF/origin/session gates | `red-rc05-newtests-at-5708fa4.log` | `green-rc05.log` (3 tests) | PASS_AUTOMATED |
| RC06 | XLSX/PDF/Word ingest, bounded parsing | `evidence/formats.py`, `evidence/docx.py`, `evidence/ingest.py`, `evidence/anchors.py`; real XLSX/PDF/DOCX parsing, size/row/page/zip bounds, encrypted/corrupt refusal, no silent text loss | `red-rc06-newtests-at-5708fa4.log`, `red-rc06-probe-at-5708fa4.log` | `green-rc06.log` (8 tests) | PASS_AUTOMATED |
| RC07 | Real L3/L4 support and delivery gates | `review/support.py`, `review/evidence.py`, `review/deep.py`, `delivery/synthesis.py`; deterministic arithmetic/duplicate/approval rules, immutable support records + `CLAIM_SUPPORT_RECORDED`, delivery refuses unsupported/contradicted claims | `red-rc07-newtests-at-5708fa4.log`, `red-rc07-probe-at-5708fa4.log` | `green-rc07.log` (7 tests, RC1; 8 after the RC2 P1 regression) | PASS_AUTOMATED |
| RC08 | Generic/Build baseline and no-findings completeness | `review/baseline.py`, `schemas/baseline.schema.json`; task/input/format-coverage/build spec/HEAD/acceptance checks, generic layer for non-financial tasks, explicit incomplete reasons | `red-rc08-newtests-at-5708fa4.log` | `green-rc08.log` (9 tests) | PASS_AUTOMATED |
| RC09 | One frozen role plan, Deep ≤11+1, six strategies | `review/panel.py`, `strategy/planner.py`, `runner.py`, `review/evidence.py`, `review/deep.py`, `config.py`, `strategy/gate.py`, `skills/universal-agent-arena/SKILL.md`; canonical worker/baseline/challenger/evidence-domain/chief plan, deferred Standard evaluation, team/hybrid Deep refused, Skill uses `--strategy` | `red-rc09-newtests-at-5708fa4.log`, `red-rc09-probe-at-5708fa4.log` | `green-rc09.log` (8 tests) | PASS_AUTOMATED |
| RC10 | Full evaluation key; worker/discovery/final layers; empty oracle | `benchmark/mappings.py`, `benchmark/aggregation.py`, `benchmark/comparison.py`, `scripts/arena.py`; full 12-field identity in mapping/completion/units/profiles/export/Web, sorted claim groups, confirmed-empty vs unavailable oracle, formal metrics only on complete coverage, separate `worker_raw`/`arena_discovery`/`final_delivery` layers, pending claims, synthetic-only automatic runner + human `compare import` for frozen real arms | `red-rc10-probe-at-5708fa4.log` | `green-rc10.log` (17 tests at RC1; 18 after the RC2 P1 regression), `green-rc10-probe.log` | PASS_AUTOMATED |
| RC11 | Whole-authority backup/restore | `benchmark/backup.py`; root-relative authority whitelist (golden/tracks/oracle-viewed/mappings/evaluations/comparisons), stable snapshot under stream locks, target-byte manifest with SHA/size/type/stream seq/hash, staging+fsync+atomic publish, restore verifies complete file set/symlinks/hash/size/replay, refuses missing streams/unlisted files/post-backup divergence/tombstones/new artifacts, staged atomic switch with rollback, legacy schema read-only | `red-rc11-probe-at-5708fa4.log` | `green-rc11.log` (10 tests), `green-rc11-probe.log` | PASS_AUTOMATED |

> **Round-2 correction.** The test counts in the table were corrected against
> the committed `green-rc*.log` files after the independent reviewer found the
> original table overstated/understated several counts. The tests themselves
> passed. For RC01/02, RC04, RC06, RC07 and RC09, the `*-newtests` RED logs fail
> at the old pre-fix interface/import; the separate `*-probe` logs are the
> business-level RED evidence. The RC2 P1 regressions are recorded separately in
> `round2.md` and `round2-independent-review.md`.

The RED probes demonstrate the original business defects, not merely missing
functions. RC10 RED: the same mapping id collided across oracle versions; a
partially reviewed evaluation emitted precision 1.0; a human-confirmed empty
oracle was scored as FN=1; the normalizer had no separate layers. RC11 RED:
mappings/evaluations were absent from the backup and a fresh restore lost them;
unlisted backup files were accepted.

## 3. Verification executed in Round 1

- Category regression was run in full, one category per process (the combined
  `unittest discover -s tests` aggregate includes deliberate 30-second
  cancellation/sleep paths and exceeded the harness window; running each
  category in full is the same test set without lowering any assertion):
  - unit: **843 tests, OK (skipped=1)** — `logs/round1-unit-suite.log`;
  - integration: **132 tests, OK** — `logs/round1-integration-suite.log`;
  - security: **107 tests, OK** — `logs/round1-security-suite.log`;
  - end-to-end: **16 tests, OK** — `logs/round1-e2e-suite.log`.
  Total **1098 tests**, 1 skip; no test was deleted, quarantined or made
  unconditional-skip during the closure.
- Focused RC suites: see the table and `logs/green-rc*.log`.
- Seven-page browser acceptance: **PASS** (`logs/round1-browser-seven-pages.log`),
  real HTTP server and Playwright, isolated synthetic root; flow covered task,
  pack import, worker run, freeze/review, evidence decision, delivery v1/v2,
  Word/PDF download+parse (`wordSha 57656442…`, `pdfSha 5fb0f6ad…`), agents,
  history, narrow layout and logout. Screenshots:
  `docs/validation/phase-r-followup/browser-v10/`.
  The first attempt failed at delivery preview because the browser fixture had
  no L3/L4 support record; RC07 correctly refused to put that claim in the body.
  The fixture now seeds an explicitly labelled synthetic support record
  (`evaluator_source="browser-fixture"`), and the rerun passed. The product gate
  was not weakened.
- Compileall: 236 Python files, exit 0 (`logs/compileall.log`).
- Mac CLI preflight (check-only): against the recorded prior model expectations
  it correctly reported mismatches without repairing (exit 2,
  `logs/round1-mac-preflight.log`); against the currently configured defaults
  all four enabled CLIs report `ok` (`logs/round1-mac-preflight-current.log`).
  No global CLI/Magpie configuration was modified.
- Real-model preflight attempt (Round-2 G11 evidence, not a Round-1 acceptance):
  a four-CLI Document race was started from the external synthetic config; codex
  and claude completed, agy was blocked by authentication, opencode was
  interrupted at the 900-second worker deadline, and the run ended
  `INTERRUPTED` with no judge packet. Details are retained in
  `logs/round2-g11-document-race.log` and the run root outside the repository.
  Round 1 does not claim a real-model or four-agent acceptance from this run.

## 4. Deliberate non-claims / external blocks

- **Windows V3 is NOT certified.** No Windows execution was possible in this
  environment. The platform remains `UNVERIFIED`; no all-platform claim is made.
- **Real human oracle is NOT provided.** A human-confirmed golden/oracle set is
  still required before any claim about real model quality. Synthetic exact
  matching is labelled `synthetic: true` and unknown claims stay pending.
- **Real four-CLI model acceptance is a Round-2 gate (G11).** Round 1 verified
  the software path, preflight and synthetic/real-V1 arms; it does not claim a
  real-model business-quality result.
- **Proprietary MS Office rendering is UNVERIFIED.** DOCX/XLSX/PDF are parsed and
  exported with real libraries and rendered/verified headlessly; proprietary
  application rendering is not claimed.
- A benchmark backup covers the benchmark authority only. It does not copy run
  roots or claim full-workspace preservation (`scope.run_data_copied=false`);
  full run-root backup is a separate operator concern.

## 5. File-level audit

`file-review.jsonl` contains one row per current repository file with:

- `path`, `blob_sha1`, `size`, `category`, `entrypoints`;
- `review_method` (`full-read+automated-static+test-evidence` for RC-changed
  files; automated static/hash review otherwise);
- `risks` (shell/eval/secret/TODO/broad-exception/skip flags; every production
  flag was inspected in context and classified as cleanup/best-effort or a
  documented fallback);
- `tests` (direct test references by import/invocation);
- `decision` (`PASS_VERIFIED`, `PASS_WITH_NOTES`, `PASS_BY_CONTENT_SCAN`,
  `PASS_EVIDENCE`, `PASS_BY_HASH`) and `evidence_ref`.

Summary at generation time: **553 rows**, 0 parse failures, 0 unreviewed
`REVIEW_REQUIRED` rows; decisions: 183 `PASS_VERIFIED`, 52
`PASS_WITH_NOTES`, 137 `PASS_EVIDENCE`, 181 `PASS_BY_CONTENT_SCAN`. Every row
names the implementing reviewer (`zcode-round1-implementer`) and its evidence
class. The ledger is reproducible with
`docs/validation/v3-release-closure/tools/gen_file_review.py`. It is a
Round-1 implementer ledger; the independent Round-2 reviewer records its own
verdict in `round2.md`/`ledger.json`.

## 6. Final Round-1 counts and RC1

- Category regression: **1098 tests** (843 unit / 132 integration / 107
  security / 16 e2e), all OK, 1 skip.
- Compileall: **236 Python files**, exit 0.
- Seven-page browser: **PASS**; Word/PDF downloads parsed with real tools.
- File review: **553 rows**, 0 `REVIEW_REQUIRED`, every row evidence-classified.
- RC1 code SHA: **`27bf2822e41c878d722a1613532741672eb003b3`**.
- Residuals after Round 1 are tracked in `ledger.json`; only Round-2 blocker
  residuals may be changed in Round 2. No new product scope is introduced there.
