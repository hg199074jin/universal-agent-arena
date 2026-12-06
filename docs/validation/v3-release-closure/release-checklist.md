# V3.0.0 release checklist (G01–G12)

Final code SHA: `1f77ea4f57bbabe2bcd5c6df5df6bb30dee706d2` (RC15
surviving/verifiable claim batches; parents RC14b `2ebfdd7e`, baseline RC2
product `99645ac1`); verdict: **GO** — independent final review 0 P0/P1
(2026-12-06), report
[`round2-independent-review-RC15.md`](round2-independent-review-RC15.md).
Mac-first claim only; Windows is **not certified**.
Every row requires the exact command, exit code, authoritative artifact/event
reference and an independent-consumer check. Test counts alone are not evidence.
Per-gate commands and exit codes are in `logs/round2-rc15d-*.log`,
`logs/round2-rc14b-*.log` and `round2-rc13.md`.

| Gate | Required proof | Command / evidence | Result |
|---|---|---|---|
| G01 | pending intent=0 resend; two-process once; recovery keeps 11; deadline; worker role/API events | `tests/unit/runtime/test_release_closure_rc01_rc02.py`, `test_followup_s10_cross_process_budget.py`, `test_followup_s11_external_tickets.py`, `test_followup_s11_worker_budget.py` | PASS — 22 focused tests (`round2-rc15d-g01.log`) |
| G02 | concurrent stale seq/version, tampered hash, crash/torn tail, old/replay refusal, real recovery | RC03 event/lifecycle/claims/baseline/delivery suites + `test_doctor_recovery.py` | PASS — 26 focused tests (`round2-rc15d-g02.log`) |
| G03 | modified/escaped/unauthorized plan → 0 target changes; real add/modify/delete, preimage, CLI-only, independent acceptance | RC04 + `test_build_apply.py`, `test_build_run.py`, `test_build_postrun.py`, `test_winner_binding.py` | PASS — 47 focused tests (`round2-rc15d-g03.log`) + real Build apply (§4.1) |
| G04 | full authz matrix (no auth/expired/empty scoped/cross-run/unrevealed), legitimate paths still work | `tests/security/*`, `test_web_*`, browser script | PASS — 89 focused + full security (`round2-rc15d-g04.log`) |
| G05 | XLSX/PDF/DOCX/CSV/MD/Build originals; pre-parse limits; encrypted/corrupt honest; real sheet/cell and PDF page | `test_release_closure_rc06.py`, evidence suites, `test_s26_full_chain.py`, `test_s27_office_bundle.py` | PASS — S26/S27 incl. real Office/PDF parse/render; stat-before-read caps and CSV streaming proven (`round2-rc15d-g05.log`) |
| G06 | verbatim-but-wrong claim rejected; 5000/165 recomputation; retraction no revival; minority correct; Office/PDF parsed | RC07 + RC14 + RC15 + S26 + S27 | PASS — RC14 scopes duplicate/total rules; RC15 excludes withdrawn claims from the Deep evidence batch and keeps snapshot-ref finalize authority; real Standard B:F02/B:F03 supported and delivered; wrong/repeated claims still rejected (`round2-rc15d-g06.log`) |
| G07 | non-financial baseline; normal/no-finding/institution/contract/code/Build all produce content baseline; only missing input blocks | RC08 + baseline/standard suites | PASS — (`round2-rc15d-g07.log`) |
| G08 | all six strategies real plans; four-worker Debate within 11+1; missing required role cannot freeze; Team/Hybrid/Quick measured; Skill same entry | RC09 + six-strategy E2E + real Deep + Skill | PASS — automated plan/E2E + real Deep 11/12 (§4.3) + natural-language Skill (§4.4) |
| G09 | full composite key; no/empty oracle; unknown/incomplete; zero findings; raw/final split; native three arms recomputable; no real-quality overclaim | RC10 + V7 comparison + evaluation-unit/profile tests | PASS — (`round2-rc15d-g09.log`) |
| G10 | mappings/evaluations restore complete and hash-equal; corruption/divergence/interruption refused; clean install→upgrade→rollback; old version read-only | RC11 + backup tests + `test_install_rollback.py` | PASS — incl. 3 install/rollback tests (`round2-rc15d-g10.log`, `round2-rc14b-install.log`) |
| G11 | Mac authorized real model: Document Standard, four-Agent Deep, Build with safe apply, natural-language Skill, seven-page real browser, Word/Excel/PDF; no real data/secret leak | real probe run(s) + browser artifacts + Office parse | **PASS (recorded limitations)** — Standard/Build/manual Deep/browser PASS on parent `2ebfdd7e` (§4.1–§4.3), natural-language Skill PASS on final SHA (§4.4: 4/4 eligible, 22/22 claims, freeze/reveal, `blind_compromised=false`); RC15 touches only Deep evidence paths. Skill run created no formal delivery because operator claim decisions were intentionally not fabricated; Standard/Deep prove the Office chain. No enterprise data, credential or global model config used. |
| G12 | whole-repo ledger, original 50+28+12 gates, full unit/integration/e2e, compile, independent reviewer 0 P0/P1, version/README/install/limits/rollback | `file-review.jsonl`, full suite log, review report | **PASS** — 1133 tests OK (skip 1 Windows ACL), compile 0, G01–G10 418 focused tests PASS, independent browser rerun PASS, `file-review.jsonl` 771/772 exact, independent final review **GO 0 P0/P1** ([report](round2-independent-review-RC15.md)); version `3.0.0` and README/usage/install/backup/restore/rollback present |

