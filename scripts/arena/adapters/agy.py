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
        raw_status = str(data.get("status") or "").upper()
        response = str(data.get("response") or "")
        denied = data.get("denied_actions") or []
        if raw_status == "WAITING" or "waiting" in raw_status.lower():
            status = "BLOCKED"
            reason = "waiting"
        elif any(word in response.lower() for word in ("authentication required", "login required", "not authenticated")):
            status = "BLOCKED"
            reason = "authentication"
        elif denied:
            status = "BLOCKED"
            reason = "permission_denied"
        else:
            status = "SUCCESS" if raw_status == "SUCCESS" else "FAILED"
            reason = raw_status.lower()
        return Envelope(
            status=status,
            final_message=response,
            reason=reason,
            usage=data.get("usage"),
            structured_output=data.get("structured_output"),
            denied_actions=denied,
        )
