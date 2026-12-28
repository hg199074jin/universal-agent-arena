from __future__ import annotations

from pathlib import Path

from ..config import ArenaConfig
from .base import TASK_PROMPT
from .pi import PiAdapter


class StepCodeAdapter(PiAdapter):
    """StepCode's native StepFun harness, using Pi-compatible JSONL print mode."""

    name = "stepcode"
    command = "stepcode"

    def build_argv(self, workspace: Path, config: ArenaConfig, workspace_type: str) -> list[str]:
        argv = self._entry_argv(config) + [
            "--print",
            "--mode",
            "json",
            "--no-session",
            "--no-extensions",
            "--no-skills",
            "--no-context-files",
        ]
        argv.extend(self._model_args(config))
        effort = self.selected_effort(config)
        if effort:
            argv.extend(["--thinking", effort])
        argv.extend([
            "--cwd", str(workspace),
            "--approval-mode", "auto",
            "--non-interactive-approval", "allow",
            "--tools", "read,bash,edit,write",
            TASK_PROMPT,
        ])
        return argv
