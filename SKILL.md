---
name: universal-agent-arena
description: Use when the user asks to start an agent arena, have multiple configured CLI agents independently complete the same task, compare results, perform anonymous evidence review, or deliver a Document/Build race. Trigger on 启动赛马, 多 Agent 分析, 同一需求独立开发, agent arena, multi-CLI comparison, or blind judge.
---

# Universal Agent Arena

This repository root is the complete installable Skill package. It contains the
runner and contracts under `scripts/` and `schemas/`, built-in Task Packs under
`packs/`, and the canonical operating instructions under
`skills/universal-agent-arena/SKILL.md`.

## Paths and authority

- `ARENA_CODE_ROOT` is the directory containing this `SKILL.md`,
  `scripts/arena.py`, `schemas/`, and `packs/`. Resolve it from this file's
  location (the installed full package or Git checkout root), not from the
  caller's current working directory.
- `ARENA_DATA_ROOT` is a separate, user-chosen private writable directory passed
  to the runner as `--root <ARENA_DATA_ROOT>`. Keep `runs/`, catalog/index
  files, backups, Web handles, and any local `config/agents.local.json` there.
  Never write runs, configuration, credentials, logs, or other mutable state
  inside `ARENA_CODE_ROOT`: CC Switch may replace that directory on update.
  Resolve both roots to real paths (including symlink/Junction targets);
  `ARENA_DATA_ROOT` must not equal or lie inside `ARENA_CODE_ROOT`.
- Resolve the data root explicitly from the user/Host's project settings or
  instructions. If the code root or data root cannot be confirmed, stop and ask
  the user for the explicit path; do not guess or silently fall back to an old
  global runner.
- Do not run `git pull`, automatic downloads, or updates while handling an
  ordinary Skill request.

## Update and migration safety

- Before any update, migration, uninstall, or rollback, confirm there is no
  active Arena worker/run and keep a verified backup of state. If a legacy
  installation stores config/runs/logs inside the directory that will be
  replaced or removed, copy/migrate that state outside and verify it first;
  never rely on the automatic backup alone. After the change, verify
  `--version` and run read-only `doctor` against the same external data root.
- A root-level Host entry is loadable only when the selected checkout/tag
  actually contains this root `SKILL.md`. Rolling back to a legacy tag that
  lacks it requires restoring the Host entry to that checkout's nested
  `skills/universal-agent-arena/SKILL.md` and checking runner/data compatibility.

## Canonical instructions

Before executing an arena workflow, read and follow the canonical Skill at:

`<ARENA_CODE_ROOT>/skills/universal-agent-arena/SKILL.md`

Use its references under `<ARENA_CODE_ROOT>/skills/universal-agent-arena/references/`.
That nested file is the single source of business workflow instructions; this
root file only establishes the full-package distribution and the code/data path
contract.

## Lightweight checks

- Version: `python <ARENA_CODE_ROOT>/scripts/arena.py --version` (use `python3`
  on macOS/Linux and `python` on Windows).
- Read-only diagnostics:
  `python <ARENA_CODE_ROOT>/scripts/arena.py doctor --root <ARENA_DATA_ROOT>`.
- After a package update, verify the version and that the existing external data
  root still opens. Never move or delete run history to upgrade code.
