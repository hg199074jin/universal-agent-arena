"""Thread- and process-safe locked storage, strict ledger reading, workspace boundary guards, and recovery (P1-06 / P0-03)."""
from __future__ import annotations

import hashlib
import json
import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from ..process import pid_start_token, process_group_exists
from .models import AttemptRecord, CascadeStatus, CascadeTask, FailureType, HandoffPacket


class LockTimeoutError(RuntimeError):
    pass


class LedgerCorruptionError(RuntimeError):
    """Raised when ledger.jsonl contains malformed/corrupted lines (never silently ignored)."""


class ConcurrentControllerError(RuntimeError):
    """Raised when two controllers try to drive the same task state directory simultaneously."""


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def resolve_safe_workspace_path(workspace_dir: Path | str, target: str | Path) -> Path | None:
    """Resolve `target` inside `workspace_dir`, returning None on traversal or external symlink escape."""
    if target is None:
        return None
    raw = str(target).strip()
    if not raw:
        return None
    ws = Path(workspace_dir).resolve()
    cand = Path(raw)
    if not cand.is_absolute():
        cand = ws / cand
    try:
        resolved = cand.resolve()
        resolved.relative_to(ws)
    except (OSError, ValueError):
        return None

    # Also walk lexical components inside workspace to detect symlink reparse points pointing outside
    rel_parts = cand.parts if cand.is_absolute() else Path(raw).parts
    if not Path(raw).is_absolute():
        cur = ws
        for part in rel_parts:
            if part in ("", "."):
                continue
            cur = cur / part
            try:
                if cur.is_symlink():
                    cur.resolve().relative_to(ws)
            except (OSError, ValueError):
                return None
    return resolved


def snapshot_tree_hashes(root: Path, ignore_dirs: tuple[str, ...] = (".cascade", ".git", "__pycache__")) -> dict[str, str]:
    if not root.exists():
        return {}
    out: dict[str, str] = {}
    for p in sorted(root.rglob("*")):
        if not p.is_file() and not p.is_symlink():
            continue
        if p.is_symlink():
            if resolve_safe_workspace_path(root, p) is None:
                continue
        rel = p.relative_to(root).as_posix()
        parts = rel.split("/")
        if any(seg in ignore_dirs for seg in parts):
            continue
        if p.name in ("opencode.json", ".cascade_task.md"):
            continue
        if p.is_file():
            out[rel] = sha256_file(p)
    return out


def compute_task_fingerprint(
    task: CascadeTask,
    *,
    verifier_version: str = "",
    config_digest: str = "",
) -> str:
    payload = {
        "task_id": task.task_id,
        "prompt": task.prompt,
        "acceptance_criteria": list(task.acceptance_criteria),
        "requires_tools": bool(task.requires_tools),
        "max_tier": task.max_tier,
        "sensitive_audit": bool(task.sensitive_audit),
        "data_classification": task.data_classification,
        "verifier_version": verifier_version,
        "config_digest": config_digest,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:24]


