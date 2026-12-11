"""External immutable verifiers with tamper detection and end-to-end verification."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

from .executors import build_sanitized_subprocess_env
from .models import CascadeStatus, CascadeTask, FailureType, VerificationResult, WorkerOutcome
from .storage import sha256_file, snapshot_tree_hashes


def validate_verification_result(
    res: VerificationResult,
    *,
    returncode: int | None = None,
    raw_passed: Any = None,
) -> VerificationResult:
    """Enforce strict boolean type and passed/status consistency to prevent False-PASS."""
    if raw_passed is not None and type(raw_passed) is not bool:
        return VerificationResult(
            passed=False,
            status=CascadeStatus.FAILED,
            failure_type=FailureType.VERIFIER_ERROR,
            remaining_work=list(res.remaining_work),
            artifact_hashes=dict(res.artifact_hashes),
            test_results=dict(res.test_results),
            failure_reason=f"verifier_non_bool_passed:{type(raw_passed).__name__}",
        )
    if not res.passed and res.status == CascadeStatus.PASS:
        return VerificationResult(
            passed=False,
            status=CascadeStatus.FAILED,
            failure_type=FailureType.VERIFIER_ERROR,
            remaining_work=list(res.remaining_work),
            artifact_hashes=dict(res.artifact_hashes),
            test_results=dict(res.test_results),
            failure_reason="verifier_inconsistent_pass_status:passed=False,status=PASS",
        )
    if res.passed and (
        (returncode is not None and returncode != 0)
        or res.status != CascadeStatus.PASS
        or res.failure_type != FailureType.NONE
        or len(res.remaining_work) > 0
    ):
        return VerificationResult(
            passed=False,
            status=CascadeStatus.FAILED,
            failure_type=FailureType.VERIFIER_ERROR,
            remaining_work=list(res.remaining_work),
            artifact_hashes=dict(res.artifact_hashes),
            test_results=dict(res.test_results),
            failure_reason=(
                f"verifier_inconsistent_pass_fields:rc={returncode},status={res.status.value},"
                f"ft={res.failure_type.value},rem={len(res.remaining_work)}"
            ),
        )
    return res


class WorkspaceVerifier:
    """Base contract for independent deterministic verification outside worker control."""

    def immutable_paths(self) -> list[Path]:
        return []

    def snapshot_immutable_hashes(self) -> dict[str, str]:
        hashes: dict[str, str] = {}
        for p in self.immutable_paths():
            if p.is_file():
                hashes[str(p.resolve())] = sha256_file(p)
            elif p.is_dir():
                for child in sorted(p.rglob("*")):
                    if child.is_file():
                        hashes[str(child.resolve())] = sha256_file(child)
        return hashes

    def check_tampering(self, baseline_hashes: dict[str, str]) -> str | None:
        for path_str, expected_sha in baseline_hashes.items():
            p = Path(path_str)
            if not p.exists():
                return f"immutable_verifier_deleted:{path_str}"
            if sha256_file(p) != expected_sha:
                return f"immutable_verifier_tampered:{path_str}"
        return None

    def verify(self, task: CascadeTask, workspace_dir: Path, outcome: WorkerOutcome) -> VerificationResult:
        raise NotImplementedError


class ExternalPythonVerifier(WorkspaceVerifier):
    """Wraps a deterministic Python check function running end-to-end on workspace_dir."""

    def __init__(
        self,
        fn: Callable[[CascadeTask, Path, WorkerOutcome], VerificationResult],
        *,
        protected_paths: list[Path] | None = None,
    ) -> None:
        self._fn = fn
        self._protected_paths = [Path(p) for p in (protected_paths or [])]

    def immutable_paths(self) -> list[Path]:
        return self._protected_paths

    def verify(self, task: CascadeTask, workspace_dir: Path, outcome: WorkerOutcome) -> VerificationResult:
        try:
            res = self._fn(task, workspace_dir, outcome)
            if not res.artifact_hashes:
                res.artifact_hashes = snapshot_tree_hashes(workspace_dir)
            return validate_verification_result(res, raw_passed=res.passed)
        except FileNotFoundError as exc:
            return VerificationResult(
                passed=False,
                status=CascadeStatus.FAILED,
                failure_type=FailureType.FIXTURE_ERROR,
                remaining_work=list(task.acceptance_criteria),
                test_results={"verifier_exception": str(exc)},
                failure_reason=f"FIXTURE_ERROR: {exc}",
            )
        except Exception as exc:
            return VerificationResult(
                passed=False,
                status=CascadeStatus.FAILED,
                failure_type=FailureType.VERIFIER_ERROR,
                remaining_work=list(task.acceptance_criteria),
                test_results={"verifier_exception": str(exc)},
                failure_reason=f"VERIFIER_ERROR: {exc}",
            )


class ExternalCommandVerifier(WorkspaceVerifier):
    """Runs an external hidden verification script/suite outside workspace_dir."""

    def __init__(
        self,
        script_path: Path | str,
        *,
        protected_paths: list[Path] | None = None,
        timeout_s: float = 60.0,
    ) -> None:
        self.script_path = Path(script_path).resolve()
        self.protected_paths = [self.script_path, *[Path(p).resolve() for p in (protected_paths or [])]]
        self.timeout_s = timeout_s

    def immutable_paths(self) -> list[Path]:
        return self.protected_paths

    def verify(self, task: CascadeTask, workspace_dir: Path, outcome: WorkerOutcome) -> VerificationResult:
        if not self.script_path.exists():
            return VerificationResult(
                passed=False,
                status=CascadeStatus.FAILED,
                failure_type=FailureType.FIXTURE_ERROR,
                remaining_work=list(task.acceptance_criteria),
                failure_reason=f"verifier_script_missing:{self.script_path}",
            )
        try:
            env = build_sanitized_subprocess_env({"PYTHONUTF8": "1"})
            proc = subprocess.run(
                [sys.executable, "-I", str(self.script_path), str(workspace_dir.resolve())],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
                timeout=self.timeout_s,
            )
        except Exception as exc:
            return VerificationResult(
                passed=False,
                status=CascadeStatus.FAILED,
                failure_type=FailureType.VERIFIER_ERROR,
                remaining_work=list(task.acceptance_criteria),
                failure_reason=f"verifier_subprocess_error:{exc}",
            )

        # Verifier script must print JSON line as last non-empty stdout line
        payload: dict[str, Any] | None = None
        for line in reversed(proc.stdout.splitlines()):
            s = line.strip()
            if s.startswith("{") and s.endswith("}"):
                try:
                    payload = json.loads(s)
                    break
                except json.JSONDecodeError:
                    pass
        if payload is None:
            return VerificationResult(
                passed=False,
                status=CascadeStatus.FAILED,
                failure_type=FailureType.VERIFIER_ERROR,
                remaining_work=list(task.acceptance_criteria),
                test_results={"returncode": proc.returncode, "stdout": proc.stdout[-400:], "stderr": proc.stderr[-400:]},
                failure_reason=f"verifier_invalid_output:rc={proc.returncode}",
            )

        raw_passed = payload.get("passed")
        if type(raw_passed) is not bool:
            return VerificationResult(
                passed=False,
                status=CascadeStatus.FAILED,
                failure_type=FailureType.VERIFIER_ERROR,
                remaining_work=list(task.acceptance_criteria),
                test_results={"returncode": proc.returncode, "raw_passed_type": type(raw_passed).__name__},
                failure_reason=f"verifier_non_bool_passed:{type(raw_passed).__name__}",
            )
        passed = raw_passed and proc.returncode == 0
        ft_raw = str(payload.get("failure_type") or (FailureType.NONE.value if passed else FailureType.QUALITY_FAIL.value))
        try:
            ft = FailureType(ft_raw)
        except ValueError:
            ft = FailureType.QUALITY_FAIL if not passed else FailureType.NONE
        status_raw = str(
            payload.get("status")
            or (CascadeStatus.PASS.value if passed else (CascadeStatus.PARTIAL.value if payload.get("completed_work") else CascadeStatus.ESCALATE.value))
        )
        try:
            st = CascadeStatus(status_raw)
        except ValueError:
            return VerificationResult(
                passed=False,
                status=CascadeStatus.FAILED,
                failure_type=FailureType.VERIFIER_ERROR,
                remaining_work=list(task.acceptance_criteria),
                test_results={"returncode": proc.returncode, "invalid_status": status_raw},
                failure_reason=f"verifier_invalid_status:{status_raw}",
            )

        res = VerificationResult(
            passed=passed,
            status=st,
            failure_type=ft,
            completed_work=list(payload.get("completed_work") or []),
            remaining_work=list(payload.get("remaining_work") or []),
            verified_artifacts=list(payload.get("verified_artifacts") or []),
            unverified_artifacts=list(payload.get("unverified_artifacts") or []),
            artifact_hashes=dict(payload.get("artifact_hashes") or snapshot_tree_hashes(workspace_dir)),
            test_results=dict(payload.get("test_results") or {}),
            failure_reason=str(payload.get("failure_reason") or ""),
        )
        return validate_verification_result(res, returncode=proc.returncode, raw_passed=raw_passed)
