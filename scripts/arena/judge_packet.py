from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
from pathlib import Path
from typing import Any

from .manifest import Run


class JudgePacketError(RuntimeError):
    pass


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text)
    tmp.chmod(0o600)
    os.replace(tmp, path)


def _sanitize_text(text: str, identities: list[str], paths: list[str]) -> tuple[str, bool]:
    risk = False
    for identity in identities:
        if identity and re.search(re.escape(identity), text, re.IGNORECASE):
            risk = True
            text = re.sub(re.escape(identity), "[redacted]", text, flags=re.IGNORECASE)
    for path in paths:
        if path and path in text:
            risk = True
            text = text.replace(path, "[redacted-path]")
    text = re.sub(r"^Co-Authored-By:.*$", "", text, flags=re.MULTILINE | re.IGNORECASE)
    text = re.sub(r"refs/heads/[A-Za-z0-9._/-]+", "[redacted-branch]", text)
    text = re.sub(r"(?<![\w])/(?:Users|Volumes|private|var|tmp|home)/[^\s\"'<>]+", "[redacted-absolute-path]", text)
    text = re.sub(r"[A-Za-z]:\\[^\s\"'<>]+", "[redacted-windows-path]", text)
    return text, risk


def _sanitize_json(value: Any, identities: list[str], paths: list[str]) -> tuple[Any, bool]:
    risk = False
    if isinstance(value, dict):
        output = {}
        for key, child in value.items():
            clean_key, key_risk = _sanitize_text(str(key), identities, paths)
            risk = risk or key_risk
            output[clean_key], child_risk = _sanitize_json(child, identities, paths)
            risk = risk or child_risk
        return output, risk
    if isinstance(value, list):
        output = []
        for child in value:
            clean, child_risk = _sanitize_json(child, identities, paths)
            output.append(clean)
            risk = risk or child_risk
        return output, risk
    if isinstance(value, str):
        return _sanitize_text(value, identities, paths)
    return value, risk


def build_judge_packet(run: Run, root: str | Path) -> Path:
    eligible = [worker_id for worker_id, worker in run.manifest["workers"].items() if worker.get("eligible")]
    if not eligible:
        raise JudgePacketError("no eligible candidates")
    shuffled = list(eligible)
    secrets.SystemRandom().shuffle(shuffled)
    blind_map = {chr(ord("A") + index): worker_id for index, worker_id in enumerate(shuffled)}
    _atomic_write(run.run_dir / "blind-map.json", json.dumps(blind_map, indent=2, sort_keys=True) + "\n")
    identities = list(run.manifest["workers"]) + ["Claude Code", "Codex", "Antigravity", "OpenCode"]
    paths = [str(run.run_dir), str(run.manifest.get("source_root") or "")]
    for worker in run.manifest["workers"].values():
        if worker.get("cwd"):
            paths.append(str(worker["cwd"]))
    packet = run.run_dir / "judge" / "packet"
    packet.mkdir(parents=True, exist_ok=True, mode=0o700)
    residual_risk = False
    index = ["# Judge Packet", "", "## Task", "", (run.run_dir / "task.md").read_text(), "", "## Candidates", ""]
    for slot, worker_id in blind_map.items():
        candidate_dir = packet / f"candidate-{slot}"
        candidate_dir.mkdir(exist_ok=True, mode=0o700)
        source_dir = run.run_dir / "workers" / worker_id
        for filename in ["result.json", "result.md", "diff.patch", "test-changes.patch"]:
            source = source_dir / filename
            if not source.exists() and filename in {"result.json", "result.md"}:
                source = source_dir / "snapshot" / filename
            if source.exists():
                text = source.read_text(errors="replace")
                clean, risk = _sanitize_text(text, identities, paths)
                residual_risk = residual_risk or risk
                _atomic_write(candidate_dir / filename, clean)
        verification = source_dir / "verification" / "verification.json"
        if verification.exists():
            data = json.loads(verification.read_text())
            clean, risk = _sanitize_json(data, identities, paths)
            residual_risk = residual_risk or risk
            _atomic_write(candidate_dir / "verification.json", json.dumps(clean, indent=2, ensure_ascii=False) + "\n")
        index.append(f"- candidate-{slot}: result.json, result.md, verification.json when present")
    input_manifest = run.manifest.get("input_manifest") or {}
    _atomic_write(packet / "input-manifest.json", json.dumps(input_manifest, indent=2, ensure_ascii=False) + "\n")
    _atomic_write(packet / "task.md", (run.run_dir / "task.md").read_text())
    _atomic_write(packet / "index.md", "\n".join(index) + "\n")
    baseline = run.run_dir / "judge" / "baseline.md"
    if not baseline.exists():
        _atomic_write(baseline, "# Baseline\n\nRecord the task, acceptance criteria, independently read scope, and preliminary judgment before reading candidates.\n")
    hashes = {}
    for path in sorted(packet.rglob("*")):
        if path.is_file():
            hashes[path.relative_to(packet).as_posix()] = _sha256(path)
    _atomic_write(run.run_dir / "judge" / "packet-hash.json", json.dumps(hashes, indent=2, sort_keys=True) + "\n")
    run.manifest["judge_packet"] = str(packet)
    run.manifest["blind_compromised"] = residual_risk
    run.save_manifest()
    run.save_public_status()
    return packet


