from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..config import ArenaConfig
from .base import BaseAdapter, Envelope, TASK_PROMPT


class CodexAdapter(BaseAdapter):
    name = "codex"
    command = "codex"

    def probe(self, command=None):
        capability = super().probe(command)
        capability.max_turns = False
        capability.budget = False
        capability.timeout = False
        capability.flags = {
            "json": True,
            "output_last_message": True,
            "output_schema": True,
            "skip_git_repo_check": True,
            "workspace_write": True,
            "yolo_hidden_parser": True,
        }
        return capability

    def effort_args(self, config: ArenaConfig, effort: str) -> list[str]:
        return ["-c", f'model_reasoning_effort="{effort}"']

    def build_argv(self, workspace: Path, config: ArenaConfig, workspace_type: str) -> list[str]:
        argv = [
            self.command_for(config),
            "exec",
            TASK_PROMPT,
            "--json",
            "--output-last-message",
            "output/last-message.txt",
            "--sandbox",
            "workspace-write",
            "-c",
            'approval_policy="never"',
            "--ephemeral",
        ]
        if workspace_type == "Document":
            argv.append("--skip-git-repo-check")
        argv.extend(self.model_args(config))
        return argv

    def parse_output(self, stdout: str) -> Envelope:
        messages: list[str] = []
        usage: dict[str, Any] | None = None
        blocked = False
        reason = ""
        session_id = None
        for line in stdout.splitlines():
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(event, dict):
                # CR-026: a non-object JSON line (number/string) carries no
                # protocol event — skip it instead of crashing on .get().
                continue
            event_type = event.get("type")
            if event_type in {"session", "thread.started"}:
                session_id = event.get("id") or event.get("thread_id") or session_id
            item = event.get("item") or {}
            if event_type == "item.completed" and item.get("type") == "agent_message":
                messages.append(str(item.get("text") or ""))
            if event_type == "item.completed" and item.get("type") == "error":
                text = str(item.get("message") or "")
                reason = text or reason
                if any(word in text.lower() for word in ("auth", "permission", "approval", "login")):
                    blocked = True
            if event_type == "turn.completed":
                usage = event.get("usage")
        status = "BLOCKED" if blocked else ("SUCCESS" if messages else "FAILED")
        return Envelope(
            status=status,
            final_message=messages[-1] if messages else "",
            reason=reason or ("" if messages else "no_final_message"),
            usage=usage,
            session_id=session_id,
        )
