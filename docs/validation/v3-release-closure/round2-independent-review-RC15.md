# Independent final review — V3.0.0 RC15

Reviewer: independent final-review agent (separate context; no implementation
role in this worktree; no source, test or config edited during the review).
Date: 2026-12-06.
Repository: `<REPO>` (branch `feat/arena-v3-program`).
Review snapshot HEAD: `36c32704e8d3a57895f50567bb6d2ee18745c311`
(final evidence tree; all commits after the product SHA are documentation/
evidence only). Final runtime code SHA under review:
`1f77ea4f57bbabe2bcd5c6df5df6bb30dee706d2`. Round-2 baseline product SHA:
`99645ac1990a10a42b1c4e1686dc39b0be9360e2`. Round-1 handoff:
`8513b7844b87739e0df4bb4df9dc0e5293ff5d71`.

## Verdict

**GO.** No P0 and no P1 findings. All twelve release gates are satisfied by
independently executed automation plus verified real-acceptance artifacts. The
recorded limitations in §7 are P2 release-evidence/observability items and
known environment limits; none changes a delivered fact or permits an unsafe
action.

## 1. Rules read before inspecting code

Read in full:

- `docs/implementation/v3-release-closure/GOAL.md`
- `docs/implementation/v3-release-closure/01-full-audit.md`
- `docs/implementation/v3-release-closure/02-implementation-contracts.md`
- `docs/implementation/v3-release-closure/03-two-round-gates.md`
- `docs/implementation/v3-release-closure/04-release-runbook.md`
- `docs/implementation/v3-release-closure/audit-inventory.json` (485-file
  fixed-baseline inventory; every entry carries `round1_review: TODO`, i.e. it
  is the audit input, not a release approval)
- `docs/implementation/v3-release-closure/closure-ledger.json` (initial
  TODO ledger, not the current status)
- `docs/validation/v3-release-closure/round2-rc13.md`,
  `release-checklist.md`, `ledger.json`, the Round-2 gate logs and the real
  acceptance summaries/artifacts.

The review is held to the written gates, not to the implementer narrative. The
release tree changed several times during the review (all documentation/evidence
commits). The final HEAD is `36c3270`; the runtime/tests/config content is
byte-identical to `1f77ea4` (verified: zero non-`docs/` paths changed from
`4522560` to HEAD, and the only post-`1f77ea4` diffs are under `docs/`, including
the gate runner itself).

## 2. Independent automated verification

All commands were run from the repository root on the final tree.

### 2.1 Full suite

```text
PYTHONPATH=scripts:. python3 -m unittest discover -s tests -t . -p 'test_*.py'
```

Observed: `Ran 1133 tests in 302.931s`, `OK (skipped=1)`, exit code **0**.
The only skip is `WorkspaceAclTests.test_workspace_dirs_keep_acl_inheritance`
(`os.name == "nt"`), confirmed by enumerating every `skipUnless`/`skipIf` in
`tests/`; no production path was skipped. The committed
`logs/round2-rc15d-full-suite.log` independently records the same
`Ran 1133 tests ... OK (skipped=1)` with a 299.497 s runtime.

### 2.2 Compile

```text
PYTHONPATH=scripts:. python3 -m compileall -q scripts tests
```

Exit code **0**.

### 2.3 Focused gates G01–G10

Executed with the repository script and the independent log prefix:

```text
GATE_LOG_PREFIX=independent-review \
  bash docs/validation/v3-release-closure/tools/run_round2_gates.sh
```

All ten gates printed PASS, script exit code **0**:

