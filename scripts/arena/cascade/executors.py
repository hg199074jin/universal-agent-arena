"""Cascade worker executors reusing Arena's opencode_worker, process tree control, and HTTP safety."""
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
from .models import CascadeTask, FailureType, HandoffPacket, ModelCandidate, WorkerOutcome
from .policy import DEFAULT_PROVIDERS_PATH, check_expiry_and_protected


SAFE_SUBPROCESS_ENV_KEYS = (
    "PATH",
    "HOME",
    "USER",
    "LOGNAME",
    "SHELL",
    "TMPDIR",
    "TEMP",
    "TMP",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TERM",
    "TZ",
    "SYSTEMROOT",
    "COMSPEC",
    "USERPROFILE",
    "APPDATA",
    "LOCALAPPDATA",
    "PATHEXT",
    "WINDIR",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
    "http_proxy",
    "https_proxy",
    "no_proxy",
    "SSL_CERT_FILE",
    "NODE_EXTRA_CA_CERTS",
    "XDG_CONFIG_HOME",
    "XDG_CACHE_HOME",
    "XDG_DATA_HOME",
)


def build_sanitized_subprocess_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Return a minimal allowlisted subprocess environment free of unrelated host secrets."""
    env: dict[str, str] = {}
    for k in SAFE_SUBPROCESS_ENV_KEYS:
        val = os.environ.get(k)
        if val is not None:
            env[k] = val
    if extra:
        for k, v in extra.items():
            env[str(k)] = str(v)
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
    if handoff and (handoff.verified_artifacts or handoff.unverified_artifacts or handoff.remaining_work or handoff.last_failure_reason):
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


def resolve_opencode_bin(explicit: str | None = None) -> str:
    """Resolve opencode executable portably across Windows (.cmd) and macOS/POSIX."""
    if explicit:
        found = shutil.which(explicit)
        return found or explicit
    found = shutil.which("opencode")
    if found:
        return found
    if os.name != "nt":
        candidates = [
            Path.home() / ".opencode" / "bin" / "opencode",
            Path("/opt/homebrew/bin/opencode"),
            Path("/usr/local/bin/opencode"),
            Path.home() / ".local" / "bin" / "opencode",
        ]
        for cand in candidates:
            if cand.is_file() and os.access(cand, os.X_OK):
                return str(cand)
    return "opencode"


class OpenCodeCascadeExecutor(BaseCascadeExecutor):
    """Runs OpenCode CLI via Arena's opencode_worker.py with an isolated gateway key & timeout."""

    def __init__(
        self,
        *,
        gateway_key: str,
        gateway_url: str = "http://127.0.0.1:3425/v1",
        opencode_bin: str | None = None,
        providers_path: Path | None = DEFAULT_PROVIDERS_PATH,
    ) -> None:
        self.gateway_key = gateway_key
        self.gateway_url = gateway_url.rstrip("/")
        self.opencode_bin = resolve_opencode_bin(opencode_bin)
        self.providers_path = providers_path
        self.worker_helper = Path(__file__).resolve().parents[1] / "opencode_worker.py"

    def _model_arg(self, candidate: ModelCandidate) -> str:
        # Magpie exposes provider/model directly; effort suffixes are handled either on Magpie ID (:max) or variant (#max)
        mid = candidate.model_id
        if not mid.startswith("magpie/"):
            mid = f"magpie/{mid}"
        return mid

    def _write_local_opencode_config(self, workspace_dir: Path, model_spec: str) -> tuple[Path, bool, str | None]:
        cfg_path = workspace_dir / "opencode.json"
        existed = cfg_path.exists()
        prev_text = cfg_path.read_text(encoding="utf-8") if existed else None
        # Strip leading magpie/ for model map metadata if needed; keep settings using env var ONLY
        bare_model = model_spec[len("magpie/"):] if model_spec.startswith("magpie/") else model_spec
        cfg: dict[str, Any] = {
            "$schema": "https://opencode.ai/config.json",
            "model": model_spec,
            "providers": {
                "magpie": {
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
        guard_ok, guard_ft, guard_reason = check_expiry_and_protected(
            candidate,
            providers_path=self.providers_path,
            approval_verified=bool(task.approval_token),
        )
        if not guard_ok:
            return WorkerOutcome(
                http_status=403,
                raw_text=guard_reason,
                error_code=guard_reason,
                failure_type=guard_ft,
                cost_units=0.0,
                cost_estimation_mode="conservative_floor",
            )

        full_prompt = render_cascade_prompt(task, handoff)
        task_file = workspace_dir / ".cascade_task.md"
        task_file.write_text(full_prompt, encoding="utf-8")
        # Windows .cmd shims (opencode.cmd) truncate arguments at the first newline or raw quote.
        # Pass a single-line, metacharacter-safe argv instruction referencing .cascade_task.md.
        cli_prompt = (
            "Read the file .cascade_task.md in the current directory and complete every requirement "
            "and handoff instruction there. Do not modify .cascade_task.md or opencode.json."
        )
        model_spec = self._model_arg(candidate)
        cfg_path, existed, prev_text = self._write_local_opencode_config(workspace_dir, model_spec)

        env = build_sanitized_subprocess_env(
            {
                "MAGPIE_CASCADE_KEY": self.gateway_key,
                "PYTHONUTF8": "1",
                "PWD": str(workspace_dir.resolve()),
            }
        )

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
                start_new_session=(os.name != "nt"),
            )
            timed_out = False
            try:
                stdout, stderr = proc.communicate(timeout=task.per_request_timeout_s)
            except subprocess.TimeoutExpired:
                timed_out = True
                terminate_process_group(proc.pid, grace_seconds=3.0, reap=proc.poll)
                stdout, stderr = proc.communicate()
            if (
                boot_try == 0
                and not timed_out
                and proc.returncode != 0
                and "private server failed to start" in (stdout or "")
            ):
                time.sleep(1.0)
                continue
            break
        try:
            pass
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
        texts: list[str] = []
        tool_calls = 0
        files_changed: list[str] = []
        tokens_total = {"input": 0, "output": 0, "reasoning": 0, "cache_read": 0, "cache_write": 0}
        cost_sum = 0.0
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
                    if isinstance(fp, str) and tool_name in ("write", "edit", "patch", "bash"):
                        files_changed.append(fp)
            elif etype == "step_finish":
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
                    cost_sum += float(part["cost"])
            elif etype == "error":
                err = ev.get("error") or {}
                error_msg = str(err.get("message") or err or "opencode_error")

        raw_text = "\n".join(texts).strip()
        failure_type = FailureType.NONE
        http_status = 200
        err_code = ""
        low_err = f"{error_msg}\n{stderr}".lower()

        if timed_out:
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
        elif proc.returncode != 0 or error_msg:
            http_status = 500 if proc.returncode != 0 else 502
            failure_type = FailureType.MODEL_ERROR
            err_code = error_msg or f"exit_{proc.returncode}"

        usage_dict = {
            "prompt_tokens": tokens_total["input"],
            "completion_tokens": tokens_total["output"],
            "reasoning_tokens": tokens_total["reasoning"],
            "cached_tokens": tokens_total["cache_read"],
            "cache_write_tokens": tokens_total["cache_write"],
            "total_tokens": tokens_total["input"] + tokens_total["output"],
            "estimated_gateway_cost_raw": round(cost_sum, 6),
        }
        real_usd_cost = cost_sum if (has_usage and candidate.provider_unit == "usd" and cost_sum > 0.0) else None
        effective_cost_units = round(real_usd_cost, 6) if real_usd_cost is not None else candidate.cost_per_call_units
        cost_mode = "real_usage" if (has_usage and (real_usd_cost is not None or usage_dict["total_tokens"] > 0)) else "conservative_floor"
        return WorkerOutcome(
            http_status=http_status,
            raw_text=raw_text or error_msg,
            tool_calls_count=tool_calls,
            files_changed=list(dict.fromkeys(files_changed)),
            elapsed_ms=elapsed_ms,
            usage=usage_dict,
            usage_classification="real" if has_usage else "unknown",
            native_quota_units={
                candidate.provider_unit: effective_cost_units,
                "total_tokens": usage_dict["total_tokens"],
                "reported_cost_field": round(cost_sum, 6),
            },
            cost_units=effective_cost_units,
            cost_estimation_mode=cost_mode,
            error_code=err_code,
            failure_type=failure_type,
        )


class _RefuseRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, f"refused_redirect:{code}", headers, fp)


class HttpTextExecutor(BaseCascadeExecutor):
    """Lightweight OpenAI-compatible HTTP executor for tool-less text tasks (e.g. text-free)."""

    def __init__(
        self,
        *,
        gateway_key: str,
        gateway_url: str = "http://127.0.0.1:3425/v1",
        providers_path: Path | None = DEFAULT_PROVIDERS_PATH,
    ) -> None:
        self.gateway_key = gateway_key
        self.endpoint = gateway_url.rstrip("/") + "/chat/completions"
        self.providers_path = providers_path

    def execute(
        self,
        candidate: ModelCandidate,
        task: CascadeTask,
        workspace_dir: Path,
        handoff: HandoffPacket | None,
        attempt_seq: int,
    ) -> WorkerOutcome:
        guard_ok, guard_ft, guard_reason = check_expiry_and_protected(
            candidate,
            providers_path=self.providers_path,
            approval_verified=bool(task.approval_token),
        )
        if not guard_ok:
            return WorkerOutcome(
                http_status=403,
                raw_text=guard_reason,
                error_code=guard_reason,
                failure_type=guard_ft,
                cost_units=0.0,
                cost_estimation_mode="conservative_floor",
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
        try:
            with opener.open(req, timeout=task.per_request_timeout_s) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            ms = round((time.perf_counter() - t0) * 1000)
            msg = ((data.get("choices") or [{}])[0]).get("message") or {}
            content = str(msg.get("content") or "")
            usage = data.get("usage") or {}
            if content and task.metadata.get("output_filename"):
                out_file = workspace_dir / str(task.metadata["output_filename"])
                out_file.parent.mkdir(parents=True, exist_ok=True)
                out_file.write_text(content, encoding="utf-8")
            return WorkerOutcome(
                http_status=200,
                raw_text=content,
                elapsed_ms=ms,
                usage=usage,
                usage_classification="real" if usage else "unknown",
                native_quota_units={
                    candidate.provider_unit: candidate.cost_per_call_units,
                    "total_tokens": int(usage.get("total_tokens") or 0),
                },
                cost_units=candidate.cost_per_call_units,
                cost_estimation_mode="real_usage" if usage else "conservative_floor",
            )
        except urllib.error.HTTPError as e:
            ms = round((time.perf_counter() - t0) * 1000)
            ft = FailureType.RATE_LIMIT if e.code == 429 else (FailureType.BLOCKED if e.code == 403 else FailureType.MODEL_ERROR)
            return WorkerOutcome(
                http_status=e.code,
                raw_text=e.read().decode("utf-8", errors="replace")[:300],
                elapsed_ms=ms,
                error_code=f"http_{e.code}",
                failure_type=ft,
            )
        except Exception as e:
            ms = round((time.perf_counter() - t0) * 1000)
            return WorkerOutcome(http_status=500, raw_text=str(e), elapsed_ms=ms, error_code="http_exception", failure_type=FailureType.MODEL_ERROR)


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