class CascadeStore:
    """Atomic state.json + append-only ledger.jsonl with exclusive lock, task lease, & strict verification."""

    def __init__(self, state_dir: Path | str, lock_timeout_s: float = 10.0) -> None:
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.state_path = self.state_dir / "state.json"
        self.ledger_path = self.state_dir / "ledger.jsonl"
        self.idempotency_path = self.state_dir / "idempotency.json"
        self.lock_path = self.state_dir / ".cascade.lock"
        self.lease_path = self.state_dir / ".controller.lease"
        self.lock_timeout_s = lock_timeout_s

    @contextmanager
    def locked(self) -> Iterator[None]:
        deadline = time.monotonic() + self.lock_timeout_s
        acquired = False
        while time.monotonic() < deadline:
            try:
                fd = os.open(str(self.lock_path), os.O_CREAT | os.O_EXCL | os.O_RDWR)
                try:
                    os.write(fd, f"{os.getpid()}".encode("ascii"))
                finally:
                    os.close(fd)
                acquired = True
                break
            except (FileExistsError, PermissionError):
                try:
                    if self.lock_path.exists() and (time.time() - self.lock_path.stat().st_mtime) > 60.0:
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
                self.lock_path.unlink(missing_ok=True)
            except OSError:
                pass

    @contextmanager
    def task_lease(self, task_id: str) -> Iterator[None]:
        """Acquire exclusive controller lease for `task_id`; fail immediately if active owner exists."""
        my_pid = os.getpid()
        my_tok = pid_start_token(my_pid)
        lease_payload = json.dumps(
            {"task_id": task_id, "pid": my_pid, "start_token": my_tok, "acquired_at": time.time()},
            ensure_ascii=False,
        )
        acquired = False
        for _ in range(3):
            try:
                fd = os.open(str(self.lease_path), os.O_CREAT | os.O_EXCL | os.O_RDWR)
                try:
                    os.write(fd, lease_payload.encode("utf-8"))
                finally:
                    os.close(fd)
                acquired = True
                break
            except (FileExistsError, PermissionError):
                # Inspect existing lease owner: alive + matching start_token => reject immediately!
                try:
                    existing = json.loads(self.lease_path.read_text(encoding="utf-8"))
                    owner_pid = int(existing.get("pid") or 0)
                    owner_tok = str(existing.get("start_token") or "")
                except Exception:
                    raise ConcurrentControllerError(f"concurrent_controller_active:lease_unreadable:{self.lease_path}")
                if owner_pid == my_pid and (not owner_tok or owner_tok == my_tok):
                    raise ConcurrentControllerError(f"concurrent_controller_active:same_process_reentrant:{owner_pid}")
                if owner_pid > 0 and process_group_exists(owner_pid):
                    cur_tok = pid_start_token(owner_pid)
                    if not owner_tok or not cur_tok or cur_tok == owner_tok:
                        raise ConcurrentControllerError(
                            f"concurrent_controller_active:pid={owner_pid}:task={existing.get('task_id')}"
                        )
                # Stale lease from dead process -> reclaim cleanly
                try:
                    self.lease_path.unlink(missing_ok=True)
                except OSError as exc:
                    raise ConcurrentControllerError(f"concurrent_controller_active:lease_busy:{exc}")
        if not acquired:
            raise ConcurrentControllerError(f"concurrent_controller_active:{self.lease_path}")
        try:
            yield
        finally:
            try:
                cur_data = json.loads(self.lease_path.read_text(encoding="utf-8"))
                if int(cur_data.get("pid") or 0) == my_pid:
                    self.lease_path.unlink(missing_ok=True)
            except Exception:
                pass

    def _atomic_write_json(self, path: Path, payload: dict[str, Any]) -> None:
        tmp = path.with_name(f"{path.name}.{os.getpid()}.{time.monotonic_ns()}.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)

    def read_ledger(self, *, strict: bool = True) -> list[dict[str, Any]]:
        if not self.ledger_path.exists():
            return []
        rows: list[dict[str, Any]] = []
        raw_text = self.ledger_path.read_text(encoding="utf-8", errors="replace")
        for idx, raw in enumerate(raw_text.splitlines(), start=1):
            s = raw.strip()
            if not s:
                continue
            try:
                obj = json.loads(s)
            except json.JSONDecodeError as exc:
                if strict:
                    raise LedgerCorruptionError(f"corrupt_ledger_line:{idx}:{exc.msg}") from exc
                continue
            if not isinstance(obj, dict):
                if strict:
                    raise LedgerCorruptionError(f"non_object_ledger_line:{idx}")
                continue
            rows.append(obj)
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


def _resolve_next_decision_from_record(last: dict[str, Any]) -> dict[str, Any]:
    nd = last.get("next_decision")
    if isinstance(nd, dict) and "tier_idx" in nd and "cand_idx" in nd:
        return dict(nd)
    # Backwards-compatible fallback from next_step/tier when R2 ledger lacks next_decision
    tiers_order = ["C0", "C1", "C2", "C3"]
    last_tier = str(last.get("tier") or "C0")
    tier_idx = tiers_order.index(last_tier) if last_tier in tiers_order else 0
    cand_idx = 0
    next_step = str(last.get("next_step") or "")
    action = "STOP"
    if next_step.startswith("ESCALATE_NEXT:"):
        tier_idx = min(len(tiers_order) - 1, tier_idx + 1)
        action = "ESCALATE_NEXT"
    elif next_step.startswith("SAME_TIER_NEXT:"):
        cand_idx = 1
        action = "SAME_TIER_NEXT"
    elif last.get("status") in (CascadeStatus.ESCALATE.value, CascadeStatus.PARTIAL.value):
        tier_idx = min(len(tiers_order) - 1, tier_idx + 1)
        action = "ESCALATE_NEXT"
    return {"action": action, "tier_idx": tier_idx, "cand_idx": cand_idx}


def reconcile_state_and_ledger(
    state_dir: Path | str,
    workspace_dir: Path | str | None = None,
    *,
    expected_task_id: str | None = None,
    expected_fingerprint: str | None = None,
    expected_verifier_version: str | None = None,
) -> tuple[dict[str, Any] | None, list[str]]:
    """Reconcile state.json against strict append-only ledger.jsonl; detect corruption & tampering."""
    store = CascadeStore(state_dir)
    notes: list[str] = []
    with store.locked():
        try:
            ledger = store.read_ledger(strict=True)
        except LedgerCorruptionError as exc:
            msg = f"ledger_corrupt:{exc}"
            notes.append(msg)
            return {"tamper_detected": msg, "attempt_seq": 0, "spent_budget": 0.0}, notes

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
            if state_corrupt:
                msg = "state_corrupt_with_empty_ledger"
                notes.append(msg)
                return {"tamper_detected": msg, "attempt_seq": 0, "spent_budget": 0.0}, notes
            return None, notes

        state_attempts = int((state or {}).get("attempt_seq") or 0)
        if state is None or state_corrupt or len(ledger) > state_attempts:
            notes.append(
                f"reconciled_from_ledger: state_corrupt={state_corrupt} state_attempts={state_attempts} ledger_count={len(ledger)}"
            )
            if not ledger:
                msg = "state_corrupt_without_ledger_entries"
                notes.append(msg)
                return {"tamper_detected": msg, "attempt_seq": 0, "spent_budget": 0.0}, notes
            last = ledger[-1]
            rebuilt_spent = sum(float((r.get("cost_or_quota") or {}).get("cost_units") or 0.0) for r in ledger)
            rebuilt_elapsed = int(last.get("cumulative_elapsed_ms") or sum(int(r.get("elapsed_ms") or 0) for r in ledger))
            artifact_hashes: dict[str, str] = dict((state or {}).get("verified_hashes") or {})
            if isinstance(last.get("test_results"), dict):
                ah = last["test_results"].get("artifact_hashes")
                if isinstance(ah, dict):
                    artifact_hashes.update(ah)
            rebuilt_handoff = HandoffPacket(
                verified_artifacts=list((state or {}).get("handoff", {}).get("verified_artifacts") or []),
                unverified_artifacts=list((state or {}).get("handoff", {}).get("unverified_artifacts") or []),
                remaining_work=list(last.get("remaining_work") or []),
                artifact_hashes=artifact_hashes,
                prior_test_results=dict(last.get("test_results") or {}),
                last_failure_type=str(last.get("failure_type") or ""),
                last_failure_reason=str(last.get("failure_reason") or ""),
            ).to_dict()
            nd = _resolve_next_decision_from_record(last)
            failed_families = sorted({str(r.get("base_model_family") or "") for r in ledger if r.get("failure_type") == FailureType.QUALITY_FAIL.value and r.get("base_model_family")})
            failed_models = sorted({str(r.get("model") or "") for r in ledger if r.get("failure_type") == FailureType.QUALITY_FAIL.value and r.get("model")})
            from .budget import AccountWindowLedger, UsageMeasurement
            rebuilt_ledger = AccountWindowLedger()
            for r in ledger:
                um = r.get("usage_measurement")
                if isinstance(um, dict) and um.get("provider"):
                    try:
                        rebuilt_ledger.record(
                            UsageMeasurement(
                                provider=str(um["provider"]),
                                account_window=str(um.get("account_window") or "default"),
                                unit=str(um.get("unit") or "unknown"),
                                amount=(None if um.get("amount") is None else float(um["amount"])),
                                basis=str(um.get("basis") or "unknown"),
                                requests_count=int(um.get("requests_count") or 1),
                                prompt_tokens=int(um.get("prompt_tokens") or 0),
                                completion_tokens=int(um.get("completion_tokens") or 0),
                                reasoning_tokens=int(um.get("reasoning_tokens") or 0),
                                cached_tokens=int(um.get("cached_tokens") or 0),
                                cache_write_tokens=int(um.get("cache_write_tokens") or 0),
                            )
                        )
                    except Exception:
                        pass
            state = {
                "task_id": last.get("task_id"),
                "status": last.get("status"),
                "failure_type": last.get("failure_type") or "",
                "tier_idx": int(nd.get("tier_idx") or 0),
                "cand_idx": int(nd.get("cand_idx") or 0),
                "persisted_next_decision": nd,
                "attempt_seq": len(ledger),
                "spent_budget": rebuilt_spent,
                "cumulative_elapsed_ms": rebuilt_elapsed,
                "task_fingerprint": str(last.get("task_fingerprint") or (state or {}).get("task_fingerprint") or ""),
                "verifier_version": str(last.get("verifier_version") or (state or {}).get("verifier_version") or ""),
                "budget_ledger": rebuilt_ledger.to_dict(),
                "failed_families": failed_families,
                "failed_models": failed_models,
                "handoff": rebuilt_handoff,
                "verified_hashes": artifact_hashes,
                "reconciled_from_ledger": True,
            }
            store._atomic_write_json(store.state_path, state)

        # Resume metadata & version mismatch checks
        if state is not None:
            if expected_task_id and state.get("task_id") and state.get("task_id") != expected_task_id:
                state["tamper_detected"] = f"task_id_mismatch:{state.get('task_id')}!={expected_task_id}"
                notes.append(state["tamper_detected"])
            stored_fp = str(state.get("task_fingerprint") or "")
            if expected_fingerprint and stored_fp and stored_fp != expected_fingerprint:
                state["tamper_detected"] = f"task_fingerprint_mismatch:{stored_fp}!={expected_fingerprint}"
                notes.append(state["tamper_detected"])
            stored_vv = str(state.get("verifier_version") or "")
            if expected_verifier_version and stored_vv and stored_vv != expected_verifier_version:
                state["tamper_detected"] = f"verifier_version_mismatch:{stored_vv}!={expected_verifier_version}"
                notes.append(state["tamper_detected"])

        # Check verified artifact tamper detection & workspace boundary safety on resume
        if workspace_dir is not None and state is not None and not state.get("tamper_detected"):
            ws = Path(workspace_dir)
            verified_hashes = dict(state.get("verified_hashes") or {})
            for rel, expected_sha in verified_hashes.items():
                safe_p = resolve_safe_workspace_path(ws, rel)
                if safe_p is None:
                    state["tamper_detected"] = f"path_traversal_verified_artifact:{rel}"
                    notes.append(state["tamper_detected"])
                    break
                if not safe_p.exists():
                    state["tamper_detected"] = f"missing_verified_artifact:{rel}"
                    notes.append(state["tamper_detected"])
                    break
                actual_sha = sha256_file(safe_p)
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
    *,
    workspace_dir: Path | str | None = None,
) -> tuple[bool, str]:
    """Write target_path at most once per step_key unless file is missing; rejects traversal outside workspace_dir."""
    store = CascadeStore(state_dir)
    if workspace_dir is not None:
        safe = resolve_safe_workspace_path(workspace_dir, target_path)
        if safe is None:
            raise PermissionError(f"path_traversal_blocked:{target_path}")
        target = safe
    else:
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
        tmp = target.with_name(f"{target.name}.{os.getpid()}.tmp")
        tmp.write_text(content, encoding="utf-8")
        os.replace(tmp, target)
        receipts[step_key] = {"sha256": digest, "target": str(target)}
        store._atomic_write_json(store.idempotency_path, receipts)
        return True, digest