| Gate | Focused tests run | Independent result |
|---|---|---|
| G01 | 8 + 5 + 8 + 1 = 22 | PASS, all exits 0 |
| G02 | 11 + 4 + 7 + 4 = 26 | PASS, all exits 0 |
| G03 | 12 + 15 + 1 + 4 + 15 = 47 | PASS, all exits 0 |
| G04 | 4 + 85 = 89 | PASS, all exits 0 |
| G05 | 8 + 15 + 6 + 7 + 4 + 1 + 3 = 44 | PASS, all exits 0 |
| G06 | 8 + 7 + 3 + 9 + 3 = 30 | PASS, all exits 0 |
| G07 | 9 + 31 = 40 | PASS, all exits 0 |
| G08 | 8 + 12 + 6 + 11 = 37 | PASS, all exits 0 |
| G09 | 18 + 13 + 20 + 11 = 62 | PASS, all exits 0 |
| G10 | 10 + 8 + 3 = 21 | PASS, all exits 0 |

Total focused gate tests: **418**. The temporary independent gate logs were
removed after capturing the results so the worktree stayed clean.

The gate-test selections do exercise the statements the gates claim (G01
intent/budget/deadline/settlement, G02 CAS/torn-tail/immutability, G03
tampered-plan/path/add-modify-delete, G04 full web-security matrix, G05
formats/ingest/S26/S27, G06 RC07/RC14/RC15/synthesis, G07 generic and
Build baselines, G08 six strategies/planner/Deep, G09 evaluation keys/V7
comparison, G10 backup/install/rollback). One selection gap is recorded as
P2-2: the dedicated `test_release_closure_rc13.py` (19 tests) is run only by the
full suite, not by a focused gate log.

### 2.4 Seven-page browser (independent rerun)

```text
node tests/browser/run_workbench.mjs
```

Exit code **0**, final JSON `{"step":"PASS"}`. The run created a fresh
temporary root/run and performed task, pack import, four-worker run, frozen
snapshot, evidence decision, READY delivery, Word/PDF download and parse,
history, 375 px narrow check (`overflow:false`) and logout (`204`). Independent
downloads parsed to Word `3c0a49c2…` and PDF `09b6706d…`; the committed
`logs/round2-rc14b-browser.log` records the same PASS flow with
`wordSha cc29c977…` / `pdfSha 116db61a…`. The browser test rewrote four tracked
screenshots in `phase-r-followup/browser-v10`; they were restored to HEAD
immediately and `git status` returned clean.

### 2.5 Targeted regressions (independent commands)

- RC2 P1 duplicate-anchor: `test_repeating_the_same_payment_row_is_not_a_duplicate` — OK.
- RC2 P1 empty-scoped oracle: `test_empty_scoped_metrics_does_not_leak_global_oracle_count` — OK;
  `test_scoped_empty_evaluation_does_not_leak_global_oracle_count` — OK.
- RC13 family: `tests.unit.review.test_release_closure_rc13` — **19 tests OK**
  (including 26-ref default budget, tool batches, workspace-root hash reads,
  DOCX `read_range`, prepared-input scratch rule, Standard/Deep plan caps).
- RC15 family: `tests.unit.review.test_release_closure_rc15` — **3 tests OK**
  (withdrawn claim excluded; extra raw ref passes; snapshot ghost ref blocks).
- Non-snapshot protection:
  `ReviewFindingRegressionTests.test_supported_on_unverifiable_evidence_never_completes`
  — OK.

## 3. RC15b adversarial code audit

Files: `scripts/arena/review/evidence.py`,
`tests/unit/review/test_release_closure_rc15.py`, `scripts/arena/review/deep.py`.

- **(a) `_resolve_claim` is still strict.** Any unresolved ref makes the
  deterministic claim `unresolved`; a rejected ref makes it `rejected`
  (`evidence.py:290-352`). The proposed/reverted “any one verified check means
  verified” fix is **not** in the tree. The check itself now records
  `check["anchor_id"]` so finalize can reason about which refs actually
  verified.
- **(b) Finalize uses the reviewed snapshot refs as authority.**
  `finalize_deep_review` builds `snapshot_refs` from `snapshot_v2` (falling back
  to `snapshot_v1`) and requires every snapshot ref to be in the verified check
  set and absent from the unresolved set (`evidence.py:788-847`).
