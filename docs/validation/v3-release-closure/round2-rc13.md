# Round-2 continuation (RC13) — real-path blockers and final re-verification

Status: **GO** — independent final review returned **0 P0 / 0 P1** and
`FINAL VERDICT: GO` (2026-12-06). See §6 and
`round2-independent-review-RC15.md`. Round-2 continuation; not a new round.

Baseline for this continuation: RC2 evidence tree `080d7e3` / product
`99645ac1990a10a42b1c4e1686dc39b0be9360e2`. Final RC13/RC14/RC15 code+test SHA:
**`1f77ea4f57bbabe2bcd5c6df5df6bb30dee706d2`** (RC13 baseline
`f8da7ac1a2112924b18b28366e99edb0d08c7452`; interim RC13b
`c82f849d53f5520fe233a92b5599bd5bc272f29e`; RC14 `528d5f59`; RC14b
`2ebfdd7e`; RC15 intermediates `522e3856`, `fd0609b3`).

## 1. Why this continuation exists

The user authorized one more real acceptance attempt with the existing
authorized local CLI quota and the local Magpie `tad-main` judge route. The
first real four-agent Deep run (`20261206-011423-f6fa3240`) then exposed
production blockers that no synthetic test had exercised. Per Round-2 scope
("any genuine blocker found during verification"), they were fixed as RC13
instead of starting a new round.

## 2. Blockers and fixes (all RED→GREEN)