def freeze_verdict(run: Run, verdict_text: str, scorecard: dict[str, Any]) -> None:
    judge = run.run_dir / "judge"
    freeze_path = judge / "freeze.json"
    if freeze_path.exists():
        raise JudgePacketError("verdict is already frozen; revision requires a new versioned record")
    _atomic_write(judge / "verdict.md", verdict_text)
    _atomic_write(judge / "scorecard.json", json.dumps(scorecard, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    freeze = {
        "verdict_sha256": _sha256(judge / "verdict.md"),
        "scorecard_sha256": _sha256(judge / "scorecard.json"),
        "packet_hash_sha256": _sha256(judge / "packet-hash.json"),
    }
    _atomic_write(freeze_path, json.dumps(freeze, indent=2, sort_keys=True) + "\n")


def _load_run(root: str | Path, run_id: str) -> Run:
    from .runner import load_run

    return load_run(root, run_id)


def reveal(root: str | Path, run_id: str) -> dict[str, Any]:
    run = _load_run(root, run_id)
    judge = run.run_dir / "judge"
    freeze_path = judge / "freeze.json"
    if not freeze_path.exists():
        raise JudgePacketError("verdict and scorecard are not frozen")
    freeze = json.loads(freeze_path.read_text())
    if freeze["verdict_sha256"] != _sha256(judge / "verdict.md"):
        raise JudgePacketError("verdict hash mismatch")
    if freeze["scorecard_sha256"] != _sha256(judge / "scorecard.json"):
        raise JudgePacketError("scorecard hash mismatch")
    if freeze["packet_hash_sha256"] != _sha256(judge / "packet-hash.json"):
        raise JudgePacketError("packet hash mismatch")
    blind_map = json.loads((run.run_dir / "blind-map.json").read_text())
    return {
        "run_id": run_id,
        "mapping": blind_map,
        "quorum": run.manifest.get("quorum"),
        "blind_compromised": run.manifest.get("blind_compromised", False),
    }


def verify_evidence(root: str | Path, run_id: str, slot: str, finding_id: str) -> dict[str, Any]:
    run = _load_run(root, run_id)
    blind_map = json.loads((run.run_dir / "blind-map.json").read_text())
    if slot not in blind_map:
        raise JudgePacketError("unknown anonymous slot")
    worker_id = blind_map[slot]
    result_path = run.run_dir / "workers" / worker_id / "result.json"
    if not result_path.exists():
        result_path = run.run_dir / "workers" / worker_id / "snapshot" / "result.json"
    if not result_path.exists():
        raise JudgePacketError("candidate result is unavailable")
    result = json.loads(result_path.read_text())
    finding = next((item for item in result.get("findings", []) if item.get("finding_id") == finding_id), None)
    if finding is None:
        raise JudgePacketError("finding not found")
    checks = []
    overall = "verified"
    for evidence in finding.get("evidence_refs", []):
        relative = evidence["relative_path"]
        if run.manifest["workspace_type"] == "Document":
            source = Path(run.manifest["source_root"]) / relative.removeprefix("input/")
        else:
            source = run.run_dir / "workers" / worker_id / "snapshot" / relative
        if not source.exists():
            checks.append({"relative_path": relative, "status": "unresolved", "reason": "file_missing"})
            overall = "unresolved"
            continue
        text = source.read_text(errors="replace")
        excerpt = str(evidence.get("excerpt_or_value") or "")
        matched = bool(excerpt and excerpt in text)
        checks.append({"relative_path": relative, "locator": evidence.get("locator"), "status": "verified" if matched else "rejected", "excerpt_matched": matched})
        if not matched and overall == "verified":
            overall = "rejected"
    if not checks:
        overall = "unresolved"
    return {"slot": slot, "finding_id": finding_id, "status": overall, "checks": checks}