- **(c) Extra raw ref does not block a snapshot-backed claim.** The
  `MixedReferenceTests.test_extra_raw_ref_does_not_block_a_snapshot_backed_claim`
  case has a verified `A1` snapshot ref plus a non-snapshot unresolved raw ref;
  it completes with no unsupported citation. This is the real
  `20261206-042522-6c83a509` defect and is reproduced GREEN.
- **(d) A ghost ref that survives into the snapshot still blocks.**
  `test_ghost_ref_that_survives_into_the_snapshot_still_blocks` puts `GHOST`
  in both the snapshot and the deterministic unresolved set; finalize rejects
  the claim and leaves `completed=false`. Verified by running the test.
- **Non-snapshot path remains protected.** Standard review (`run_review`) still
  requires `status == "verified"` and non-empty `supporting_refs`
  (`evidence.py:693-706`); a claim citing one valid and one ghost anchor cannot
  complete. The named regression test still passes.

### RC15 withdrawn-claim filter

`_evidence_domain_stage` excludes `status == "withdrawn"` from both the batch
payload and the required set (`deep.py:254-264`). In the real Skill run the
snapshot has 28 claims: 22 surviving (all required/answered) and 6 withdrawn
C:F1–C:F6. The six were retracted by the correction because all carried no
resolvable anchor binding and duplicated anchor-verified A/B/D statements; the
correction rationale and unmatched-withdrawal records are persisted. The filter
therefore did not let a real live claim evade review in the observed path. The
withdrawal authority itself is the correction role (P2-8): a future correction
could name a live claim by position, so withdrawal rationale must remain
auditable. It is visible in `review/correction/correction.json` and the review
log.

## 4. Real acceptance evidence

All runs below used synthetic inputs and the existing authorized local CLI /
`tad-main` judge route. No enterprise data or credential was used or printed.
Run directories were verified from the local acceptance roots (referred to here
as `<ARENA_DATA>`), not from the committed copies alone.

### 4.1 Build (run `20261206-031822-0d60086b`, parent `2ebfdd7e`)

- Strategy `direct`, Standard, one Claude worker; worker `SUCCESS`, eligible.
- Frozen acceptance `python3 acceptance/check.py` in the applied clone:
  `acceptance-ok`, exit **0**.
- Independent recomputation of the committed plan:
  `compute_plan_hash(plan)` = `0f1628ac8c3f8cab8e4be297875c8cdec049e9e4931ee19507213581f469e772`,
  identical to `plan_hash`; `result_hash` = `eb1002283d42acd74d8611c90ac02f251b9e9489b52ed2a9c32ed0c2045df84e`.
- Clone `<BUILD_CLONE>`:
  `invoice.py` modify hash matches `21945ce9…`, `tax.py` add hash matches
  `219c167e…`, `tests/test_invoice.py` modify hash matches `a9379143…`,
  `legacy.py` is absent. `git status` shows exactly those expected changes;
  acceptance re-run passed.
- Source fixture repository `build-repo` remains at base
  `8097d008d894ae7e375a4ba38d2161089ae65cfd` with a clean worktree. The
  production repository was not modified by the run.

### 4.2 Standard Document (run `20261206-031651-15ecbaf2`, parent `2ebfdd7e`)

- 2/2 workers eligible (claude, codex), all `SUCCESS`.
- Review: 17/17 required claims answered, 0 uncovered, 0 unsupported, 88
  deterministic ref checks, 3 API requests / 2 tool rounds, `evaluator_source=http_api`.
- Final L3/L4 support: 16 supported/sufficient + A:F-07 unresolved
  (approval-absence rule); the raw Evidence/Domain answer was 17 supported.
- All 17 claims have operator decisions (`decisions.jsonl`: 17 records).
- READY v1 fusion delivery: 16 body claims; `validation.valid=true`; A:F-07 is
  in the review log, not the body. B:F02 (`INV-002` twice) and B:F03
  (ledger-vs-register total) are supported and present in the body after the
  RC14 scoping fix.
