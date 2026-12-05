# V3.0.0 release checklist (G01–G12)

Final SHA: PENDING. Mac-first claim only; Windows is **not certified**.
Every row requires the exact command, exit code, authoritative artifact/event
reference and an independent-consumer check. Test counts alone are not evidence.

| Gate | Required proof | Command / evidence | Result |
|---|---|---|---|
| G01 | pending intent=0 resend; two-process once; recovery keeps 11; deadline; worker role/API events | `tests/unit/runtime/test_release_closure_rc01_rc02.py`, `test_followup_s10_cross_process_budget.py`, `test_followup_s11_external_tickets.py`, `test_followup_s11_worker_budget.py` | PENDING |
| G02 | concurrent stale seq/version, tampered hash, crash/torn tail, old/replay refusal, real recovery | RC03 event/lifecycle/claims/baseline/delivery suites + `test_doctor_recovery.py` | PENDING |
| G03 | modified/escaped/unauthorized plan → 0 target changes; real add/modify/delete, preimage, CLI-only, independent acceptance | RC04 + `test_build_apply.py`, `test_build_run.py`, `test_build_postrun.py`, `test_winner_binding.py` | PENDING |
| G04 | full authz matrix (no auth/expired/empty scoped/cross-run/unrevealed), legitimate paths still work | `tests/security/*`, `test_web_*`, browser script | PENDING |
| G05 | XLSX/PDF/DOCX/CSV/MD/Build originals; pre-parse limits; encrypted/corrupt honest; real sheet/cell and PDF page | `test_release_closure_rc06.py`, evidence suites, `test_s26_full_chain.py`, `test_s27_office_bundle.py` | PENDING |
| G06 | verbatim-but-wrong claim rejected; 5000/165 recomputation; retraction no revival; minority correct; Office/PDF parsed | RC07 + S26 + S27 | PENDING |
| G07 | non-financial baseline; normal/no-finding/institution/contract/code/Build all produce content baseline; only missing input blocks | RC08 + baseline/standard suites | PENDING |
| G08 | all six strategies real plans; four-worker Debate within 11+1; missing required role cannot freeze; Team/Hybrid/Quick measured; Skill same entry | RC09 + six-strategy E2E + deep flow + browser/Skill evidence | PENDING |
| G09 | full composite key; no/empty oracle; unknown/incomplete; zero findings; raw/final split; native three arms recomputable; no real-quality overclaim | RC10 + V7 comparison + evaluation-unit/profile tests | PENDING |
| G10 | mappings/evaluations restore complete and hash-equal; corruption/divergence/interruption refused; clean install→upgrade→rollback; old version read-only | RC11 + backup tests + `test_install_rollback.py` | PENDING |
| G11 | Mac authorized real model: Document Standard, four-Agent Deep, Build with safe apply, natural-language Skill, seven-page real browser, Word/Excel/PDF; no real data/secret leak | real probe run(s) + browser artifacts + Office parse | PENDING |
| G12 | whole-repo ledger, original 50+28+12 gates, full unit/integration/e2e, compile, independent reviewer 0 P0/P1, version/README/install/limits/rollback | `file-review.jsonl`, full suite log, review report | PENDING |

## Environment matrix

| Environment | Status | Evidence / limitation |
|---|---|---|
| macOS real | PENDING | Mac mini host; real-model probe required for G11 |
| Windows real | NOT CERTIFIED | No Windows execution; all-platform claims forbidden |
| Human oracle / real model quality | NOT EVALUATED | No real human golden set; synthetic oracle only |
| Proprietary MS Office rendering | NOT CERTIFIED | DOCX/XLSX/PDF are real files and parsed; vendor app rendering unverified |

## Release actions (only after GO)

- [ ] final SHA frozen and re-tested after every runtime change
- [ ] tag `v3.0.0` unique, no force push
- [ ] merge to `main` only with 0 open P0/P1 and no conflict
- [ ] GitHub Release with install/usage/limits/rollback and source archive SHA256
- [ ] no run/private config/credential/enterprise data in the release package
