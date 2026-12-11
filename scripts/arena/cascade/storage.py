"""Thread- and process-safe locked storage, idempotent writes, and crash reconciliation."""
from __future__ import annotations

import hashlib
import json
import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .models import AttemptRecord, CascadeStatus, FailureType, HandoffPacket


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def snapshot_tree_hashes(root: Path, ignore_dirs: tuple[str, ...] = (".cascade", ".git", "__pycache__")) -> dict[str, str]:
    if not root.exists():
        return {}
    out: dict[str, str] = {}
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(root).as_posix()
        parts = rel.split("/")
        if any(seg in ignore_dirs for seg in parts):
            continue
        if p.name == "opencode.json":
            continue
        out[rel] = sha256_file(p)
    return out


class LockTimeoutError(RuntimeError):
    pass


class CascadeStore:
    """Atomic state.json + append-only ledger.jsonl with exclusive lock & reconciliation."""

    def __init__(self, state_dir: Path | str, lock_timeout_s: float = 10.0) -> None:
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.state_path = self.state_dir / "state.json"
        self.ledger_path = self.state_dir / "ledger.jsonl"
        self.idempotency_path = self.state_dir / "idempotency.json"
        self.lock_path = self.state_dir / ".cascade.lock"
        self.lock_timeout_s = lock_timeout_s

    @staticmethod
    def _is_pid_alive(pid: int) -> bool:
        if pid <= 0 or os.name == "nt":
            return True
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True

    @contextmanager
    def locked(self) -> Iterator[None]:
        deadline = time.monotonic() + self.lock_timeout_s
        acquired = False
        token = f"{os.getpid()}:{time.monotonic_ns()}"
        while time.monotonic() < deadline:
            try:
                fd = os.open(str(self.lock_path), os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
                try:
                    os.write(fd, token.encode("ascii"))
                finally:
                    os.close(fd)
                acquired = True
                break
            except (FileExistsError, PermissionError):
                # On Windows NTFS, unlink() can leave a file briefly in delete-pending state,
                # causing O_CREAT|O_EXCL to raise PermissionError(13) instead of FileExistsError.
                # Recover stale lock when older than 60s or POSIX owner PID is confirmed dead.
                try:
                    if self.lock_path.exists():
                        age_stale = (time.time() - self.lock_path.stat().st_mtime) > 60.0
                        pid_dead = False
                        if os.name != "nt":
                            try:
                                raw = self.lock_path.read_text(encoding="ascii", errors="ignore").strip()
                                owner_pid = int(raw.split(":", 1)[0]) if raw else 0
                                if owner_pid > 0 and not self._is_pid_alive(owner_pid):
                                    pid_dead = True
                            except (ValueError, OSError):
                                pass
                        if age_stale or pid_dead:
                            self.lock_path.unlink(missing_ok=True)
                            continue
                except OSError:
                    pass
                time.sleep(0.01)
        if not acquired:
            raise LockTimeoutError(f"Could not acquire cascade lock within {self.lock_timeout_s}s: {self.lock_path}")
        try:
            yield
        finally:
            try:
                if self.lock_path.exists():
                    current = self.lock_path.read_text(encoding="ascii", errors="ignore").strip()
                    if current == token:
                        self.lock_path.unlink(missing_ok=True)
            except OSError:
                pass

    def _atomic_write_json(self, path: Path, payload: dict[str, Any]) -> None:
        tmp = path.with_name(f"{path.name}.{os.getpid()}.{time.monotonic_ns()}.tmp")
        with tmp.open("w", encoding="utf-8") as f:
            f.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)

    def read_ledger(self) -> list[dict[str, Any]]:
        if not self.ledger_path.exists():
            return []
        rows: list[dict[str, Any]] = []
        for raw in self.ledger_path.read_text(encoding="utf-8", errors="replace").splitlines():
            s = raw.strip()
            if not s:
                continue
            try:
                obj = json.loads(s)
                if isinstance(obj, dict):
                    rows.append(obj)
            except json.JSONDecodeError:
                # Ignore trailing partial line after crash
                continue
        return rows

    def append_ledger(self, record: AttemptRecord) -> None:
        with self.locked():
            with self.ledger_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record.to_dict(), ensure_ascii=False) + "\n")
                f.flush()
                os.fsync(f.fileno())

    def save_state(self, state: dict[str, Any]) -> None:
        with self.locked():
            self._atomic_write_json(self.state_path, state)

    def load_state(self) -> dict[str, Any] | None:
        with self.locked():
            if not self.state_path.exists():
                return None
            try:
                data = json.loads(self.state_path.read_text(encoding="utf-8"))
                return data if isinstance(data, dict) else None
            except (json.JSONDecodeError, OSError):
                return None