- Independent artifact hashes (also byte-identical to the run exports):
  Word `5fcd8f195ec9c6abe6ef4563f7df90adf75e05a229aa1d4f728bc5fc7f4e0b14`,
  Excel `f1fc8718a123af6af64d461be8bdb55f5f73b5ddf6e49b934a3f98ab588b9076`,
  PDF `657af1fa938ff93df79781c10914d68b82f39a9a3bae013a62ceb9d5b9899f27`.
- Independent parse: all three formats contain `130,000`, `INV-002`,
  `120,000` and `30,000`; the Excel has 16 body rows; the PDF and DOCX also
  contain `P-003`/`BT-003`.
- Freeze binding: verdict `39cc7fe9…`, scorecard `95e35ff0…`, review report
  `ca5caad8…`, baseline `7af4717b…`; freeze file SHA-256
  `22d8bdb0bfd552a25adadf1638f1dad8df424fcc4efd5338c16e6c432c08e5db` matches
  the summary.

### 4.3 Four-agent Deep (run `20261206-032606-484aa482`, parent `2ebfdd7e`)

- 4/4 eligible: A=codex, B=agy, C=claude, D=opencode; all `SUCCESS`.
- Frozen plan `61103d8d…`, role plan `c8766a6d…`, policy `f346740c…`; budget
  9 logical stage calls of 11, 13 API requests, 8 tool rounds; no limit event.
- Review: 36/36 required claims answered, 0 uncovered/refused/unsupported, 208
  deterministic ref checks; 5 disputes, 5 arbitration records, all `accepted`;
  correction added `review:NEW-1` and withdrew none.
- Event chain verified in `events.jsonl`: `REVIEW_COMPLETED` true at seq 156,
  `DEEP_REVIEW_COMPLETED` true at 157, `VERDICT_FROZEN` at 158, `REVEALED` at
  160, then terminal `COMPLETED` (seq 159 is the intervening state-change
  event). Seal is the initial blind state; no reveal precedes freeze;
  `blind_compromised=false`.
- Freeze hash audit against actual files:
  verdict `9f7fb3eb…`, scorecard `c0801022…`, packet `7bf7a91d…`, blind map
  `c19008d7…`, baseline content `f21228e3…` (equals
  `review/baseline/baseline.json.baseline_hash`), arbitration `44a733ac…`
  (equals the latest arbitration record). All matched.
- READY v1 fusion: 30 body claims, `validation.valid=true`. The final support
  records resolve `C:F-05` and `D:F-007` to `unresolved/insufficient` under the
  approval-absence rule, and `B:F-08`, `D:F-004`, `D:F-009` to
  `supported/insufficient`; none enters the body. `review:NEW-1` is rejected.
- Independent artifact hashes:
  Word `f8412e14717b693dabef04b63ea007f2ad803bf6083a5e3b298f68b8d905dea2`,
  Excel `646ea98c6b06f9270a147c910cccb78ad34c34ace6625e7e2ac2d8c9c8fee084`,
  PDF `4785aacfac3e0e6c7e39f73f78cb97dd5739078b7cfce6e62dc4bfe0bbbc577f`.
- Independent parse: all three contain `130,000`, `INV-002`, `120,000`,
  `30,000`, `P-003` and `BT-003`; the Excel has 30 body rows.

### 4.4 Natural-language Skill (run `20261206-045731-e65dc84e`, final `1f77ea4`)

- Launched from the natural-language prompt in the captured transcript, using
  `skills/universal-agent-arena/SKILL.md`, `--strategy debate`,
  `--review-depth Deep`, root `skill-root3`.
- 4/4 eligible (`valid_count=4`, `partial_quorum=false`); plan `b43cdf47…`,
  role plan `c8766a6d…` (same canonical 11/12 Deep plan).
- Correction withdrew C:F1–C:F6; snapshot v2 has 28 claims (22 accepted, 6
  withdrawn), `snapshot_sha256 538cc8a0…`. Evidence/Domain required/answered
  **22/22**, 61 ref checks, 0 uncovered, 0 unsupported, 5 disputes, 5
  arbitration records, `evaluator_source=http_api`.