| ID | Real observation | Root cause | Fix |
|---|---|---|---|
| RC13-01 | Deterministic resolver checked 8 of 157 refs; every realistic Standard review incomplete | `review.max_tool_rounds` (MODEL tool-round budget) was reused as the total local ref-check budget | New `review.max_ref_checks` (default 10000) and `MAX_DETERMINISTIC_REF_CHECKS`; model budget no longer starves local checks |
| RC13-02 | Evidence/Domain role aborted: `at most 8 tool calls are allowed per round` | A legal OpenAI tool batch was treated as an attack | Execute legitimate batches; calls beyond the role's total 32-call budget get an explicit error result instead of aborting; unauthorized/scope calls still fail closed |
| RC13-03 | Tool rounds would exhaust `api_requests` after the logical cap | Frozen api cap equaled the logical hard cap | `api_request_cap = hard_cap × (1 + max_tool_rounds)`, frozen in the plan; every request still reserves |
| RC13-04 | First real tool call rejected: `run_id does not match the evaluator's authorized run` | The prompt never exposed the authorized run id | `evidence_context.run_id` + explicit instruction; server-side scope check unchanged |
| RC13-05 | `read_range` rejected all real files: `the frozen copy is not available` | Prepared workspaces live under configured `workspace_root`, outside the run dir | Resolve hash-verified copies from `worker-runtime.json` cwds (run-recorded roots only) |
| RC13-06 | A malformed CSV row id aborted the required role | Argument mistakes were treated like scope violations | `ToolInputError` → bounded error result; path/escape/hash/run-id failures remain plain `ToolError` (fail closed); redundant `relative_path` verified and ignored for non-git reads |
| RC13-07 | Challenger failure recorded as "no real challenger adapter" | Default text masked a real adapter error | Persist the real failure/partial reason in the dispute record |
| RC13-08 | Real run froze the Deep plan at strategy-level 12/13 without the role plan | Workers reserved first and froze the looser strategy cap | Deep's first plan now freezes the canonical 11/12 caps and carries the role plan |
| RC13-09 | G05 ingest read text/CSV before applying its byte cap; CSV materialised all rows | Pre-parse bound not proven | Stat-before-read byte caps; streaming CSV with explicit "further rows were not parsed" |
| RC13-10 | Full suite flaked in the three-arm degradation test (`tp 1 != 0`) | Fixture relied on a slot tie-break to select the false-claim worker | False worker now has strictly more findings (two false claims), so the winner is deterministic regardless of slot; 3/3 repeated runs GREEN |
| RC13-11 | Real Standard review aborted: `ImportError: cannot import name '_document_bytes' from 'arena.evidence.docx'` | `_docx_range` imported the helper from the wrong module; no test read a real DOCX through `read_range` | Import from `arena.evidence.ingest`; new real-DOCX `read_range` test |
| RC13-12 | Real Claude worker wrote a valid `output/result.json` but was ineligible (`worker-prepared inputs changed`) | Document integrity compared the whole workspace; a scratch file outside `output/` looked like an input change | Compare every prepared file (unchanged/missing fails) and close only the `input/` tree to additions/removals; scratch outside `output/` is allowed |
| RC13-13 | Real Standard review froze a 16/17 strategy plan while its execution role plan was 3/4 | Only Deep runs froze the canonical role-plan caps at the first reservation | Standard direct/review/race now freeze their canonical plans too (1/2, 3/4, 5/6); team/hybrid keep their explicit strategy budgets |
| RC13-14 | The first fully completed real Standard review (run `20261206-025445-c50d4b3c`, 16/16 claims, HTTP judge) still dropped two true claims: B:F02 (`INV-002 appears twice`) and B:F03 (ledger-vs-register totals) | The deterministic duplicate rule contradicted a claim whenever ANY cited context row had another invoice; the total rule summed payment rows and compared them to a ledger subtotal. The invoice comparison also treated `INV-002` and `INV002` as different. | Scope duplicate rows to the claimed contract/invoice; require two matching rows in ONE source; normalize identifiers; skip total recomputation across mixed sources. New `test_release_closure_rc14.py`. Re-evaluating the frozen snapshot turns both claims `supported/sufficient`. |
| RC15 | The first natural-language Skill run (`20261206-040237-79b448e4`) reached `AWAITING_JUDGE` with 4/4 eligible and 31/31 claims answered, but `review/report.json` stayed `completed=false`: the correction withdrew C:F-03/D:F1/D:F2/D:F3, yet Evidence/Domain still required and answered them. Their empty (withdrawn) refs made the deterministic layer unresolved while the evaluator marked the true text `supported`, so finalize refused the whole review as a false supported-vs-evidence conflict; `freeze` correctly refused. | `_evidence_domain_stage` filtered required claims only on a non-empty statement; withdrawn claims are retraction records, not live claims under review. | Filter `status == "withdrawn"` out of the Evidence/Domain batch and its required set. New `test_release_closure_rc15.py` plus the existing R08 withdrawal test now asserts the batch contains exactly the surviving v2 claims and excludes the withdrawn one. RED on the parent (`seen K1,K2`), GREEN on the fix. |
| RC15b | The second natural-language Skill run (`20261206-042522-6c83a509`) withdrew D:F1–D:F4 and added one new claim; the review then answered 19/19, but finalize still refused on **B:F-002**: the raw finding cited the valid data-row anchor **plus** a non-existent header-row anchor. The reviewed ClaimSnapshot carried only the valid row and the evaluator supported the claim from it, but `_resolve_claim` marked the whole deterministic claim `unresolved` because *any* raw ref was unresolved, and finalize treated that status as decisive. | Finalize conflated the raw candidate's ref set with the refs actually reviewed in the ClaimSnapshot; an extra non-snapshot raw ref could veto a snapshot-backed claim. The first attempted fix — treating any claim with one verified check as `verified` — was **rejected**: it made `test_supported_on_unverifiable_evidence_never_completes` pass a claim citing a ghost ref and was reverted. | Keep `_resolve_claim` strict (an unresolved ref keeps the deterministic claim unresolved, so ghost citations are never silently accepted), bind each deterministic check to its `anchor_id`, and make `finalize_deep_review` compare the reviewed `snapshot_v2`/`snapshot_v1` refs: a supported claim passes only when every snapshot ref is verified and none is rejected/unresolved; a ghost ref that survives into the snapshot still blocks. New `MixedReferenceTests` (extra-raw-ref passes; snapshot-ghost-ref blocks) in `test_release_closure_rc15.py`. The third real Skill run on the final SHA is recorded in §4.4. |

