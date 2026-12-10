from __future__ import annotations

import json
from pathlib import Path

from ..config import ArenaConfig
from .base import BaseAdapter, Envelope, TASK_PROMPT


class GrokAdapter(BaseAdapter):
    """Grok CLI worker (xAI shell, native PE binary on Windows).

    Connects through the local Magpie gateway via the model entry pinned in
    ~/.grok/config.toml: magpie/grok/grok-4.7 -> http://127.0.0.1:3425/v1.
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
        raw_status = str(data.get("status") or data.get("success") or "").upper()
        text = str(data.get("text") or data.get("response") or "")
        error_text = str(data.get("error") or "")
        denied = data.get("denied_actions") or []
        auth_signal = " ".join((text, error_text)).lower()
        if any(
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
        elif error_text:
            status = "BLOCKED"
            reason = error_text[:200]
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