"""External immutable verifiers with strict anti-False-PASS checks and trusted boundary validation (P0-02)."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

from .models import CascadeStatus, CascadeTask, FailureType, VerificationResult, WorkerOutcome
from .storage import resolve_safe_workspace_path, sha256_file, snapshot_tree_hashes


def _is_relative_to(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def strict_validate_verification_payload(
    payload: Any,
    *,
    returncode: int,
    stderr: str = "",
    stdout: str = "",
    acceptance_criteria: list[str] | None = None,
    workspace_hashes: dict[str, str] | None = None,
) -> VerificationResult:
    """Strictly validate external verifier output, rejecting all 7 False-PASS anomalies (P0-02)."""
    def _fail(reason: str, extra: dict[str, Any] | None = None) -> VerificationResult:
        return VerificationResult(
            passed=False,
            status=CascadeStatus.FAILED,
            failure_type=FailureType.VERIFIER_ERROR,
            remaining_work=list(acceptance_criteria or []),
            artifact_hashes=dict(workspace_hashes or {}),
            test_results={"verifier_anomaly": reason, "returncode": returncode, **(extra or {})},
            failure_reason=f"VERIFIER_ERROR:{reason}",
        )

    # Anomaly 7: stderr or stdout contains unhandled Traceback even if partial JSON was emitted
    combined_trace = f"{stderr}\n{stdout}"
    if "Traceback (most recent call last):" in combined_trace:
        return _fail("verifier_traceback_detected", {"stderr_tail": stderr[-300:]})

    if not isinstance(payload, dict):
        return _fail("verifier_payload_not_dict")

    # Anomaly 2: passed MUST be an exact Python bool (rejects "false", "true", 1, 0, None)
    if "passed" not in payload or type(payload["passed"]) is not bool:
        return _fail(f"invalid_passed_type:{type(payload.get('passed')).__name__}={payload.get('passed')!r}")

    raw_passed: bool = payload["passed"]

    # Parse failure_type strictly
    if "failure_type" in payload and payload["failure_type"] is not None:
        ft_raw = payload["failure_type"]
        if not isinstance(ft_raw, str):
            return _fail(f"invalid_failure_type_type:{type(ft_raw).__name__}")
        if ft_raw == "NONE":
            ft_raw = ""
        try:
            ft = FailureType(ft_raw)
        except ValueError:
            return _fail(f"illegal_failure_type:{ft_raw!r}")
    else:
        ft = FailureType.NONE if raw_passed else FailureType.QUALITY_FAIL

    # Parse status strictly
    raw_status = payload.get("status")
    has_status_field = "status" in payload and raw_status is not None
    if has_status_field:
        if not isinstance(raw_status, str):
            return _fail(f"invalid_status_type:{type(raw_status).__name__}")
        try:
            st = CascadeStatus(raw_status)
        except ValueError:
            return _fail(f"illegal_status:{raw_status!r}")
    else:
        st = None

    # Anomaly 1: passed=False combined with status=PASS
    if not raw_passed and st == CascadeStatus.PASS:
        return _fail("inconsistent_passed_false_with_status_PASS")

    # Anomaly 3: passed=True combined with non-zero exit code
    if raw_passed and returncode != 0:
        return _fail(f"inconsistent_passed_true_with_nonzero_exit:{returncode}")

    # Anomaly 4: passed=True combined with non-NONE failure_type
    if raw_passed and ft != FailureType.NONE:
        return _fail(f"inconsistent_passed_true_with_failure_type:{ft.value}")

    # Anomaly 5: missing or non-PASS status when claiming passed=True
    if raw_passed:
        if st is None:
            return _fail("missing_status_on_passed_true")
        if st != CascadeStatus.PASS:
            return _fail(f"inconsistent_passed_true_with_status:{st.value}")

    # Anomaly 6: remaining_work non-empty or required acceptance_criteria unmet
    rem_work = list(payload.get("remaining_work") or [])
    comp_work = list(payload.get("completed_work") or [])
    if raw_passed and rem_work:
        return _fail(f"inconsistent_passed_true_with_remaining_work:{rem_work}")

    criteria_results = payload.get("criteria_results")
    if raw_passed and criteria_results is not None:
        if not isinstance(criteria_results, dict):
            return _fail("invalid_criteria_results_type")
        failed_crit = [k for k, v in criteria_results.items() if type(v) is not bool or not v]
        if failed_crit:
            return _fail(f"unmet_criteria_results:{failed_crit}")
        if acceptance_criteria:
            missing_crit = [c for c in acceptance_criteria if c not in criteria_results]
            if missing_crit:
                return _fail(f"missing_acceptance_criteria_results:{missing_crit}")

    if raw_passed and acceptance_criteria and "completed_work" in payload:
        # Reject when verifier lists only a strict subset of explicit criteria and omits all criterion keys
        if criteria_results is None and len(comp_work) == 0:
            return _fail("empty_completed_work_for_acceptance_criteria")
        # If completed_work items match criterion names partially, verify every criterion or artifact is covered
        if criteria_results is None and any(c not in comp_work for c in acceptance_criteria) and any(
            c in comp_work for c in acceptance_criteria
        ):
            missing = [c for c in acceptance_criteria if c not in comp_work]
            return _fail(f"incomplete_completed_work:{missing}")

    if not raw_passed and st is None:
        st = CascadeStatus.PARTIAL if comp_work else CascadeStatus.ESCALATE

    assert st is not None
    return VerificationResult(
        passed=raw_passed,
        status=st,
        failure_type=ft,
        completed_work=comp_work,
        remaining_work=rem_work,
        verified_artifacts=list(payload.get("verified_artifacts") or []),
        unverified_artifacts=list(payload.get("unverified_artifacts") or []),
        artifact_hashes=dict(payload.get("artifact_hashes") or workspace_hashes or {}),
        test_results=dict(payload.get("test_results") or {}),
        failure_reason=str(payload.get("failure_reason") or ""),
    )


class WorkspaceVerifier:
    """Base contract for independent deterministic verification outside worker control."""

    def immutable_paths(self) -> list[Path]:
        return []

    def verifier_version(self) -> str:
        """Content fingerprint of the immutable verifier itself for resume version validation (P1-06)."""
        hashes = self.snapshot_immutable_hashes()
        if not hashes:
            return f"{type(self).__name__}:unhashed"
        joined = "|".join(f"{k}={v}" for k, v in sorted(hashes.items()))
        return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:16]

    def verify_trusted_boundary(self, workspace_dir: Path) -> str | None:
        ws = workspace_dir.resolve()
        for p in self.immutable_paths():
            if _is_relative_to(p, ws):
                return f"verifier_inside_workspace_untrusted:{p}"
        return None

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
        boundary_err = self.verify_trusted_boundary(workspace_dir)
        if boundary_err:
            return VerificationResult(
                passed=False,
                status=CascadeStatus.FAILED,
                failure_type=FailureType.ISOLATION_ERROR,
                remaining_work=list(task.acceptance_criteria),
                failure_reason=boundary_err,
            )
        try:
            res = self._fn(task, workspace_dir, outcome)
            # Validate internal VerificationResult invariants against anomalies too
            if type(res.passed) is not bool:
                return strict_validate_verification_payload({"passed": res.passed}, returncode=0, acceptance_criteria=task.acceptance_criteria)
            if res.passed and (res.status != CascadeStatus.PASS or res.failure_type != FailureType.NONE or res.remaining_work):
                return strict_validate_verification_payload(
                    {
                        "passed": res.passed,
                        "status": res.status.value,
                        "failure_type": res.failure_type.value,
                        "remaining_work": res.remaining_work,
                        "completed_work": res.completed_work,
                    },
                    returncode=0,
                    acceptance_criteria=task.acceptance_criteria,
                )
            if not res.passed and res.status == CascadeStatus.PASS:
                return strict_validate_verification_payload(
                    {"passed": False, "status": "PASS"},
                    returncode=0,
                    acceptance_criteria=task.acceptance_criteria,
                )
            if not res.artifact_hashes:
                res.artifact_hashes = snapshot_tree_hashes(workspace_dir)
            # Ensure verified artifact paths do not escape workspace via symlink or ..
            for va in res.verified_artifacts:
                rel = va.get("path")
                if rel and resolve_safe_workspace_path(workspace_dir, rel) is None:
                    return VerificationResult(
                        passed=False,
                        status=CascadeStatus.FAILED,
                        failure_type=FailureType.ISOLATION_ERROR,
                        remaining_work=list(task.acceptance_criteria),
                        failure_reason=f"path_traversal_artifact:{rel}",
                    )
            return res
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
    """Runs an external hidden verification script/suite strictly outside workspace_dir."""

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
        boundary_err = self.verify_trusted_boundary(workspace_dir)
        if boundary_err:
            return VerificationResult(
                passed=False,
                status=CascadeStatus.FAILED,
                failure_type=FailureType.ISOLATION_ERROR,
                remaining_work=list(task.acceptance_criteria),
                failure_reason=boundary_err,
            )
        if not self.script_path.exists():
            return VerificationResult(
                passed=False,
                status=CascadeStatus.FAILED,
                failure_type=FailureType.FIXTURE_ERROR,
                remaining_work=list(task.acceptance_criteria),
                failure_reason=f"verifier_script_missing:{self.script_path}",
            )
        try:
            proc = subprocess.run(
                [sys.executable, "-I", str(self.script_path), str(workspace_dir.resolve())],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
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

        payload: dict[str, Any] | None = None
        for line in reversed(proc.stdout.splitlines()):
            s = line.strip()
            if s.startswith("{") and s.endswith("}"):
                try:
                    parsed = json.loads(s)
                    if isinstance(parsed, dict):
                        payload = parsed
                        break
                except json.JSONDecodeError:
                    pass

        ws_hashes = snapshot_tree_hashes(workspace_dir)
        if payload is None:
            return VerificationResult(
                passed=False,
                status=CascadeStatus.FAILED,
                failure_type=FailureType.VERIFIER_ERROR,
                remaining_work=list(task.acceptance_criteria),
                artifact_hashes=ws_hashes,
                test_results={"returncode": proc.returncode, "stdout": proc.stdout[-400:], "stderr": proc.stderr[-400:]},
                failure_reason=f"verifier_invalid_output:rc={proc.returncode}",
            )

        return strict_validate_verification_payload(
            payload,
            returncode=proc.returncode,
            stderr=proc.stderr,
            stdout=proc.stdout,
            acceptance_criteria=task.acceptance_criteria,
            workspace_hashes=ws_hashes,
        )
