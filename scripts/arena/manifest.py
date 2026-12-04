from __future__ import annotations

import json
import os
import secrets
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import ArenaConfig, default_config


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _atomic_write_json(path: Path, data: dict[str, Any], mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        if hasattr(os, "fchmod"):  # POSIX-only; Windows file access is governed by ACLs
            os.fchmod(fd, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, ensure_ascii=False, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass
        raise


@dataclass
class Run:
    run_dir: Path
    manifest_path: Path
    public_status_path: Path
    progress_map_path: Path
    manifest: dict[str, Any]
    slot_to_worker: dict[str, str] = field(default_factory=dict)

    def save_manifest(self) -> None:
        self.manifest["updated_at"] = _now()
        _atomic_write_json(self.manifest_path, self.manifest, 0o600)

    def save_public_status(self) -> None:
        _atomic_write_json(self.public_status_path, self.public_status(), 0o600)

    def public_status(self) -> dict[str, Any]:
        workers = {}
        for slot, worker_id in sorted(self.slot_to_worker.items()):
            private = self.manifest["workers"].get(worker_id, {})
            workers[slot] = {
                "status": private.get("status", "PENDING"),
                "eligible": private.get("eligible"),
                "updated_at": private.get("updated_at"),
            }
        return {
            "schema_version": "1.0",
            "run_id": self.manifest["run_id"],
            "race_type": self.manifest["race_type"],
            "workspace_type": self.manifest["workspace_type"],
            "review_depth": self.manifest["review_depth"],
            "state": self.manifest["state"],
            "run_state": self.manifest.get("run_state", "CREATED"),
            "blind_state": self.manifest.get("blind_state", "SEALED"),
            "heartbeat": self.manifest.get("heartbeat", 0),
            "workers": workers,
            "judge_packet_ready": bool(self.manifest.get("judge_packet")),
            "quorum": self.manifest.get("quorum"),
            "blind_compromised": bool(self.manifest.get("blind_compromised", False)),
            "updated_at": self.manifest.get("updated_at"),
        }


def create_run(
    root: str | Path,
    task_sha256: str,
    workspace_type: str,
    config: ArenaConfig | None = None,
    race_type: str | None = None,
    review_depth: str | None = None,
) -> Run:
    config = config or default_config()
    config.validate()
    run_id = f"{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:8]}"
    run_dir = Path(root) / "runs" / run_id
    run_dir.mkdir(parents=True, mode=0o700)
    os.chmod(run_dir, 0o700)
    worker_ids = [name for name, agent in config.agents.items() if agent.enabled]
    slots = [chr(ord("A") + index) for index in range(len(worker_ids))]
    shuffled = list(worker_ids)
    secrets.SystemRandom().shuffle(shuffled)
    slot_to_worker = dict(zip(slots, shuffled))
    now = _now()
    create_key = f"create:{run_id}"
    manifest = {
        "schema_version": "1.0",
        "run_id": run_id,
        "created_at": now,
        "updated_at": now,
        "task_sha256": task_sha256,
        "race_type": race_type or config.race_type,
        "workspace_type": workspace_type,
        "review_depth": review_depth or config.review_depth,
        "state": "CREATED",
        "run_state": "CREATED",
        "blind_state": "SEALED",
        "create_key": create_key,
        "heartbeat": 0,
        "config": config.to_dict(),
        "permission_profile": config.permission_profile,
        "workers": {
            worker_id: {
                "status": "PENDING",
                "eligible": None,
                "created_at": now,
                "updated_at": now,
            }
            for worker_id in worker_ids
        },
        # Phase C: strategy + plan fingerprint + versioned escalations.
        "strategy": "race",
        "execution_plan": None,
        "escalations": [],
        "timings": {},
        "artifacts": {},
        "integrity_events": [],
        "model_diversity": "unverified",
    }
    run = Run(
        run_dir=run_dir,
        manifest_path=run_dir / "manifest.json",
        public_status_path=run_dir / "public-status.json",
        progress_map_path=run_dir / "progress-map.json",
        manifest=manifest,
        slot_to_worker=slot_to_worker,
    )
    run.save_manifest()
    _atomic_write_json(run.progress_map_path, slot_to_worker, 0o600)
    run.save_public_status()
    from .runtime.lifecycle import create_initial_event

    create_initial_event(
        run,
        task_sha256=task_sha256,
        workspace_type=workspace_type,
        race_type=manifest["race_type"],
        requested_workers=len(worker_ids),
    )
    return run


def update_worker_status(run: Run, worker_id: str, status: str, **fields: Any) -> None:
    if worker_id not in run.manifest["workers"]:
        raise KeyError(worker_id)
    worker = run.manifest["workers"][worker_id]
    worker.update({"status": status, "updated_at": _now(), **fields})
    run.save_manifest()
    run.save_public_status()


def update_public_status(run: Run, state: str | None = None, **fields: Any) -> None:
    if state is not None:
        run.manifest["state"] = state
    run.manifest.update(fields)
    run.manifest["heartbeat"] = int(run.manifest.get("heartbeat", 0)) + 1
    run.manifest["updated_at"] = _now()
    run.save_manifest()
    run.save_public_status()
