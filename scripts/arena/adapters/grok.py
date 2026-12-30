from __future__ import annotations

import json
import re
from pathlib import Path

from ..config import ArenaConfig
from .base import BaseAdapter, Envelope, TASK_PROMPT


class GrokAdapter(BaseAdapter):
    """Grok CLI worker (xAI shell, native PE binary on Windows).

    The gateway/model entry is configured in the user's Grok CLI profile.
    The model is passed explicitly with -m so a drift in the CLI default
    cannot silently change which model races.
    """

    name = "grok"
    command = "grok"

    def probe(self, command=None):
        capability = super().probe(command)
        capability.max_turns = False
        capability.budget = False
        capability.timeout = True
        capability.flags = {
            "output_format_json": True,
            "always_approve": True,
            "explicit_cwd": True,
            "reasoning_effort": True,
            "custom_model_entry": True,
        }
        return capability

    def build_env(self, workspace: Path, config: ArenaConfig) -> dict[str, str]:
        env = super().build_env(workspace, config)
        # Grok's headless mode otherwise aborts a long high-effort task after
        # 300s without model output, even when Arena's own worker timeout has
        # not expired.  That internal retry deadline killed a real high-effort
        # run while it was still producing a valid long answer.  Keep the
        # external Arena timeout as the single deadline for this worker.
        env["GROK_HEADLESS_RETRY_DEADLINE_SECS"] = "0"
        return env

    def build_argv(self, workspace: Path, config: ArenaConfig, workspace_type: str) -> list[str]:
        argv = [
            self.command_for(config),
            "-p",
            TASK_PROMPT,
            "--output-format",
            "json",
            # Headless agentic runs approve every tool call up front; denied
            # actions would otherwise stall the worker waiting for input.
            "--always-approve",
            "--cwd",
            str(workspace),
        ]
        argv.extend(self.model_args(config))
        return argv

    def parse_output(self, stdout: str) -> Envelope:
        # --output-format json emits one JSON document; tolerate a leading BOM
        # the way Windows CLIs (PowerShell) can produce it.
        text_utf8 = stdout.lstrip("﻿").strip()
        try:
            data = json.loads(text_utf8 or stdout)
        except json.JSONDecodeError:
            # Fall back to plain text output when JSON parsing fails.
            text = stdout.strip()
            return Envelope(
                status="SUCCESS" if text else "FAILED",
                final_message=text,
                reason="" if text else "no_final_message",
            )
        if not isinstance(data, dict):
            # CR-026: a valid JSON non-object must fail closed, not crash.
            return Envelope(status="FAILED", reason="invalid_json")
        raw_status = str(data.get("status") or data.get("success") or "").upper()
        event_type = str(data.get("type") or "").lower()
        text = str(data.get("text") or data.get("response") or "")
        error_text = str(data.get("error") or "")
        if event_type == "error" and not error_text:
            error_text = str(data.get("message") or "grok_error")
        denied = data.get("denied_actions") or []
        # CR-026: auth keywords are scanned only when the answer is NOT a clean
        # success (non-success status, a non-empty error or an error event).
        # Normal successful business prose — even when it QUOTES "authentication
        # required" — must never block the run.
        auth_gate = (
            raw_status not in {"SUCCESS", "TRUE", "OK"}
            or bool(error_text)
            or event_type == "error"
        )
        auth_signal = " ".join((text, error_text)).lower() if auth_gate else ""
        if auth_gate and any(
            word in auth_signal
            for word in (
                "authentication required",
                "login required",
                "not authenticated",
                "authentication failed",
                "api key",
            )
        ):
            status = "BLOCKED"
            reason = "authentication_required"
        elif error_text or event_type == "error":
            status = "BLOCKED" if any(
                word in error_text.lower()
                for word in ("permission denied", "approval required", "not allowed")
            ) else "FAILED"
            cause = re.search(r'"error_kind"\s*:\s*"([^"]+)"', error_text)
            reason = (f"{cause.group(1)}: {error_text}" if cause else error_text)[:240]
            if not text:
                text = error_text
        elif denied:
            # Mirrors the opencode/agy adapters: a denied tool call does not
            # invalidate delivered work when the agent still reports success.
            if raw_status in {"SUCCESS", "TRUE", "OK"}:
                status = "SUCCESS"
                reason = f"permission_denied_recovered: {denied[-1]}"
            else:
                status = "BLOCKED"
                reason = "permission_denied"
        elif text:
            status = "SUCCESS"
            reason = ""
        else:
            status = "FAILED"
            reason = "no_final_message"
        return Envelope(
            status=status,
            final_message=text,
            reason=reason,
            denied_actions=denied,
            structured_output=data.get("structured_output"),
        )
