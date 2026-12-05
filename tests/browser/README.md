# Browser acceptance (S25 / V10)

Repository-local Playwright test that drives the seven Web pages against a real
HTTP server. It is an **acceptance test**, not a replacement for the Python
suite: the Python suite proves the backend units, this proves an operator can
actually perform the workbench chain in a browser.

## What it does

1. `fixture.py prepare` creates an isolated temporary root with synthetic source
   files (the phase-R ledger, contracts, payments, approval note), a valid
   `config/agents.local.json`, registered input/config handles, a `pack.yaml`
   payload, synthetic golden cases + mappings/evaluations for history, and the
   `tests/fixtures/fake-cli/fake_ledger_agent.py` worker.
2. `fixture.py serve` starts the real `arena.web.app` server on a random loopback
   port and prints a one-time session cookie. No fixed port, no global state.
3. `run_workbench.mjs` drives a real Chromium:
   - Pack: local file -> preview (manifest/permissions/hash) -> confirm -> row
     `已校验` -> `创建任务` handoff.
   - Task: plan preview (real `plan_hash`), select input/config handles, start a
     real run with the imported pack.
   - Worker: deterministic fake worker reads `input/ledger.csv`, derives real
     anchor ids, emits `A:F-1`; the manifest, persisted plan and workspace
     `pack/RUBRIC.md` all carry the preview pack hash.
   - Freeze: the legal CLI `arena freeze` runs on the generated packet; the
     fixture then materialises the frozen `ClaimSnapshot`.
   - Review: verdict + anonymous candidate cards render.
   - Evidence: click claim -> real `ledger.csv` row context P001/P002 (5000.00)
     -> L1–L4 -> record an `accept` decision through the page; reload keeps it;
     leaving the page closes the SSE stream (no further `/events` requests).
   - Delivery: preview -> execute READY v1 -> execute v2 -> v1 SUPERSEDED ->
     numeric version selection -> export Word/PDF -> browser download. The
     downloaded bytes are hash-checked against the export record and parsed
     with `pandoc` / `pdftotext` (P001, P002, 5000.00). Selecting v1 for export
     is refused with `EXPORT_REFUSED ... superseded`.
   - Agent: requested `browser-test-model/high`, effective source `repo_local`,
     observed `cli_envelope_not_exposed`, status `仅配置，未观测`; command path
     never appears.
   - History: production and track cohorts are separate (TP 1 vs TP 2, distinct
     denominators); a `样本` row expands to its `hist-*` provenance.
   - Narrow 375px evidence page: no horizontal overflow; Tab leaves `BODY`.
   - Unauthorized/no-cookie run read is rejected; a cookie from a second
     instance cannot read this run; logout invalidates the session and the page
     shows `会话已失效`.
4. `finally` kills the server, closes the browser, and `fixture.py cleanup`
   removes the root (workspaces are read-only; cleanup chmods before removal).
   Set `ARENA_BROWSER_KEEP=1` to keep the root for inspection.

## Run

Prerequisites (verified on macOS arm64):

- Node 24.19.0 (`node --version`)
- `npm ci` in this directory (Playwright 1.65.1 is pinned in `package-lock.json`;
  `npm ci --offline` works when the tarballs are in the local npm cache)
- A Chromium build. Playwright 1.65.1 normally downloads Chromium revision 1255
  via `npx playwright install chromium`. This machine already had revision 1243
  (`chromium_headless_shell-1243`, Chromium 153.0.8010.12), so the script uses
  `ARENA_CHROMIUM_EXECUTABLE` or auto-detects
  `~/Library/Caches/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-mac-arm64/chrome-headless-shell`.
  Set `ARENA_CHROMIUM_EXECUTABLE=/path/to/chrome-headless-shell` to choose one.
- `pandoc` and `pdftotext` on PATH for the export-content assertions
  (`PANDOC` / `PDFTOTEXT` env vars override the command).

Exact commands used for the recorded run:

```sh
cd tests/browser
npm ci --offline            # or npm ci with network
node run_workbench.mjs      # optional: ARENA_BROWSER_KEEP=1
echo $?                     # 0
```

The script prints one JSON object per step and a final
`{"step":"PASS",...}`; any assertion failure prints
`{"step":"FAIL","message":...,"stack":...}` and exits 1.

## Recorded run (2026-12-05)

```
node run_workbench.mjs
{"step":"pack-imported","previewHash":"eb8f1cc7209c92da52924e10322a2a0ece1fd22bf9d2817ec598dfd264924fcc","manifestRows":3}
{"step":"run-created","runId":"20261205-084108-f994b663"}
{"step":"worker-run","state":"AWAITING_JUDGE","manifestPackHash":"eb8f1cc7...","rubricFiles":1}
{"step":"frozen","snapshot_sha256":"ac0297f3077a40b442eb6d1bb7076b855dbdc86a5d359175607fa1ecfd009b78","claims":["A:F-1"]}
{"step":"export-parsed","wordSha":"af61e9132d5adc4383a718f0ff4d87554f90dca1638c99e8d1256b4bbde2f7a0","pdfSha":"8693c5502570ad7f96bdb7c43584cc625b754ff57bd01cce88a74301e9b99506"}
{"step":"history","cards":"production ... TP 1 ... Run 2 ... / track ... TP 2 ..."}
{"step":"narrow","overflow":false}
{"step":"logout","status":204}
{"step":"PASS",...}
exit 0
```

Screenshots (sanitized, generated by the run):
`01-task.png`, `02-packs.png`, `03-review.png`, `04-evidence.png`,
`05-delivery.png`, `06-agents.png`, `07-history.png`, `08-evidence-narrow.png`
under `docs/validation/phase-r-followup/browser-v10/`.

## Boundaries

- All data is synthetic; this does not prove a real model's capability, a real
  enterprise document, or real Office application rendering. PDF remains a
  text-layer PDF (not a visual-fidelity claim); Word/Excel are minimal valid
  packages.
- The browser binary is an external prerequisite (same as Playwright itself);
  the repo pins the npm dependency and records the exact revision used.
- The test uses loopback only, a one-time session, random ports, and removes its
  root; it never reads real `runs/`, cookies, credentials, or enterprise data.
- History uses synthetic golden cases/mappings explicitly marked
  `synthetic: true`; the numbers demonstrate the UI/aggregation path, not model
  quality.
