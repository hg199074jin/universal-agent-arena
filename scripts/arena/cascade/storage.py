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

    @contextmanager
    def locked(self) -> Iterator[None]:
        deadline = time.monotonic() + self.lock_timeout_s
        acquired = False
        while time.monotonic() < deadline:
            try:
                fd = os.open(str(self.lock_path), os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
                try:
                    os.write(fd, f"{os.getpid()}".encode("ascii"))
                finally:
                    os.close(fd)
                acquired = True
                break
            except (FileExistsError, PermissionError):
                # On Windows NTFS, unlink() can leave a file briefly in delete-pending state,
                # causing O_CREAT|O_EXCL to raise PermissionError(13) instead of FileExistsError.
                # Stale lock cleanup if older than 60s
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
) -> tuple[dict[str, Any] | None, list[str]]:
    """Reconcile state.json against append-only ledger.jsonl after crash or partial write.

    Also verifies integrity of any previously verified artifacts if workspace_dir is supplied.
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

        # If ledger has more attempts than state.json or state.json is missing/corrupt, rebuild from ledger!
        state_attempts = int((state or {}).get("attempt_seq") or 0)
        if state is None or state_corrupt or len(ledger) > state_attempts:
            notes.append(
                f"reconciled_from_ledger: state_corrupt={state_corrupt} state_attempts={state_attempts} ledger_count={len(ledger)}"
            )
            if not ledger:
                return None, notes
            last = ledger[-1]
            rebuilt_spent = sum(float((r.get("cost_or_quota") or {}).get("cost_units") or 0.0) for r in ledger)
            artifact_hashes: dict[str, str] = dict((state or {}).get("verified_hashes") or {})
            # Preserve hashes recorded in last test_results if present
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
            # Infer next tier index from last attempt
            tiers_order = ["C0", "C1", "C2", "C3"]
            last_tier = str(last.get("tier") or "C0")
            tier_idx = tiers_order.index(last_tier) if last_tier in tiers_order else 0
            if last.get("status") in (CascadeStatus.ESCALATE.value, CascadeStatus.PARTIAL.value):
                tier_idx = min(len(tiers_order) - 1, tier_idx + 1)
            state = {
                "task_id": last.get("task_id"),
                "status": last.get("status"),
                "failure_type": last.get("failure_type") or "",
                "tier_idx": tier_idx,
                "attempt_seq": len(ledger),
                "spent_budget": rebuilt_spent,
                "handoff": rebuilt_handoff,
                "verified_hashes": artifact_hashes,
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
