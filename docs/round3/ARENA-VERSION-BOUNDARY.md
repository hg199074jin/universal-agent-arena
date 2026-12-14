# Arena Version Boundary & Convergence Map (`P1-08`)

## 1. Branch Baseline Separation

| Branch / Worktree | Base Commit | Role | Merge Status |
|---|---|---|---|
| `origin/main` | `ddd9177` | Universal Agent Arena v3.0.0 release line | Upstream target (NOT merged) |
| Local `main` | `c745f70` | Windows-verified Arena baseline (`129` unit tests) | Preserved untouched |
| `feat/adaptive-cascade-r2` | `c745f70` (+ R2 `37e6085` + R3 HEAD) | Adaptive Model Cascade V1.0 isolated branch | Active Round 3 branch |

**Decision (`P1-08`)**: Per Round 3 engineering directive, `feat/adaptive-cascade-r2` MUST NOT overwrite or force-merge into `origin/main` (`ddd9177`) in this release cycle, nor absorb Arena v3 historical Windows port work. Both lines remain isolated.

---

## 2. Reused vs New Components on `c745f70` Baseline

### Directly Reused (`c745f70`)
- `scripts/arena/opencode_worker.py`: private ephemeral OpenCode HTTP server launcher & `--model` runner.
- `scripts/arena/process.py`: cross-platform `pid_start_token`, `process_group_exists`, `terminate_process_group`, hardened in R3 with explicit `kernel32` `argtypes`/`restype`, 64-bit `FILETIME` PID-reuse checks, and per-descendant exit verification.
- `scripts/arena.py`: lightweight `cascade` subcommand dispatch added atop existing CLI router.

### Isolated Cascade Package (`scripts/arena/cascade/`, zero filename collision with `ddd9177`)
- `models.py`, `expiry_guard.py`, `budget.py`, `approval.py`, `verifier.py`, `policy.py`, `storage.py`, `executors.py`, `controller.py`, `cli.py`, `run_r3_acceptance.py`.

---

## 3. Overlap / Conflict Surface Against `origin/main` (`ddd9177`)

Comparing `c745f70..origin/main` against `c745f70..feat/adaptive-cascade-r2` shows **only two shared tracked code files**:

1. **`scripts/arena.py`**: Both branches add subcommand routing (`cascade` in R2/R3 vs v3 subcommands in `ddd9177`). Conflict is localized to argument dispatch and trivially resolvable via cherry-pick.
2. **`scripts/arena/process.py`**: Both branches evolved Windows process-tree control independently. Before converging into `main`, our hardened Win32 `ctypes` `.argtypes`/`.restype`, `FILETIME` PID-reuse guard, and descendant exit checks must be reconciled against `origin/main`'s `scripts/arena/process.py` (`git diff c745f70..origin/main -- scripts/arena/process.py`).

All remaining `origin/main` additions (`scripts/arena/runtime/{budget_plan,lease,locks,recovery,state,usage}.py`, `scripts/arena/strategy/*`, `scripts/arena/review/*`, `scripts/arena/verification.py`, `scripts/arena/web/*`) sit outside `scripts/arena/cascade/`.

---

## 4. Planned Future Migration Path (Post-V1.0)

1. Audit & port Windows `tests/unit/test_process.py` and `process.py` fixes onto a fresh worktree off `origin/main` (`ddd9177+`).
2. Move `scripts/arena/cascade/` cleanly onto the updated base (zero file collisions with `scripts/arena/runtime/` or `strategy/`).
3. Evaluate consolidating `cascade/storage.py` locks/leases and `cascade/budget.py` with Arena v3 `runtime/lease.py`, `runtime/locks.py`, `runtime/recovery.py`, and `runtime/budget_plan.py` if Cascade graduates beyond standalone ZCode/CLI scope.
4. Keep `scripts/arena/cascade/` decoupled until Arena v3 Windows test suite runs green end-to-end.