- Freeze/reveal: `VERDICT_FROZEN` before `REVEALED`, then `COMPLETED`;
  mapping A=agy, B=claude, C=codex, D=opencode; winner D/opencode 97, A 96,
  B 95, C 68; `blind_compromised=false`. Freeze hashes independently match:
  verdict `6234885f…`, scorecard `b7b0eb9b…`, baseline `365b8074…`,
  arbitration `48debc39…`, judge reviews `29e90387…`, packet `11d6ec11…`,
  blind map `935cd858…`.
- Committed Skill evidence is byte-identical to the run originals for verdict,
  scorecard, freeze, review report, claims v1/v2, correction, L3/L4, packet
  hash and HTTP audit.
- Pre-reveal identity discipline: the agent transcript was scanned tool-call by
  tool-call. It reads `input-manifest.json` (the allowed input manifest) and
  judge-packet candidate files, but no content of `telemetry.jsonl`,
  `blind-map.json`, `worker-runtime.json`, run `manifest.json`,
  `progress-map.json`, `events.jsonl` or `usage.jsonl` before reveal. It did
  `ls -la` of the run root once at 05:19 (filenames/sizes only; no file
  contents/mapping); see P2-5. The mapping was never seen; the subsequent
  reveal was the first identity disclosure.
- Delivery limitation: no `decisions.jsonl` and no `deliveries/` exist for this
  run. `arena deliver --mode plan` returned an empty body with all claims
  unresolved. The final report discloses this and does not claim a Skill Office
  export. Standard and manual Deep prove the Word/Excel/PDF chain.

### 4.5 Install/upgrade/rollback

`tests/e2e/test_install_rollback.py`: 3 tests OK, isolated temp HOME, legacy run
read-only, no global writes. Included in the independent G10 run.

## 5. Whole-repository and security audit

### 5.1 File-review ledger

At HEAD `36c3270`, `docs/validation/v3-release-closure/file-review.jsonl`
contains **771 rows** for **772 tracked files**. The only tracked file without a
row is `file-review.jsonl` itself, exactly as required. Verification:

- 0 duplicate paths; 0 paths that are not tracked; 0 missing tracked paths
  except the ledger itself.
- Every row's `blob_sha1` equals `git hash-object <path>` (SHA-1) and every
  `size` equals the actual byte length. **0 SHA mismatches, 0 size mismatches.**
- Categories: 352 audit-evidence, 92 unit tests, 91 product-runtime, 66
  task-pack files, 64 documentation, 26 schemas, 21 other, 18 integration, 14
  security, 9 e2e, 7 browser, 5 skill, 3 repository-config, 2 test-support, 1
  CLI entrypoint.

### 5.2 Sanitization commit audit

The coordinator changed HEAD during the review to redact host-specific paths.
The chain `4522560..36c3270` was audited, not trusted:

- Zero non-`docs/` files changed; runtime/test/config content is the reviewed
  `1f77ea4`.
- 62 text files changed. A normalized diff (absolute paths and placeholders
  reduced to `<PATH>`) found exactly **one** substantive change: the announced
  `release-checklist.md` pointer from `round2-rc14b-*` to
  `round2-rc15d-*`. All other changed lines differ only by the redaction.
- The three hash-bound Build JSON files were restored to original bytes; the
  committed plan still recomputes to its `plan_hash`
  (`0f1628ac…`), so the restoration did not break the binding.
- Remaining host-path occurrences in tracked files are limited to the three
  restored Build JSONs (OS temp clone path, by design), `SANITIZATION.md`
  (describes the placeholders), and a generic `/Users/<user>` example in
  `core-acceptance.md`. No credential is present. This is disclosed as a
  hygiene limitation (P2-9).

### 5.3 Secrets

Scanned all tracked files for private-key blocks, AWS/GitHub/Slack-style tokens,
`Authorization: Bearer/Basic`, cookie values, `.env`/credential/key files,
`api_key`/password literals. No secret value was found. Test/doc references to
`api_key_env` and `Authorization` are names/prose, not values. The example
config has `"http_api": null`; credentials are only read through
`endpoint_env`/`api_key_env`. `runs/` and `config/agents.local.json` are
gitignored and untracked; no run/private config is in the release tree.