def reconcile_state_and_ledger(
    state_dir: Path | str,
    workspace_dir: Path | str | None = None,
    expected_task_spec_hash: str | None = None,
    allowed_tiers: tuple[str, ...] = ("C0", "C1", "C2", "C3"),
    tiers: dict[str, list[Any]] | None = None,
) -> tuple[dict[str, Any] | None, list[str]]:
    """Reconcile state.json against append-only ledger.jsonl after crash or partial write.

    Also verifies integrity of task spec hash and previously verified artifacts on resume.
    Returns (reconciled_state_or_None, diagnostic_notes).
    """
    store = CascadeStore(state_dir)
    notes: list[str] = []
    with store.locked():
        ledger = store.read_ledger()
        state: dict[str, Any] | None = None
        state_corrupt = False
        if store.state_path.exists():
            try:
                parsed = json.loads(store.state_path.read_text(encoding="utf-8"))
                if isinstance(parsed, dict):
                    state = parsed
                else:
                    state_corrupt = True
            except (json.JSONDecodeError, OSError):
                state_corrupt = True

        if not ledger and state is None:
            return None, notes

        # Check task specification hash tampering before trusting resumed state
        if expected_task_spec_hash and state and state.get("task_spec_hash") and state.get("task_spec_hash") != expected_task_spec_hash:
            state["tamper_detected"] = "task_spec_mismatch_on_resume"
            notes.append(state["tamper_detected"])
            return state, notes

        # If ledger has more attempts than state.json or state.json is missing/corrupt, rebuild from ledger!
        state_attempts = int((state or {}).get("attempt_seq") or 0)
        if state is None or state_corrupt or len(ledger) > state_attempts:
            notes.append(
                f"reconciled_from_ledger: state_corrupt={state_corrupt} state_attempts={state_attempts} ledger_count={len(ledger)}"
            )
            if not ledger:
                return None, notes
            last = ledger[-1]
            spent_by_unit: dict[str, float] = {}
            spent_tokens_total = 0
            failed_families: set[str] = set()
            failed_models: set[str] = set()
            artifact_hashes: dict[str, str] = dict((state or {}).get("verified_hashes") or {})
            last_tier_seen = ""
            last_verified_count = 0
            no_progress_cross_tier_streak = 0
            for r in ledger:
                cq = r.get("cost_or_quota") or {}
                unit = str(cq.get("provider_unit") or "unknown")
                spent_by_unit[unit] = round(spent_by_unit.get(unit, 0.0) + float(cq.get("cost_units") or 0.0), 6)
                usage = r.get("usage") or {}
                spent_tokens_total += int(usage.get("total_tokens") or 0)
                if r.get("failure_type") == FailureType.QUALITY_FAIL.value:
                    if r.get("base_model_family"):
                        failed_families.add(str(r["base_model_family"]))
                    if r.get("model"):
                        failed_models.add(str(r["model"]))
                tr = r.get("test_results")
                if isinstance(tr, dict) and isinstance(tr.get("artifact_hashes"), dict):
                    artifact_hashes.update(tr["artifact_hashes"])
                rtier = str(r.get("tier") or "")
                v_cnt = len(r.get("completed_work") or [])
                if last_tier_seen and rtier != last_tier_seen:
                    if v_cnt <= last_verified_count and r.get("status") != CascadeStatus.PASS.value:
                        no_progress_cross_tier_streak += 1
                    else:
                        no_progress_cross_tier_streak = 0
                last_tier_seen = rtier
                last_verified_count = max(last_verified_count, v_cnt)

            rebuilt_spent = sum(spent_by_unit.values()) if len(spent_by_unit) <= 1 else 0.0
            rebuilt_handoff = HandoffPacket(
                verified_artifacts=list((state or {}).get("handoff", {}).get("verified_artifacts") or []),
                unverified_artifacts=list((state or {}).get("handoff", {}).get("unverified_artifacts") or []),
                remaining_work=list(last.get("remaining_work") or []),
                artifact_hashes=artifact_hashes,
                prior_test_results=dict(last.get("test_results") or {}),
                last_failure_type=str(last.get("failure_type") or ""),
                last_failure_reason=str(last.get("failure_reason") or ""),
            ).to_dict()

            tiers_order = [t for t in allowed_tiers if (not tiers or t in tiers)] or ["C0", "C1", "C2", "C3"]
            last_tier = str(last.get("tier") or tiers_order[0])
            tier_idx = tiers_order.index(last_tier) if last_tier in tiers_order else 0
            cand_idx = 0
            if tiers and last_tier in tiers:
                model_ids = [getattr(c, "model_id", "") for c in tiers[last_tier]]
                if last.get("model") in model_ids:
                    cand_idx = model_ids.index(last.get("model"))
            next_step = str(last.get("next_step") or "")
            if next_step.startswith("SAME_TIER_NEXT"):
                cand_idx += 1
            elif next_step.startswith("ESCALATE_NEXT") or (
                not next_step and last.get("status") in (CascadeStatus.ESCALATE.value, CascadeStatus.PARTIAL.value)
            ):
                tier_idx = min(len(tiers_order) - 1, tier_idx + 1)
                cand_idx = 0
            elif last.get("status") in (CascadeStatus.ESCALATE.value, CascadeStatus.PARTIAL.value):
                tier_idx = min(len(tiers_order) - 1, tier_idx + 1)
                cand_idx = 0

            state = {
                "task_id": last.get("task_id"),
                "task_spec_hash": expected_task_spec_hash or (state or {}).get("task_spec_hash") or "",
                "status": last.get("status"),
                "failure_type": last.get("failure_type") or "",
                "tier_idx": tier_idx,
                "cand_idx": cand_idx,
                "attempt_seq": len(ledger),
                "final_model": last.get("model") or "",
                "spent_budget": round(rebuilt_spent, 6),
                "spent_by_unit": spent_by_unit,
                "spent_tokens_total": spent_tokens_total,
                "handoff": rebuilt_handoff,
                "verified_hashes": artifact_hashes,
                "failed_families": sorted(failed_families),
                "failed_models": sorted(failed_models),
                "last_tier_seen": last_tier_seen,
                "last_verified_count": last_verified_count,
                "no_progress_cross_tier_streak": no_progress_cross_tier_streak,
                "reconciled_from_ledger": True,
            }
            store._atomic_write_json(store.state_path, state)

        # Check verified artifact tamper detection on resume
        if workspace_dir is not None and state is not None:
            ws = Path(workspace_dir)
            verified_hashes = dict(state.get("verified_hashes") or {})
            for rel, expected_sha in verified_hashes.items():
                p = ws / rel
                if not p.exists():
                    state["tamper_detected"] = f"missing_verified_artifact:{rel}"
                    notes.append(state["tamper_detected"])
                    break
                actual_sha = sha256_file(p)
                if actual_sha != expected_sha:
                    state["tamper_detected"] = f"hash_mismatch:{rel}:{expected_sha}!={actual_sha}"
                    notes.append(state["tamper_detected"])
                    break

        return state, notes


def idempotent_write_once(
    state_dir: Path | str,
    step_key: str,
    target_path: Path | str,
    content: str,
) -> tuple[bool, str]:
    """Write target_path at most once per step_key unless file is missing.

    Returns (did_write, sha256_hex).
    """
    store = CascadeStore(state_dir)
    target = Path(target_path)
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    with store.locked():
        receipts: dict[str, Any] = {}
        if store.idempotency_path.exists():
            try:
                receipts = json.loads(store.idempotency_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                receipts = {}
        prev = receipts.get(step_key)
        if prev and prev.get("sha256") == digest and target.exists():
            return False, digest
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(f"{target.name}.{os.getpid()}.{time.monotonic_ns()}.tmp")
        with tmp.open("w", encoding="utf-8") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, target)
        receipts[step_key] = {"sha256": digest, "target": str(target)}
        store._atomic_write_json(store.idempotency_path, receipts)
        return True, digest
