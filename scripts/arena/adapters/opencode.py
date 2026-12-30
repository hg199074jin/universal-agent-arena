from __future__ import annotations

import json
import sys
from pathlib import Path

from ..config import ArenaConfig
from .base import BaseAdapter, Envelope, TASK_PROMPT


class OpenCodeAdapter(BaseAdapter):
    name = "opencode"
    command = "opencode"

    def probe(self, command=None):
        capability = super().probe(command)
        capability.max_turns = False
        capability.budget = False
        capability.timeout = False
        capability.flags = {
            "json": True,
            "auto": True,
            "private_server": True,
            "explicit_pwd_required": True,
            "project_permissions": True,
        }
        return capability

    def model_args(self, config: ArenaConfig) -> list[str]:
        model = self.selected_model(config)
        if not model:
            return []
        # opencode expresses reasoning effort as a model variant: provider/model#variant.
        effort = self.selected_effort(config)
        spec = f"{model}#{effort}" if effort else model
        return ["--model", spec]

    def build_argv(self, workspace: Path, config: ArenaConfig, workspace_type: str) -> list[str]:
        helper = Path(__file__).resolve().parents[1] / "opencode_worker.py"
        argv = [
            sys.executable,
            "-I",
            str(helper),
            TASK_PROMPT,
            "--format",
            "json",
            "--auto",
            # Always pass the resolved path: Windows CreateProcess only appends
            # .exe, so a bare "opencode" never finds the npm .cmd shim.
            "--opencode-bin",
            self.command_for(config),
        ]
        argv.extend(self.model_args(config))
        return argv

    def parse_output(self, stdout: str) -> Envelope:
        messages: list[str] = []
        denial_reasons: list[str] = []
        hard_error = ""
        for line in stdout.splitlines():
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(event, dict):
                # CR-026: a non-object JSON line carries no protocol event.
                continue
            if event.get("type") == "text":
                messages.append(str((event.get("part") or {}).get("text") or ""))
            if event.get("type") == "error":
                hard_error = str((event.get("error") or {}).get("message") or "opencode_error")
            if event.get("type") == "tool_use":
                state = (event.get("part") or {}).get("state") or {}
                text = str(state.get("error") or "").lower()
                if state.get("status") == "error" and any(word in text for word in ("denied", "permission", "not allowed")):
                    denial_reasons.append(text)
        if hard_error:
            status = "BLOCKED"
            reason = hard_error
        elif messages:
            status = "SUCCESS"
            reason = f"permission_denied_recovered: {denial_reasons[-1]}" if denial_reasons else ""
        elif denial_reasons:
            status = "BLOCKED"
            reason = denial_reasons[-1]
        else:
            status = "FAILED"
            reason = "no_final_message"
        return Envelope(
            status=status,
            final_message=messages[-1] if messages else "",
            reason=reason,
            denied_actions=denial_reasons,
        )