### 5.4 Product / release documentation

- `scripts/arena/version.py` is `3.0.0`; README says V3.0.0 and marks Windows
  NOT CERTIFIED, human oracle/real-model quality NOT EVALUATED and proprietary
  Office rendering NOT CERTIFIED.
- README/`docs/usage.md` cover install, config, backup (`backup --backup-dir`),
  restore (`--restore`), rollback (code switch + compatible data copy, old run
  read-only), loopback Web, Skill entry and known limitations.
- `RELEASE_NOTES.md` does not yet exist and no tag/merge/Release has been made.
  The release checklist explicitly lists these as post-GO actions; they are
  release actions, not pre-review code defects (P2-6).
- Acceptance inputs are synthetic (`Synthetic Service Contract`, fictional
  parties, `SYN-*` identifiers); no enterprise data was found.

### 5.5 `origin/main` ancestry and the five Windows fixes

`origin/main` is `c745f70`. Independent check:
`git merge-base --is-ancestor origin/main HEAD` exits 0 and
`git rev-list --count HEAD..origin/main` is **0**; main is an ancestor of this
branch (the branch is 191 commits ahead). The earlier coordinator note that
main had unmerged commits was therefore stale for this checkout. The handoff
document claiming the old `8513b784` branch lacks five delivery fixes predates
this worktree. Independently verified in the current tree:

1. `workspaces.py`: `_private_mkdir` (POSIX 0700; Windows inherit + explicit
   ACE) and `_grant_current_user` (`icacls /grant:r ... (OI)(CI)F`) present.
2. `adapters/opencode.py`: always passes `--opencode-bin` with
   `command_for(config)`; `opencode_worker.py` resolves with `shutil.which`.
3. `adapters/agy.py`: reads `error`/`finished_reason`, and a denied action with
   `SUCCESS` is `permission_denied_recovered`, not a blanket failure.
4. `results.py`: `utf-8-sig` BOM parsing; integrity veto only for run-scoped
   events without a `worker` field.
5. `judge_packet.py`: `utf-8-sig`; `runner.py`: child Python gets `-I -X utf8`.

All five are covered by tests in the full suite (Windows ACL test is the one
skip). `origin/main` can be fast-forwarded to the reviewed SHA after GO; the
release process must still re-run the suite/gates/browser after any main/tag
mutation and re-freeze the release SHA if a runtime difference appears.

## 6. Gate-by-gate disposition

