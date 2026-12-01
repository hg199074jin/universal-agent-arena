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
        ]
        if config.agents.get(self.name) and config.agents[self.name].command:
            argv.extend(["--opencode-bin", config.agents[self.name].command])
        argv.extend(self.model_args(config))
        return argv

    def parse_output(self, stdout: str) -> Envelope:
        messages: list[str] = []
        blocked = False
        reason = ""
        for line in stdout.splitlines():
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if event.get("type") == "text":
                messages.append(str((event.get("part") or {}).get("text") or ""))
            if event.get("type") == "error":
                blocked = True
                reason = str((event.get("error") or {}).get("message") or "opencode_error")
            if event.get("type") == "tool_use":
                state = (event.get("part") or {}).get("state") or {}
                text = str(state.get("error") or "").lower()
                if state.get("status") == "error" and any(word in text for word in ("denied", "permission", "not allowed")):
                    blocked = True
                    reason = text
        status = "BLOCKED" if blocked else ("SUCCESS" if messages else "FAILED")
        return Envelope(
            status=status,
            final_message=messages[-1] if messages else "",
            reason=reason or ("" if messages else "no_final_message"),
        )