RED/GREEN evidence:
`logs/rc13-probe-red-batch-cap.log`, `logs/rc13-real-probe-1-batch-cap.log`,
`logs/rc13-real-probe-2-run-id.log`, `logs/rc13-real-probe-3-workspace.log`,
`logs/rc13-real-probe-4-green-evidence-domain.log`.
The final real HTTP probe answered **26/26 claims, 0 refused, 0 uncovered**
against the failed run's frozen snapshot.

## 3. Tests and gates on `1f77ea4f`

- Full suite on the final tree: **1133 tests, OK (skipped=1)**, 299.5 s —
  `logs/round2-rc15d-full-suite.log`. The skip is the Windows-only ACL case;
  Windows V3 remains **not certified**. The first RC15 run exposed and fixed
  an outdated R08 withdrawal assertion; the final tree is green.
- Compileall: exit 0 — `logs/round2-rc15d-compileall.log`.
- Focused G01–G10 gate logs: `logs/round2-rc15d-g01.log` … `g10.log`, all PASS
  (G06 now runs the RC14 support-scoping, RC15 withdrawn-claim and RC15b
  snapshot-ref regressions); summary `logs/round2-rc15d-gates-summary.log`.
- RC15 RED/GREEN: `logs/rc15-red-withdrawn-claim.log` (fails `['K1','K2'] !=
  ['K1']` on the parent) and `logs/rc15-green-withdrawn-claim.log` (passes).
- The prior `round2-rc14b-*` suite/gate logs remain the evidence for the
  parent tree `2ebfdd7e`; the RC15 change is scoped to the Deep
  Evidence/Domain required-claim filter, the snapshot-ref finalize check, and
  their tests.
- G05 PASS with the pre-parse caps; G09 reruns the deterministic three-arm
  comparison.
- Version `3.0.0`; README/usage install, backup, restore and rollback
  commands updated.

## 4. Real acceptance (G11)

All runs below use synthetic inputs only, the local `tad-main` HTTP judge, and
the existing authorized local CLI quota. No enterprise data, credential or
global model configuration was used or printed.

### 4.1 Build direct — PASS

- Run: `20261206-031822-0d60086b`; strategy `direct`, Standard, one Claude
  worker, frozen base `8097d008d894ae7e375a4ba38d2161089ae65cfd`. This probe
  ran on parent `2ebfdd7e`; RC15/RC15b do not touch Build or acceptance paths.
- Worker `SUCCESS`, eligible; frozen acceptance `python3 acceptance/check.py`
  returned **0 / acceptance-ok** (`PASSED`).
- The operator read the real diff: `invoice.py` implemented and legacy import
  removed, `tax.py` added, `legacy.py` deleted, tests extended; no assertion
  was weakened. Verdict frozen and identity revealed (`A -> claude`).
- Apply was planned against a **separate clone** at the same base commit:
  `modify invoice.py`, `delete legacy.py`, `add tax.py`,
  `modify tests/test_invoice.py`. `preview` wrote nothing, the CLI approved the
  exact plan hash, `apply` reported `applied=[...]`, `verify` reported
  `verified=true`, `mismatches=[]`, acceptance PASSED. The source fixture
  repository remained at its base commit with a clean status.
- Evidence: `logs/round2-rc14b-build-{run,wait,plan,approve,apply,verify}.log|json`,
  `logs/round2-rc14b-build-summary.json`.

### 4.2 Document Standard — PASS

- Run: `20261206-031651-15ecbaf2`; strategy `review`, Standard, two workers
  (claude, codex), frozen plan **3/4** with the canonical Standard role plan.
  This probe ran on parent `2ebfdd7e`; the RC15 diff is confined to the Deep
  Evidence/Domain filter and `finalize_deep_review`, which Standard does not
  call.
- Both workers `SUCCESS` and **eligible**. The real HTTP Evidence/Domain pass
  answered **17/17 required claims**, no uncovered claim, no deterministic
  veto; 82 local reference checks; 3 API requests / 2 tool rounds.