| Gate | Status | Independently checked evidence | Gap / note |
|---|---|---|---|
| G01 | **PASS** | 22 focused tests (intent before send, unsettled replay no resend, cross-process once, corrupt ledger rebuilt, frozen caps/deadline, bounded HTTP timeout, missing usage null); real Deep 17 intents/results = 4 CLI + 13 API; Skill 14 = 4 CLI + 10 API | Dedicated RC13 API-cap test is full-suite-only (P2-2) |
| G02 | **PASS** | 26 focused tests: RC03 transaction/torn tail/complete-line corruption/snapshot rewrite/baseline binding/decision projection/READY immutability; stream CAS; reader liveness; doctor recovery | None |
| G03 | **PASS** | 47 focused tests: tampered patch/plan/path/symlink/binary/empty plan, preimage old bytes, unrevealed/non-Build/unknown binding; real Build apply in separate clone; plan hash recomputed; acceptance 0 | None |
| G04 | **PASS** | 89 focused tests (RC05 + all web security): invalid/empty scoped never full, scoped oracle/metrics no global leak, read-only scoped, all route helpers; plus independent browser auth/logout | None |
| G05 | **PASS** | 44 focused tests: real XLSX sheet/cell/formula, multi-page PDF page 2, DOCX, CSV streaming, scanned/encrypted/corrupt refusal, stat-before-read and archive/PDF caps; S26/S27; real Standard/Deep anchors include xlsx/pdf/docx/csv/md | None |
| G06 | **PASS** | 30 focused tests: RC07 L1–L4, RC14 duplicate/total scoping, RC15 withdrawn batch, RC15b snapshot finalize, synthesis/Office; real Standard B:F02/B:F03 supported/delivered; manual Deep 30-claim fusion; wrong duplicate/approval/amount claims still rejected | Raw-vs-final support counts need labels (P2-1) |
| G07 | **PASS** | 40 focused tests: policy/code/build baselines, no-anomaly not incomplete, pending acceptance checks, unsupported-only input, frozen baseline binding, one baseline per run | None |
| G08 | **PASS** | 37 focused tests: six strategy plans/behaviour, Team/Hybrid Deep rejected at preflight, one Deep batch, missing role blocks, Skill entry names `--strategy debate/review`; real Deep 4 workers at 11/12; Skill 4 workers at 11/12 | None |
| G09 | **PASS** | 62 focused tests: full evaluation key, no/empty oracle, unknown/incomplete, zero findings, raw/final separation, V7 real V1 worktree + recompute command; synthetic flag preserved | V3 arms use explicitly synthetic workers; no real-model quality claim |
| G10 | **PASS** | 21 focused tests: RC11 migration/backup/restore, mappings/evaluations preserved, corruption/divergence refusal, 3 install/upgrade/rollback tests | None |
| G11 | **PASS (recorded limitation)** | Mac real: Standard 2/2 + 17/17 + 16-claim READY + Word/Excel/PDF; Build real apply/verify; manual Deep 4/4 + 36/36 + 5 arbitrations + 30-claim READY + Office; natural-language Skill 4/4 + 22/22 + freeze/reveal + winner D; browser 7 pages; synthetic data only | Standard/Build/manual Deep/browser ran on parent `2ebfdd7e`; only Skill ran on final `1f77ea4` (P2-4). RC15 touches only Deep evidence/finalize; final Skill exercises that path |
| G12 | **PASS** | 771/772 file-review rows exact (self excluded); full suite 1133 OK; compile 0; G01–G10 418 tests; independent the 12-gate audit; version 3.0.0; README/usage/install/backup/restore/rollback; secrets/enterprise scan clean | Release actions (tag/main merge/RELEASE_NOTES) are post-GO and not yet performed (P2-6) |

## 7. Findings by severity

### P0 — none

### P1 — none

### P2 — recorded, non-blocking

1. **Raw-vs-final support counts are ambiguous in summaries.**
   `round2-rc14b-deep-summary.json` reports 36 supported / 33 sufficient, but
   the authoritative support records resolve C:F-05 and D:F-007 to
   `unresolved/insufficient` (approval-absence rule) and the delivery body has
   30 claims. Standard’s review report says 17 supported while final support is
   16 + A:F-07 unresolved. Also `unresolved_claims` is empty in the Standard
   delivery document and lists 3 in Deep while `validation.unresolved` lists 5
   (the extra two were accepted decisions downgraded by L3/L4). No false fact is
   delivered; the fields should be labeled “raw evaluator” vs “final support”.
2. **Gate logs omit the dedicated RC13 regression file.** The 19 tests in
   `tests/unit/review/test_release_closure_rc13.py` cover the RC13 plan caps,
   tool batches, workspace-root reads and integrity scratch rule; they pass in
   the full suite but are not in G01/G05/G08 focused logs. Add them to a gate
   or to G12’s automation evidence.
3. **File-review metadata gaps.** 21 product-runtime rows have no direct test
   reference, including `web/static/app.js`, `index.html`, `style.css` and
   helper modules; their evidence is suite/browser-based but the row says
   “static-scan”. `risk_review` is null for several `broad_exception` rows
   (aggregation, backup, claims, evidence). This is an auditability gap, not a
   runtime defect; the flagged handlers inspected are fail-closed or
   deliberately optional.
