"""Cascade worker executors with explicit env allowlists, path-boundary checks, and real usage telemetry."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

from ..process import terminate_process_group
from .budget import UsageMeasurement, correlate_magpie_usage_jsonl
from .expiry_guard import strip_variant
from .models import CascadeTask, FailureType, HandoffPacket, ModelCandidate, WorkerOutcome
from .storage import resolve_safe_workspace_path

ISOLATED_ENV_ALLOWLIST: tuple[str, ...] = (
    "PATH",
    "PATHEXT",
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "TEMP",
    "TMP",
    "TMPDIR",
    "USERPROFILE",
    "HOME",
    "APPDATA",
    "LOCALAPPDATA",
    "PROGRAMFILES",
    "PROGRAMFILES(X86)",
    "COMMONPROGRAMFILES",
    "OS",
    "PROCESSOR_ARCHITECTURE",
    "NUMBER_OF_PROCESSORS",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TERM",
    "PYTHONIOENCODING",
)


def build_isolated_worker_env(
    workspace_dir: Path,
    gateway_key: str,
    *,
    source_env: dict[str, str] | None = None,
    extra_allow: tuple[str, ...] = (),
) -> dict[str, str]:
    """Build strict allowlist subprocess environment stripping host credentials & unrelated secrets (P0-03)."""
    src = source_env if source_env is not None else os.environ
    env: dict[str, str] = {}
    for key in (*ISOLATED_ENV_ALLOWLIST, *extra_allow):
        if key in src:
            env[key] = src[key]
    env["MAGPIE_CASCADE_KEY"] = gateway_key
    env["PYTHONUTF8"] = "1"
    env["PWD"] = str(workspace_dir.resolve())
    return env


class BaseCascadeExecutor:
    def execute(
        self,
        candidate: ModelCandidate,
        task: CascadeTask,
        workspace_dir: Path,
        handoff: HandoffPacket | None,
        attempt_seq: int,
    ) -> WorkerOutcome:
        raise NotImplementedError


def render_cascade_prompt(task: CascadeTask, handoff: HandoffPacket | None) -> str:
    parts = [
        f"TASK ID: {task.task_id}",
        "GOAL:",
        task.prompt.strip(),
        "",
        "ACCEPTANCE CRITERIA (verified independently; self-reports are ignored):",
        *[f"- {c}" for c in task.acceptance_criteria],
    ]
    if handoff and (
        handoff.verified_artifacts
        or handoff.unverified_artifacts
        or handoff.remaining_work
        or handoff.last_failure_reason
    ):
        parts.extend(
            [
                "",
                "HANDOFF FROM PRIOR ATTEMPT:",
                f"- Last failure: [{handoff.last_failure_type}] {handoff.last_failure_reason}",
                f"- Verified artifacts (KEEP UNCHANGED): {json.dumps(handoff.verified_artifacts, ensure_ascii=False)}",
                f"- Unverified artifacts (RE-CHECK AND FIX AS NEEDED): {json.dumps(handoff.unverified_artifacts, ensure_ascii=False)}",
                f"- Remaining work: {json.dumps(handoff.remaining_work, ensure_ascii=False)}",
                f"- Instruction: {handoff.instruction_for_higher_tier}",
            ]
        )
    parts.append("\nWork strictly inside the current workspace directory. Save all required output files directly there.")
    return "\n".join(parts)


class OpenCodeCascadeExecutor(BaseCascadeExecutor):
    """Runs OpenCode CLI via Arena's opencode_worker.py with isolated env, concrete model IDs, and real telemetry."""

    def __init__(
        self,
        *,
        gateway_key: str,
        gateway_url: str = "http://127.0.0.1:3425/v1",
        opencode_bin: str | None = None,
        usage_jsonl_path: Path | None = None,
    ) -> None:
        self.gateway_key = gateway_key
        self.gateway_url = gateway_url.rstrip("/")
        self.opencode_bin = opencode_bin or (shutil.which("opencode") or "opencode")
        self.worker_helper = Path(__file__).resolve().parents[1] / "opencode_worker.py"
        self.usage_jsonl_path = usage_jsonl_path

    def _model_arg(self, candidate: ModelCandidate) -> str:
        mid = candidate.model_id
        if not mid.startswith("magpie/"):
            mid = f"magpie/{mid}"
        return mid

    def _write_local_opencode_config(self, workspace_dir: Path, model_spec: str) -> tuple[Path, bool, str | None]:
        cfg_path = workspace_dir / "opencode.json"
        existed = cfg_path.exists()
        prev_text = cfg_path.read_text(encoding="utf-8") if existed else None
        bare_model = model_spec[len("magpie/"):] if model_spec.startswith("magpie/") else model_spec
        cfg: dict[str, Any] = {
            "$schema": "https://opencode.ai/config.json",
            "model": model_spec,
            "permission": {
                "external_directory": "deny",
            },
            "providers": {
                "magpie": {
                    "name": "magpie",
                    "package": "aisdk:@ai-sdk/openai-compatible",
                    "settings": {
                        "apiKey": "{env:MAGPIE_CASCADE_KEY}",
                        "baseURL": self.gateway_url,
                    },
                    "models": {
                        bare_model: {
                            "limit": {"context": 1000000, "output": 128000},
                        }
                    },
                }
            },
        }
        cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
        return cfg_path, existed, prev_text

    def execute(
        self,
        candidate: ModelCandidate,
        task: CascadeTask,
        workspace_dir: Path,
        handoff: HandoffPacket | None,
        attempt_seq: int,
    ) -> WorkerOutcome:
        if candidate.model_id.startswith("group/") or "*" in candidate.model_id:
            return WorkerOutcome(
                http_status=403,
                raw_text=f"Refused non-concrete target: {candidate.model_id}",
                error_code="group_or_wildcard_target_forbidden",
                failure_type=FailureType.ISOLATION_ERROR,
            )

        full_prompt = render_cascade_prompt(task, handoff)
        task_file = workspace_dir / ".cascade_task.md"
        task_file.write_text(full_prompt, encoding="utf-8")
        cli_prompt = (
            "Read the file .cascade_task.md in the current directory and complete every requirement "
            "and handoff instruction there. Do not modify .cascade_task.md or opencode.json."
        )
        model_spec = self._model_arg(candidate)
        cfg_path, existed, prev_text = self._write_local_opencode_config(workspace_dir, model_spec)
        env = build_isolated_worker_env(workspace_dir, self.gateway_key)

        argv = [
            sys.executable,
            "-I",
            str(self.worker_helper),
            cli_prompt,
            "--format",
            "json",
            "--auto",
            "--model",
            model_spec,
            "--opencode-bin",
            self.opencode_bin,
        ]
        epoch_start = time.time()
        timed_out = False
        stdout = ""
        stderr = ""
        rc = 1
        t0 = time.perf_counter()
        try:
            for boot_try in range(2):
                t0 = time.perf_counter()
                proc = subprocess.Popen(
                    argv,
                    cwd=str(workspace_dir),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    env=env,
                )
                timed_out = False
                try:
                    stdout, stderr = proc.communicate(timeout=task.per_request_timeout_s)
                    rc = proc.returncode
                except subprocess.TimeoutExpired:
                    timed_out = True
                    terminate_process_group(proc.pid, grace_seconds=3.0)
                    stdout, stderr = proc.communicate()
                    rc = proc.returncode if proc.returncode is not None else 124
                if (
                    boot_try == 0
                    and not timed_out
                    and rc != 0
                    and "private server failed to start" in (stdout or "")
                ):
                    time.sleep(1.0)
                    continue
                break
        finally:
            try:
                task_file.unlink(missing_ok=True)
            except OSError:
                pass
            try:
                if existed and prev_text is not None:
                    cfg_path.write_text(prev_text, encoding="utf-8")
                else:
                    cfg_path.unlink(missing_ok=True)
            except OSError:
                pass

        elapsed_ms = round((time.perf_counter() - t0) * 1000)
        epoch_end = time.time()
        texts: list[str] = []
        tool_calls = 0
        step_requests = 0
        files_changed: list[str] = []
        outside_paths: list[str] = []
        tokens_total = {"input": 0, "output": 0, "reasoning": 0, "cache_read": 0, "cache_write": 0}
        cost_sum = 0.0
        has_real_cost = False
        has_usage = False
        error_msg = ""

        for raw_line in (stdout or "").splitlines():
            s = raw_line.strip()
            if not s:
                continue
            try:
                ev = json.loads(s)
            except json.JSONDecodeError:
                continue
            etype = ev.get("type")
            part = ev.get("part") or {}
            if etype == "text" and isinstance(part.get("text"), str):
                texts.append(part["text"])
            elif etype == "tool_use":
                tool_calls += 1
                tool_name = str(part.get("tool") or "").lower()
                inp = (part.get("state") or {}).get("input") or {}
                if isinstance(inp, dict):
                    fp = inp.get("filePath") or inp.get("path")
                    if isinstance(fp, str) and fp.strip():
                        if resolve_safe_workspace_path(workspace_dir, fp) is None:
                            outside_paths.append(fp)
                        elif tool_name in ("write", "edit", "patch", "bash"):
                            files_changed.append(fp)
            elif etype == "step_finish":
                step_requests += 1
                tok = part.get("tokens") or {}
                if isinstance(tok, dict) and ("input" in tok or "output" in tok):
                    has_usage = True
                    tokens_total["input"] += int(tok.get("input") or 0)
                    tokens_total["output"] += int(tok.get("output") or 0)
                    tokens_total["reasoning"] += int(tok.get("reasoning") or 0)
                    cache = tok.get("cache") or {}
                    tokens_total["cache_read"] += int(cache.get("read") or 0)
                    tokens_total["cache_write"] += int(cache.get("write") or 0)
                if isinstance(part.get("cost"), (int, float)):
                    has_real_cost = True
                    cost_sum += float(part["cost"])
            elif etype == "error":
                err = ev.get("error") or {}
                error_msg = str(err.get("message") or err or "opencode_error")

        raw_text = "\n".join(texts).strip()
        failure_type = FailureType.NONE
        http_status = 200
        err_code = ""
        low_err = f"{error_msg}\n{stderr}".lower()

        if outside_paths:
            http_status = 403
            failure_type = FailureType.ISOLATION_ERROR
            err_code = f"workspace_escape_tool_path:{outside_paths[0]}"
        elif timed_out:
            http_status = 504
            failure_type = FailureType.MODEL_ERROR
            err_code = "timeout"
            error_msg = f"request_timeout:{task.per_request_timeout_s}s"
        elif "429" in low_err or "rate_limit" in low_err or "insufficient_quota" in low_err:
            http_status = 429
            failure_type = FailureType.RATE_LIMIT
            err_code = "rate_limit_429"
        elif "403" in low_err or "may not use" in low_err:
            http_status = 403
            failure_type = FailureType.BLOCKED
            err_code = "gateway_key_forbidden_403"
        elif rc != 0 or error_msg:
            http_status = 500 if rc != 0 else 502
            failure_type = FailureType.MODEL_ERROR
            err_code = error_msg or f"exit_{rc}"

        magpie_corr = correlate_magpie_usage_jsonl(
            candidate.model_id, epoch_start, epoch_end, usage_path=self.usage_jsonl_path
        )
        effective_reqs = max(step_requests, int(magpie_corr.get("matched_requests") or 0), 1 if has_usage else 0)
        if not has_usage and magpie_corr.get("matched_requests"):
            has_usage = True
            tokens_total["input"] = int(magpie_corr.get("prompt_tokens") or 0)
            tokens_total["output"] = int(magpie_corr.get("completion_tokens") or 0)
            tokens_total["cache_read"] = int(magpie_corr.get("cached_tokens") or 0)
            tokens_total["cache_write"] = int(magpie_corr.get("cache_write_tokens") or 0)

        prov_id = strip_variant(candidate.model_id).split("/", 1)[0]
        if timed_out or not has_usage:
            usage_cls = "unknown"
            measured_amt: float | None = None
        elif has_real_cost and cost_sum > 0.0:
            usage_cls = "actual"
            measured_amt = round(cost_sum, 6)
        elif candidate.cost_basis == "official_free":
            usage_cls = "actual"
            measured_amt = 0.0
        else:
            # Tokens/requests are actual; native quota delta without upstream delta field is unknown/estimated
            usage_cls = "estimated" if candidate.conservative_reserve_units is not None else "unknown"
            measured_amt = float(candidate.conservative_reserve_units) if candidate.conservative_reserve_units is not None else None

        measurement = UsageMeasurement(
            provider=prov_id,
            account_window=candidate.account_window,
            unit=candidate.provider_unit,
            amount=measured_amt,
            basis=usage_cls,
            requests_count=effective_reqs,
            prompt_tokens=tokens_total["input"],
            completion_tokens=tokens_total["output"],
            reasoning_tokens=tokens_total["reasoning"],
            cached_tokens=tokens_total["cache_read"],
            cache_write_tokens=tokens_total["cache_write"],
            provider_reported_cost=round(cost_sum, 6) if has_real_cost else None,
            overrun_risk_note=(
                "timed_out_conservative_unknown" if timed_out else "per_request_correlated_via_opencode_and_magpie_jsonl"
            ),
        )
        usage_dict = {
            "prompt_tokens": tokens_total["input"],
            "completion_tokens": tokens_total["output"],
            "reasoning_tokens": tokens_total["reasoning"],
            "cached_tokens": tokens_total["cache_read"],
            "cache_write_tokens": tokens_total["cache_write"],
            "total_tokens": tokens_total["input"] + tokens_total["output"],
            "requests_count": effective_reqs,
            "estimated_gateway_cost_raw": round(cost_sum, 6) if has_real_cost else None,
            "magpie_matched_requests": magpie_corr.get("matched_requests", 0),
        }
        return WorkerOutcome(
            http_status=http_status,
            raw_text=raw_text or error_msg,
            tool_calls_count=tool_calls,
            files_changed=list(dict.fromkeys(files_changed)),
            elapsed_ms=elapsed_ms,
            usage=usage_dict,
            usage_classification=usage_cls,
            native_quota_units={
                "provider": prov_id,
                "account_window": candidate.account_window,
                "unit": candidate.provider_unit,
                "amount": measured_amt,
                "basis": usage_cls,
                "reported_cost_field": round(cost_sum, 6) if has_real_cost else None,
            },
            cost_units=measured_amt,
            usage_measurement=measurement.to_dict(),
            error_code=err_code,
            failure_type=failure_type,
        )


