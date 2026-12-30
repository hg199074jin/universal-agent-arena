# Universal Agent Arena v3.1.1

Release date: 2026-12-31
Version: `3.1.1` (`scripts/arena/version.py`)

## Summary

- **Full security & reliability audit remediation (`CR-001`–`CR-030`)**: closed
  the P0 Document `output` symlink/FIFO escape, pre-reveal blind-identity leaks
  (SSE telemetry, `/usage`, `/agents`, Judge prompts, Build baseline), Web
  handle kind-confusion and negative `Content-Length` handling, Codex
  `preflight --repair` TOML table duplication, `events.jsonl` in-place torn-tail
  recovery, `http_api` proxy egress bypass, Task Pack hash/permission/symlink
  checks, path-traversal guards, DAG ticket settlement & concurrency,
  `replay_slot` baseline/cleanup integrity, Build `output/report.md` handling,
  export sanitization for signed amounts/CRLF, bounded streaming DOCX/XLSX ZIP
  loading, approval contradiction precedence, Git submodule/mode tracking,
  non-ASCII `ls-files -z`, Windows env-var case normalization, escalation
  locking/terminal gating, schema alignment, and Judge `system`/`user` prompt
  isolation.
- **Test suite restoration & CI**: restored all main-branch regressions and
  added `.github/workflows/ci.yml` (`compileall` + `unittest discover`, 1,379
  tests green).
- **Open-source licensing**: added the [MIT `LICENSE`](LICENSE).
- **Repository cleanup**: archived heavy historical V3 validation artifacts
  (`docs/validation/`, 354 files / ~10 MB) out of `main`; they remain
  permanently accessible at tags `v3.0.0` and `v3.1.0` (see
  [`docs/validation/README.md`](docs/validation/README.md)).

## v3.1.0 (historical)

Release date: 2026-12
Version: `3.1.0` (`scripts/arena/version.py`)

## What this release is

v3.1.0 packages the runtime as a distributable root Skill (see the repository
`SKILL.md` and `skills/`), adds the Task Pack import/confirm/registry flow
(hard-disabled by default via `ARENA_DISABLE_UNVALIDATED_PACKS`), and hardens
storage, review, delivery and the Web workbench. CLI contract notes:

- `arena start` takes the input at `--input /path/to/clone` for BOTH workspace
  types; for code work pass `--workspace-type Build` (the legacy `--repo`
  start flag no longer exists; `--repo` remains an `arena apply` flag).
- Delivery decisions are `accept/reject/amend/override`
  (`arena decision --decision-type …`).
- The seven-page Web workbench and CLI share the same frozen plan hash; the
  Skill entry drives the same Python API.

## v3.0.0 (historical)

Release date: 2026-12-06
Platform claim: **macOS real, stable** (Mac-first); Windows V3 **not certified**.

## What this release is

Universal Agent Arena is a local, ZCode-driven multi-agent arena: the same
task is given to independent CLI agents, their outputs are frozen and reviewed
anonymously against traceable evidence, and a verified report/delivery is
produced. V3.0.0 adds the event-sourced runtime, six strategies, four-agent
Deep review, ClaimSnapshot/L1–L4 support records, operator-gated delivery,
Build plan approval/apply/verify, the seven-page local Web workbench, backup/
restore/rollback, and the natural-language Skill entry.

## Release identity