4. **G11 final-SHA scoping.** Standard, Build, manual Deep and browser evidence
   is bound to parent `2ebfdd7e`; the final SHA `1f77ea4` has the
   natural-language Skill Deep run (22/22, freeze/reveal) but no Office
   delivery from that run. RC15’s diff is confined to Deep evidence/finalize
   (`deep.py`, `evidence.py` and tests), so the affected path is exercised by
   the final Skill run and the unaffected Standard/Build paths are unchanged.
   For maximum release assurance, re-run at least one Standard or Deep delivery
   after the post-GO merge / before tagging, or record this as a formal scope
   limitation in release notes.
5. **Skill report wording about identity files.** The final report says it did
   not read `manifest.json`, but the agent did read the allowed
   `input-manifest.json` and performed one `ls -la` of the run root (metadata
   only, 05:19, before reveal). No identity content/mapping was read and
   `blind_compromised=false`; clarify “run identity files” in future reports.
6. **Release actions are still pending.** No `v3.0.0` tag, main
   fast-forward, GitHub Release or `RELEASE_NOTES.md` exists yet; the checklist
   marks these as post-GO actions. `origin/main` is already an ancestor of the
   reviewed branch (0 commits ahead), and the five Windows/delivery fixes are
   present, so this is a release-action step, not a merge conflict. The suite/
   gate/browser must be re-run after any main/tag mutation, with a release-SHA
   re-freeze if a runtime difference appears.
7. **Usage observability.** `budget_ledger.tokens: 0` appears in the Standard
   and Deep summaries while `usage.jsonl` correctly records
   `tokens_status/cost_status = unknown` with “never recorded as 0” warnings.
   The 0 is an internal counter, not measured usage; label it `null/unknown` in
   the public summary to prevent misreading.
8. **Withdrawal authority is not separately adjudicated.** The RC15 filter
   correctly excludes withdrawn claims, and the real Skill run’s six
   withdrawals were justified duplicate/unbound claims. A future correction
   could name a live claim by position; the correction rationale and review log
   make this auditable, but a human read of `correction.json` remains the
   control. No evidence of suppression in this acceptance.
9. **Residual host-path/evidence hygiene.** Three Build JSON files retain the
   OS temp clone path by design (hash-bound and disclosed); a few older
   validation files contain placeholder/generic paths. No credential or
   enterprise data; the sanitization note documents the exemption.
10. **Status/evidence bookkeeping.** At evidence-read time `round2-rc13.md`
    started with `Status: IN PROGRESS`, and `ledger.json` /
    `release-checklist.md` still carried the pending-review state. After this
    review was delivered, the coordinator applied docs-only GO status updates
    to those three files (release status GO, RC review statuses
    PASS_INDEPENDENT_REVIEW, G12 PASS). They contain no code or acceptance
    changes. They were uncommitted at the end of the review, so the
    file-review rows for those docs still describe committed HEAD `36c3270`;
    commit them and regenerate the rows (or revert them) before the release
    commit.

## 8. Known limitations / not evaluated

- Windows real V3: NOT CERTIFIED; the Windows-only ACL test is the single
  skip. No all-platform claim is made.
- Human golden set / real-model quality: NOT EVALUATED; the oracle is
  synthetic; no accuracy claim is made.
- Proprietary MS Office/WPS rendering: NOT CERTIFIED; real DOCX/XLSX/PDF files
  were generated and parsed, but vendor application layout was not verified.
- Skill run formal Office delivery: intentionally not produced because the 22
  operator claim decisions were not fabricated; Standard/Deep prove that chain.
- Deep challenger responses were minimal and raised no counter-challenge in the
  manual run; recorded as model behavior, not a platform PASS.
- Baseline observability on the simple Skill input: `content_status=complete`
  but no contract amount read, null evidence/risk counts, and a coverage
  limitation; the candidates’ facts were independently verified, but the
  baseline extractor is a quality gap.
- CLI model identity/token/cost mostly unknown; recorded as unknown, never 0.
- Historical 50+28 gate matrices are inherited evidence; this review
  independently verified the current 12 gates, the full suite and the real
  acceptance artifacts, not a re-execution of every historical item.

## Final line

FINAL VERDICT: GO