- L3/L4 records: **16 supported/sufficient + 1 unresolved** (A:F-07: the
  approval-absence rule deliberately refuses to turn "the note has no
  signature" into proof that approval never happened). The unresolved claim is
  not delivered as a fact; B:F04 still records the acceptance gap.
- This run is the RC14 regression proof: B:F02 (INV-002 twice) and B:F03
  (ledger vs register) are now **supported** and appear in delivery, after the
  duplicate/total scoping fix.
- Verdict frozen, identities revealed (`A -> claude`, `B -> codex`). All 17
  claims received operator decisions; fusion delivery executed as **READY v1**
  with **16 body claims**, `validation.valid=true`, only A:F-07 unresolved.
- Real exports from the READY version were independently parsed:
  Word (`5fcd8f19…`), Excel (`f1fc8718…`) and PDF (`657af1fa…`) each contain
  `130,000`, `INV-002`, `120,000` and `30,000`.
- Evidence: `logs/round2-rc14b-standard-{run,wait,delivery-plan,delivery-execute,exports}.log|json`,
  `logs/round2-rc14b-standard-summary.json`.

### 4.3 Four-agent Deep — PASS

Run `20261206-032606-484aa482`: strategy `debate`, Deep, four workers enabled.
This probe ran on parent `2ebfdd7e`; RC15/RC15b change only the Deep
Evidence/Domain required-claim filter and finalize snapshot-ref authority, and
the final-SHA natural-language Skill run in §4.4 exercises the corrected Deep
chain end-to-end.
The first reservation froze the canonical **11/12** role plan
(`plan_hash 61103d8d…`, `role_plan_hash c8766a6d…`). All four workers finished
`SUCCESS` and **eligible**: codex (A), agy (B), claude (C) and opencode (D).
opencode exited 0 after ~15.8 minutes of self-validation; its adapter recorded
`permission_denied_recovered: permission denied: shell` as a non-fatal reason.
Worker identities remained sealed until the verdict was frozen.

The Deep chain then executed on the real local `tad-main` HTTP evaluator:

- frozen baseline; two real challenger calls (both raised no counter-challenge
  on the five top positions); one correction that added `review:NEW-1` with
  new anchor evidence; **one** Evidence/Domain batch over ClaimSnapshot v2; and
  one chief arbitration pass.
- Review **completed** at 03:54:19 UTC: **36/36 required claims answered**,
  no uncovered or refused claim, **208** deterministic reference checks, no
  deterministic veto. Support: **36 supported** (33 sufficient, 3
  insufficient: B:F-08, D:F-004, D:F-009). Five disputes, five `accepted`
  arbitration records, each with preserved limitations.
- Budget: 9 logical stage calls of the frozen 11 (synthesis deterministic; one
  reserve unused), 13 HTTP requests, 8 tool rounds, 1800 s wall clock not
  reached (run 03:26:07 → review completed 03:54:19, 1692 s). No limit event.
- Independent operator re-read of all six inputs confirmed the core facts
  (130,000 vs 120,000; INV-002 twice; P-003/BT-003 absent from ledger; AR
  debits 100,000 vs revenue credit 120,000; no acceptance date/signature).
  32 claims were accepted, `review:NEW-1` rejected as internally inconsistent
  ("no cross-document value discrepancy" vs the P-003/BT-003 gap acknowledged
  in the same sentence), and the three insufficient claims were left
  unresolved rather than shipped as facts.
- Verdict/scorecard frozen; reveal mapping **A → codex, B → agy, C → claude,
  D → opencode**; `blind_compromised=false`.
- Fusion delivery **READY v1**: 30 body claims, `validation.valid=true`;
  C:F-05 and D:F-007 remain unresolved under the approval-absence L3/L4 rule,
  B:F-08/D:F-004/D:F-009 remain operator-unresolved, and `review:NEW-1` is
  excluded. Exports parsed independently: Word `f8412e14…`, Excel `646ea98c…`,
  PDF `4785aacf…`; all three contain `130,000`, `INV-002`, `120,000`,
  `30,000`, `P-003` and `BT-003`.
- Evidence: `logs/round2-rc14b-deep-*` (summary, status, review report,
  ClaimSnapshot v2, L3/L4 record, verdict, scorecard, freeze, reveal, delivery
  plan/execute, exports), `logs/round2-rc14b-deep-arbitration/`, and
  `artifacts/round2-rc14b-deep/*.docx|xlsx|pdf`.

Recorded limitations: the two challenger responses were minimal and raised no
challenge (real HTTP 200, 17/18 bytes, recorded as generated with no
counter-evidence); only claude exposed an observed model
(`workbuddy/hy4flash`), the other three CLIs reported
`cli_envelope_not_exposed`; and raw candidate citations for sample findings
were rejected by `arena verify` for composite XLSX excerpts / free-text
locators even though the ClaimSnapshot anchor refs and arithmetic were exact.
None of these changes the evidence-backed claim result; they are recorded as
citation/observability limitations, not as a business PASS overclaim.

### 4.4 Browser, Skill and clean install — PASS (recorded limitations)

- Seven-page browser acceptance (`node tests/browser/run_workbench.mjs`):
  **PASS**, exit 0, `{"step":"PASS"}`; real Word and PDF downloads were
  independently parsed and hash-matched (`wordSha cc29c977…`, `pdfSha
  116db61a…`); narrow 375px overflow false; logout 204.
  Log: `logs/round2-rc14b-browser.log`.
- Excel was exercised on the real Standard delivery: the READY v1 export
  (`f1fc8718…`) parsed with openpyxl and contained the expected business
  amounts (see 4.2).
- Clean install/upgrade/rollback (`test_install_rollback.py`): **3 tests OK**,
  isolated temp HOME, legacy run read-only, no global writes.
  Log: `logs/round2-rc14b-install.log`.
- Natural-language Skill trigger: **PASS on the final SHA**, after two
  blocked attempts that found the RC15/RC15b blockers. The successful run
  `20261206-045731-e65dc84e` was launched only from the natural-language
  prompt (`skill-work3/TASK.md`), strategy `debate`, Deep, root
  `skill-root3`, using the local `tad-main` HTTP judge and the existing
  authorized CLI quota.
  - The first reservation froze the canonical **11/12** role plan
    (`plan_hash b43cdf47…`, `role_plan_hash c8766a6d…`). Four workers
    (`claude`, `codex`, `agy`, `opencode`) all finished `SUCCESS` and
    **eligible** (`valid_count=4`, `partial_quorum=false`).
  - Correction withdrew **C:F1–C:F6** only: all six lacked resolvable anchor
    binding, and their statements duplicated anchor-verified claims in A/B/D.
    No supported content was lost. The surviving snapshot v2 has 22 claims
    (`snapshot_sha256 538cc8a0…`).
  - Deep Evidence/Domain then **completed true at 05:22:15 UTC**:
    **22/22 required claims answered**, 61 reference checks, **0 uncovered,
    0 unsupported**, `evaluator_source=http_api`, no deterministic veto;
    five disputes and five `accepted` arbitration records.
  - Verdict/scorecard frozen at 05:26:50 UTC (`verdict_sha256 6234885f…`,
    `scorecard_sha256 b7b0eb9b…`); reveal at 05:26:55 UTC:
    **A=agy, B=claude, C=codex, D=opencode**, winner **D/opencode** (97;
    A 96, B 95, C 68). Final state `COMPLETED`, `blind_compromised=false`.
  - Business result (all four candidates agree; independently re-checked
    excerpts): contract fee USD 10,000 (`contract.md` line 5), recorded
    payment USD 12,000 (`payments.csv` data row r1), evidence-supported
    difference +USD 2,000 (20%); due date **not computable** because no
    acceptance date/signature is recorded; no shared identifier links
    P-001/INV-001/BT-9001 to contract SYN-SKILL-001; missing invoice, bank
    record, amendment and signature are recorded as limitations, not as
    evidence of fraud. All 61 quoted excerpts were found verbatim; no
    candidate fabricated a locator.
  - The Skill agent verified 28 findings through the legacy per-finding path,
    re-read all inputs, and did **not** read `telemetry.jsonl`,
    `blind-map.json`, `worker-runtime.json`, `workers/`, `manifest.json`,
    `progress-map.json`, `events.jsonl` or `usage.jsonl` before reveal. Its
    transcript was independently scanned for those paths.
  - **Delivery-export limitation, recorded honestly:** the Skill agent did
    **not** record the 22 operator claim decisions needed for a delivery
    body. `arena deliver --mode plan` therefore returned `body_claims=[]`
    with all claims unresolved, and the agent correctly left that operator
    authority untouched instead of self-approving. The formal Office delivery
    chain is proven by the Standard and manual Deep runs (§4.2/§4.3), not by
    this Skill run; this is a scope limitation of the Skill acceptance, not a
    hidden pass.
  - Other recorded limitations: the baseline reports
    `content_status=complete` but `evidence_ref_count`/`risk_hypothesis_count`
    are null and the coverage limitation says "contract-named files were
    supplied but no contract amount could be read"; all four CLI adapters
    report `observed.model=not_yet_observed`; token/cost usage is unknown
    (recorded as unknown, never 0); `acceptance_argv` is not configured, so
    `acceptance_status_all_slots=NOT_VERIFIED`.
  - Evidence: `logs/round2-rc15d-skill3-summary.json`, `-task.md`,
    `-baseline.md`, `-verification.md`, `-verdict.md`, `-scorecard.json`,
    `-freeze.json`, `-packet-hash.json`, `-http-audit.jsonl`,
    `-review-report.json`, `-claims-v1.json`, `-claims-v2.json`,
    `-correction.json`, `-l3l4.json`, `-final-report.md`, and
    `logs/round2-rc15d-skill3-arbitration/*.json`.
  - The earlier blocked runs remain evidence of the RED states:
    `logs/round2-rc14b-skill1-*` (review `completed=false` on withdrawn
    claims, RC15) and `logs/round2-rc15-skill2-*` (review `completed=false`
    on B:F-002, RC15b). The second run also disclosed a pre-reveal
    `telemetry.jsonl` read and is **not** used as a clean blind acceptance
    run.

## 5. Residuals

Open after the real acceptance; none is a known P0/P1 in the final tree:

1. **Windows real** is **not certified** — no Windows execution; the
   Windows-only ACL test is skipped. No all-platform claim is made.
2. **Human oracle / real model quality** is **not evaluated** — the oracle is
   synthetic; no real-model accuracy claim is made.
3. **Proprietary MS Office rendering** is **not certified** — real DOCX/XLSX/
   PDF files are parsed and exported, but vendor application rendering was not
   verified.
4. **Skill delivery export** was not executed in the Skill run because the
   operator claim decisions were intentionally not fabricated; Standard/Deep
   deliveries prove the Word/Excel/PDF chain.
5. **Baseline observability** on the simple synthetic input: `complete` status
   with null evidence/risk counts and a "no contract amount could be read"
   coverage limitation. This is a quality/observability gap to review, not a
   claim that the delivered facts are unverified.
6. **Model/token observability**: CLI model identity is not exposed for most
   adapters and token/cost usage is unknown (recorded as unknown, not 0).
7. **Challenger depth**: both real challenger calls returned minimal
   responses with no counter-challenge in the manual Deep run; recorded as a
   model-behavior limitation, not as a platform PASS.
8. **Raw candidate citation formatting**: some raw composite XLSX excerpts /
   free-text locators are rejected by legacy `arena verify` even when the
   ClaimSnapshot anchor refs and arithmetic are exact; recorded as a citation
   formatting limitation.
9. **Evidence path hygiene**: host-specific absolute paths in the committed
   validation text are redacted to placeholders (`logs/SANITIZATION.md`).
   The three hash-bound Build evidence JSONs are intentionally byte-identical
   because their `plan_hash` covers the repo path; their only host value is a
   generic OS temporary clone path. No credential or enterprise data is
   present.
10. **Independent final review**: **GO, 0 P0/P1** (see §6). The ten P2
    findings in the review report are recorded as non-blocking release
    limitations/backlog; they do not change a delivered fact or permit an
    unsafe action.

## 6. Independent final review — GO

Reviewer: a separate final-review agent with no implementation role in this
worktree. Review snapshot HEAD `36c3270` (all post-`1f77ea4` commits are
docs/evidence only; zero non-`docs/` paths changed), final runtime code SHA
`1f77ea4f57bbabe2bcd5c6df5df6bb30dee706d2`. Full report:
[`round2-independent-review-RC15.md`](round2-independent-review-RC15.md).

Independently executed on the final tree:

- Full suite: **1133 tests, OK (skipped=1)**, 302.9 s, exit 0. The only skip
  is the Windows-only ACL regression.
- Compileall: exit 0.
- G01–G10 focused gates via the repository runner: **all PASS**, **418**
  focused tests, exit 0.
- Seven-page browser: independent rerun exit 0, `{"step":"PASS"}`, fresh
  Word/PDF downloads parsed (`3c0a49c2…`, `09b6706d…`), 375 px no overflow,
  logout 204.
- RC2 P1s, RC13 family (19 tests), RC15 family (3 tests) and the
  non-snapshot ghost-ref protection independently reproduced.
- File-review: **771 rows / 772 tracked files** (only the ledger itself
  excluded); 0 duplicate/missing/stale rows, 0 SHA-1 or size mismatches.
- Secrets/enterprise-data scan clean; version `3.0.0`; README/usage/install/
  backup/restore/rollback present.
- `origin/main` divergence audited: the handoff document that claims five
  delivery defects in the old `8513b784` branch predates this worktree; all
  five fixes are independently confirmed in the current tree
  (`workspaces.py` Windows DACL helper, opencode `.cmd` resolution, agy
  `error`/`denied` classification, run-scoped integrity veto + BOM parsing,
  `judge_packet.py`/`runner.py` UTF-8). The branch already contains
  `origin/main`'s commits as ancestors; the release merge will be a
  fast-forward with no runtime diff.

Verdict line in the report: `FINAL VERDICT: GO`.

### Release identity

- Stable tag: `v3.0.0` (annotated tag object `4e724ad…`, commit
  `dcbb65d…`); `main` fast-forwarded from `origin/main` `c745f70` to
  `dcbb65d` with no runtime diff from `1f77ea4`.
- GitHub Release:
  https://github.com/hg199074jin/universal-agent-arena/releases/tag/v3.0.0
- Source tarball SHA-256:
  `c977f17ec6fa59f7b14563ba56efc34cfa2d401be33715c7bc2758fc3fb15796`.
- The local pre-release `main` commit `fa0005d` (same patch-id as the branch's
  `a393ec9`) is preserved on local branch `backup/local-main-fa0005d`; it is
  not part of the released history because its content was already applied.
- Release notes: `RELEASE_NOTES.md`.

### P2 backlog (non-blocking, recorded)

1. Raw-vs-final support counts are not labeled consistently in summaries
   (36 raw supported vs 30 delivered; 17 raw vs 16 final). No false fact is
   delivered.
2. The dedicated `test_release_closure_rc13.py` runs in the full suite but is
   not in a focused G01/G05/G08 gate log.
3. File-review metadata gaps for 21 product-runtime rows (front-end/static
   files use suite/browser evidence; some `risk_review` fields are null).
4. G11 final-SHA scoping: Standard/Build/manual Deep/browser ran on parent
   `2ebfdd7e`; only Skill Deep ran on `1f77ea4`. The RC15 diff is confined to
   Deep evidence/finalize, which the final Skill run exercises. Recorded in
   release notes.
5. Skill final-report wording says it did not read `manifest.json`; it did
   read the allowed `input-manifest.json` and listed the run root (metadata
   only) once before reveal. No identity content/mapping was read.
6. Release actions (main merge, tag, GitHub Release, release notes) were
   pending at review time; they are post-GO actions.
7. `budget_ledger.tokens: 0` is an internal counter; `usage.jsonl` correctly
   records token/cost as unknown, never 0.
8. Withdrawal authority is not separately adjudicated; the correction
   rationale and review log remain the human control. No suppression was
   found in this acceptance.
9. Residual host-path/evidence hygiene: three hash-bound Build JSONs retain a
   generic OS temp clone path by design; documented in `SANITIZATION.md`.
10. Status text lag (now fixed by this section and the GO ledger update).

Known environment limits remain: Windows V3 **not certified**, human
golden-set/real-model quality **not evaluated**, proprietary MS Office/WPS
rendering **not certified**.