## Environment matrix

| Environment | Status | Evidence / limitation |
|---|---|---|
| macOS real | PASS (recorded limitations) | Standard, Build and manual four-agent Deep PASS on parent `2ebfdd7e`; the RC15 diff touches only Deep evidence filtering/finalize, and the natural-language Skill Deep run on final `1f77ea4` PASSes 22/22 with freeze/reveal; browser/Word/Excel/PDF PASS. Limits: Skill delivery export awaited operator decisions, CLI model identity/token cost mostly unknown, baseline observability gap (`round2-rc15d-skill3-summary.json`, `round2-rc13.md` §4.4) |
| Windows real | NOT CERTIFIED | No Windows execution; all-platform claims forbidden |
| Human oracle / real model quality | NOT EVALUATED | No real human golden set; synthetic oracle only; no real-model accuracy claim |
| Proprietary MS Office rendering | NOT CERTIFIED | DOCX/XLSX/PDF are real files and parsed; vendor app rendering unverified |

## Release actions (GO recorded 2026-12-06; executed)

- [x] final SHA frozen and re-tested after every runtime change
- [x] tag `v3.0.0` unique, no force push
- [x] merge to `main` only with 0 open P0/P1 and no conflict
- [x] GitHub Release with install/usage/limits/rollback and source archive SHA256
- [x] no run/private config/credential/enterprise data in the release package

Release identity:

| Item | Value |
|---|---|
| Stable tag | `v3.0.0` (annotated tag object `4e724ad…`, commit `dcbb65d…`) |
| `main` at release | `dcbb65d179381519d6663cd1aab504da48bc4dd0` |
| Runtime code SHA | `1f77ea4f57bbabe2bcd5c6df5df6bb30dee706d2` |
| GitHub Release | https://github.com/hg199074jin/universal-agent-arena/releases/tag/v3.0.0 |
| Source tarball SHA-256 | `c977f17ec6fa59f7b14563ba56efc34cfa2d401be33715c7bc2758fc3fb15796` |

The release merge was a fast-forward from `origin/main` (`c745f70`) to
`dcbb65d`; a later duplicate local `main` commit (`fa0005d`, same patch-id as
the branch's `a393ec9`) is preserved on local branch
`backup/local-main-fa0005d` and is not part of the released history. No
runtime file differs between `1f77ea4` and the release commit.
