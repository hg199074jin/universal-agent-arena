from __future__ import annotations

import json
from pathlib import Path

from ..config import ArenaConfig
from .base import BaseAdapter, Envelope, TASK_PROMPT


class ClaudeAdapter(BaseAdapter):
    name = "claude"
    command = "claude"

    def probe(self, command=None):
        capability = super().probe(command)
        capability.max_turns = True
        capability.budget = True
        capability.timeout = False
        capability.flags = {
            "permission_prompts_none": True,
            "output_format_json": True,
            "json_schema": True,
            "restricted_tools": True,
        }
        return capability

    def build_argv(self, workspace: Path, config: ArenaConfig, workspace_type: str) -> list[str]:
        argv = [
            self.command_for(config),
            "-p",
            TASK_PROMPT,
            "--output-format",
            "json",
            "--permission-mode",
            "dontAsk",
            "--permission-prompts",
            "none",
            "--tools",
            "Read,Write,Bash",
            "--allowedTools",
            "Read,Write,Bash",
            "--no-session-persistence",
            "--strict-mcp-config",
            "--disable-slash-commands",
        ]
        if config.max_turns is not None:
            argv.extend(["--max-turns", str(config.max_turns)])
        if config.max_budget_usd is not None:
            argv.extend(["--max-budget-usd", str(config.max_budget_usd)])
        argv.extend(self.model_args(config))
        return argv

    def parse_output(self, stdout: str) -> Envelope:
        try:
            data = json.loads(stdout)
        except json.JSONDecodeError:
            return Envelope(status="FAILED", reason="invalid_json")
        if not isinstance(data, dict):
            # CR-026: a valid JSON non-object (null/list/number) must fail
            # closed like invalid JSON, not crash the worker thread.
            return Envelope(status="FAILED", reason="invalid_json")
        model = None
        provider = None
        for metadata in (data.get("modelUsage") or {}).values():
            model = metadata.get("canonicalModel")
            provider = metadata.get("provider")
            break
        is_error = bool(data.get("is_error"))
        subtype = str(data.get("subtype") or data.get("terminal_reason") or "")
        status = "FAILED" if is_error else "SUCCESS"
        return Envelope(
            status=status,
            final_message=str(data.get("result") or ""),
            reason=subtype,
            usage=data.get("usage"),
            model=model,
            provider=provider,
            structured_output=data.get("structured_output"),
            denied_actions=data.get("permission_denials") or [],
        )
