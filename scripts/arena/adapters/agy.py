from __future__ import annotations

import json
from pathlib import Path

from ..config import ArenaConfig
from .base import BaseAdapter, Envelope, TASK_PROMPT

AGY_ALLOWED_COMMANDS = [
    "command(printf)",
    "command(cat)",
    "command(rg)",
    "command(ls)",
    "command(find)",
    "command(mkdir)",
    "command(python3)",
    "command(git)",
    "command(node)",
    "command(npm)",
    "command(pytest)",
    "command(unittest)",
    "command(sed)",
    "command(awk)",
    "command(head)",
    "command(tail)",
    "command(wc)",
    "command(sort)",
    "command(uniq)",
    "command(diff)",
    "command(which)",
    "command(pwd)",
    "command(echo)",
    "command(true)",
]


class AgyAdapter(BaseAdapter):
    name = "agy"
    command = "agy"

    def probe(self, command=None):
        capability = super().probe(command)
        capability.max_turns = False
        capability.budget = False
        capability.timeout = True
        capability.flags = {
            "output_format_json": True,
            "json_schema": True,
            "print_timeout": True,
            "sandbox": True,
            "accept_edits": True,
            "session_command_allowlist": True,
        }
        return capability

    def build_argv(self, workspace: Path, config: ArenaConfig, workspace_type: str) -> list[str]:
        argv = [
            self.command_for(config),
            "-p",
            TASK_PROMPT,
            "--output-format",
            "json",
            "--print-timeout",
            f"{config.timeouts.agent}s",
            "--mode",
            "accept-edits",
            "--sandbox",
            "--disable-slash-commands",
            "--settings",
            json.dumps({"permissions": {"allow": AGY_ALLOWED_COMMANDS}}, separators=(",", ":")),
        ]
        argv.extend(self.model_args(config))
        return argv

    def parse_output(self, stdout: str) -> Envelope:
        try:
            data = json.loads(stdout)
        except json.JSONDecodeError:
            return Envelope(status="FAILED", reason="invalid_json")
        if not isinstance(data, dict):
            # CR-026: a valid JSON non-object must fail closed, not crash.
            return Envelope(status="FAILED", reason="invalid_json")
        raw_status = str(data.get("status") or "").upper()
        response = str(data.get("response") or "")
        error_text = str(data.get("error") or "")
        finished = str(data.get("finished_reason") or "")
        denied = data.get("denied_actions") or []
        # CR-026: auth keywords are scanned only when the answer is NOT a clean
        # success (non-SUCCESS status, a non-empty error or finished_reason).
        # Normal successful business prose — even when it QUOTES "authentication
        # required" — must never block the run.
        auth_gate = raw_status != "SUCCESS" or bool(error_text) or bool(finished)
        auth_signal = " ".join((response, error_text, finished)).lower() if auth_gate else ""
        if raw_status == "WAITING" or "waiting" in raw_status.lower():
            status = "BLOCKED"
            reason = "waiting"
        elif auth_gate and any(
            word in auth_signal
            for word in (
                "authentication required",
                "login required",
                "not authenticated",
                "authentication failed",
                "authentication timed out",
            )
        ):
            status = "BLOCKED"
            reason = "authentication_required"
        elif denied:
            # A denied tool call does not invalidate delivered work: mirror the
            # opencode adapter and mark it recovered when the agent reports success.
            if raw_status == "SUCCESS":
                status = "SUCCESS"
                reason = f"permission_denied_recovered: {denied[-1]}"
            else:
                status = "BLOCKED"
                reason = "permission_denied"
        else:
            status = "SUCCESS" if raw_status == "SUCCESS" else "FAILED"
            reason = raw_status.lower()
        return Envelope(
            status=status,
            final_message=response or error_text,
            reason=reason,
            usage=data.get("usage"),
            structured_output=data.get("structured_output"),
            denied_actions=denied,
        )