class _RefuseRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, f"refused_redirect:{code}", headers, fp)


class HttpTextExecutor(BaseCascadeExecutor):
    """Lightweight OpenAI-compatible HTTP executor for tool-less text tasks (e.g. text-free)."""

    def __init__(self, *, gateway_key: str, gateway_url: str = "http://127.0.0.1:3425/v1") -> None:
        self.gateway_key = gateway_key
        self.endpoint = gateway_url.rstrip("/") + "/chat/completions"

    def execute(
        self,
        candidate: ModelCandidate,
        task: CascadeTask,
        workspace_dir: Path,
        handoff: HandoffPacket | None,
        attempt_seq: int,
    ) -> WorkerOutcome:
        if candidate.model_id.startswith("group/") or "*" in candidate.model_id:
            return WorkerOutcome(
                http_status=403,
                raw_text=f"Refused non-concrete target: {candidate.model_id}",
                error_code="group_or_wildcard_target_forbidden",
                failure_type=FailureType.ISOLATION_ERROR,
            )
        prompt = render_cascade_prompt(task, handoff)
        payload = {
            "model": candidate.model_id,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0,
            "max_tokens": 4096,
        }
        req = urllib.request.Request(
            self.endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.gateway_key}",
            },
            method="POST",
        )
        opener = urllib.request.build_opener(_RefuseRedirects())
        t0 = time.perf_counter()
        prov_id = strip_variant(candidate.model_id).split("/", 1)[0]
        try:
            with opener.open(req, timeout=task.per_request_timeout_s) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            ms = round((time.perf_counter() - t0) * 1000)
            msg = ((data.get("choices") or [{}])[0]).get("message") or {}
            content = str(msg.get("content") or "")
            usage = data.get("usage") or {}
            if content and task.metadata.get("output_filename"):
                out_file = resolve_safe_workspace_path(workspace_dir, str(task.metadata["output_filename"]))
                if out_file is None:
                    return WorkerOutcome(
                        http_status=403,
                        raw_text=f"Blocked output_filename path traversal: {task.metadata['output_filename']}",
                        elapsed_ms=ms,
                        error_code="output_filename_path_traversal",
                        failure_type=FailureType.ISOLATION_ERROR,
                    )
                out_file.parent.mkdir(parents=True, exist_ok=True)
                out_file.write_text(content, encoding="utf-8")
            u_cls = "actual" if (usage and candidate.cost_basis == "official_free") else ("estimated" if usage and candidate.conservative_reserve_units is not None else "unknown")
            amt: float | None = 0.0 if (u_cls == "actual") else (float(candidate.conservative_reserve_units) if u_cls == "estimated" else None)
            m = UsageMeasurement(
                provider=prov_id,
                account_window=candidate.account_window,
                unit=candidate.provider_unit,
                amount=amt,
                basis=u_cls,
                requests_count=1,
                prompt_tokens=int(usage.get("prompt_tokens") or 0),
                completion_tokens=int(usage.get("completion_tokens") or 0),
            )
            return WorkerOutcome(
                http_status=200,
                raw_text=content,
                elapsed_ms=ms,
                usage={**usage, "requests_count": 1},
                usage_classification=u_cls,
                native_quota_units={"provider": prov_id, "account_window": candidate.account_window, "unit": candidate.provider_unit, "amount": amt, "basis": u_cls},
                cost_units=amt,
                usage_measurement=m.to_dict(),
            )
        except urllib.error.HTTPError as e:
            ms = round((time.perf_counter() - t0) * 1000)
            ft = FailureType.RATE_LIMIT if e.code == 429 else (FailureType.BLOCKED if e.code == 403 else FailureType.MODEL_ERROR)
            return WorkerOutcome(
                http_status=e.code,
                raw_text=e.read().decode("utf-8", errors="replace")[:300],
                elapsed_ms=ms,
                usage_classification="unknown",
                error_code=f"http_{e.code}",
                failure_type=ft,
            )
        except Exception as e:
            ms = round((time.perf_counter() - t0) * 1000)
            return WorkerOutcome(
                http_status=500,
                raw_text=str(e),
                elapsed_ms=ms,
                usage_classification="unknown",
                error_code="http_exception",
                failure_type=FailureType.MODEL_ERROR,
            )


class MockCascadeExecutor(BaseCascadeExecutor):
    """Deterministic programmable executor for unit tests and fault injection."""

    def __init__(self, handler: Callable[[ModelCandidate, CascadeTask, Path, HandoffPacket | None, int], WorkerOutcome]) -> None:
        self._handler = handler

    def execute(
        self,
        candidate: ModelCandidate,
        task: CascadeTask,
        workspace_dir: Path,
        handoff: HandoffPacket | None,
        attempt_seq: int,
    ) -> WorkerOutcome:
        return self._handler(candidate, task, workspace_dir, handoff, attempt_seq)