| Item | Value |
|---|---|
| Runtime code SHA | `1f77ea4f57bbabe2bcd5c6df5df6bb30dee706d2` |
| Round-2 baseline | `99645ac1990a10a42b1c4e1686dc39b0be9360e2` |
| Round-1 handoff | `8513b7844b87739e0df4bb4df9dc0e5293ff5d71` |
| Version | `3.0.0` (`scripts/arena/version.py`) |
| Independent review | **GO, 0 P0 / 0 P1**, 10 non-blocking P2 |
| Review report | [`docs/validation/v3-release-closure/round2-independent-review-RC15.md`](https://github.com/hg199074jin/universal-agent-arena/blob/v3.0.0/docs/validation/v3-release-closure/round2-independent-review-RC15.md) |
| Release checklist | [`docs/validation/v3-release-closure/release-checklist.md`](https://github.com/hg199074jin/universal-agent-arena/blob/v3.0.0/docs/validation/v3-release-closure/release-checklist.md) |

All commits after the runtime code SHA are documentation/evidence only. The
independent reviewer verified that the final tree has no non-`docs/` change
relative to the reviewed code SHA.

## Verification summary

- Full suite: **1133 tests, OK (skipped=1)**, exit 0. The only skip is the
  Windows-only ACL regression.
- `compileall`: exit 0.
- G01–G10 focused gates: **all PASS**, 418 focused tests, exit 0.
- Seven-page real browser acceptance: exit 0, `{"step":"PASS"}`, fresh Word/PDF
  downloads parsed, 375 px no overflow, logout 204.
- Real Mac acceptance (synthetic inputs, existing authorized local CLI quota,
  local `tad-main` HTTP judge):
  - Build: real apply/verify in an isolated clone, acceptance exit 0, source
    repository untouched.
  - Document Standard: 2/2 eligible, 17/17 claims, 16-claim READY fusion
    delivery, Word/Excel/PDF parsed.
  - Four-agent Deep: 4/4 eligible, 36/36 claims, 5 arbitrations, 30-claim
    READY fusion delivery, Word/Excel/PDF parsed.
  - Natural-language Skill: 4/4 eligible, 22/22 claims, freeze/reveal,
    `blind_compromised=false`, winner D/opencode.
- Whole-repo `file-review.jsonl`: 771 rows for 772 tracked files (the ledger
  itself excluded), 0 SHA-1/size mismatches.
- Secret/enterprise-data scan: clean. Acceptance inputs are synthetic.

## Install (macOS)

```bash
git clone https://github.com/hg199074jin/universal-agent-arena.git
cd universal-agent-arena
git checkout v3.0.0
python3 --version                       # 3.12+
cp config/agents.example.json config/agents.local.json
# Edit agents.local.json: enable authorized local CLIs; for http_api set only
# endpoint_env / api_key_env names, never literal secrets.
python3 scripts/arena.py doctor --root .
python3 scripts/arena.py preflight --config config/agents.local.json
```

Project-local optional parsers (not core dependencies): `openpyxl` for XLSX
structured evidence; `pdftotext`/`pandoc` and Node 24 for PDF/Word export and
the browser acceptance.

## Three minimal examples

Document review:

```bash
python3 scripts/arena.py start --task TASK.md --input ./input \
  --workspace-type Document --strategy review --review-depth Standard \
  --config config/agents.local.json --root .
python3 scripts/arena.py wait <run_id> --timeout 1800 --root .
```

Four-agent Deep race (Skill entry uses the same plan):

```bash
python3 scripts/arena.py start --task TASK.md --input ./input \
  --workspace-type Document --strategy debate --review-depth Deep \
  --config config/agents.local.json --root .
```

Build:

```bash
python3 scripts/arena.py start --task TASK.md --input /path/to/clone \
  --workspace-type Build --strategy direct --review-depth Standard \
  --config config/agents.local.json --root .
# Review the frozen diff, approve the exact plan hash, then apply/verify.
```

Web workbench (loopback only):

```bash
python3 scripts/arena.py web --root .
```

## Backup and rollback

```bash
# Stop writers first; then back up the authoritative streams.
python3 scripts/arena.py backup --backup-dir /path/to/backup --root .
# Restore only from a verified backup.
python3 scripts/arena.py backup --backup-dir /path/to/backup --restore --root .
python3 scripts/arena.py doctor --root .
```

Rollback means switching the code version and restoring a compatible data
copy. Do not delete new event logs, do not reset the user's repository, and do
not silently rewrite runs written by a newer schema. Older code opens newer
runs read-only or refuses with the real error.

## Known limitations / not evaluated

- **Windows real V3: NOT CERTIFIED.** The Windows-only ACL test is the single
  skip. No all-platform claim is made.
- **Human golden set / real-model quality: NOT EVALUATED.** The oracle is
  synthetic; no accuracy claim is made.
- **Proprietary MS Office/WPS rendering: NOT CERTIFIED.** Real DOCX/XLSX/PDF
  files are generated and parsed, but vendor application layout is not
  guaranteed.
- The natural-language Skill run intentionally did not record operator claim
  decisions, so it produced no formal Office delivery. Standard and manual
  Deep runs prove the Word/Excel/PDF delivery chain.
- Standard, Build, manual Deep and browser probes ran on parent `2ebfdd7e`;
  the natural-language Skill Deep ran on final `1f77ea4`. RC15 touches only
  Deep evidence/finalize, which the final Skill run exercises. This is a
  recorded scope limitation, not a hidden PASS.
- CLI model identity and token/cost usage are mostly unknown; they are
  recorded as unknown, never as 0.
- Baseline extraction on the simple Skill input reports `content_status=complete`
  but null evidence/risk counts and a "no contract amount could be read"
  coverage limitation. This is an observability/extraction quality gap; the
  delivered facts were independently verified.
- Deep challenger responses were minimal and raised no counter-challenge in the
  manual run; recorded as model behavior.
- The 10 P2 findings from the independent review are listed in
  `round2-rc13.md` §6 and the review report; none is a P0/P1 or changes a
  delivered fact.

## Security

- Credentials are read only through `endpoint_env` / `api_key_env`; no secret
  is committed.
- The Web server binds to loopback only.
- Runs, private config and local acceptance roots are not part of the release
  package.
- Synthetic acceptance data only; no enterprise data was uploaded or
  published.
