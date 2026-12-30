from __future__ import annotations

import hashlib
import json
import os
import re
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
    tmp.write_text(text, encoding="utf-8", newline="\n")
    tmp.chmod(0o600)
    os.replace(tmp, path)


def _sanitize_text(text: str, identities: list[str], paths: list[str], redact_identities: bool = True) -> tuple[str, bool]:
    risk = False
    for identity in identities:
        if identity and re.search(rf"\b{re.escape(identity)}\b", text, re.IGNORECASE):
            risk = True
            if redact_identities:
                text = re.sub(rf"\b{re.escape(identity)}\b", "[redacted]", text, flags=re.IGNORECASE)
    for path in paths:
        if path and path in text:
            risk = True
            text = text.replace(path, "[redacted-path]")
    text = re.sub(r"^Co-Authored-By:.*$", "", text, flags=re.MULTILINE | re.IGNORECASE)
    text = re.sub(r"refs/heads/[A-Za-z0-9._/-]+", "[redacted-branch]", text)
    text = re.sub(r"(?<![\w])/(?:Users|Volumes|private|var|tmp|home|opt|etc|srv|mnt|root|data)/[^\s\"'<>]+", "[redacted-absolute-path]", text)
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
    eligible = {worker_id for worker_id, worker in run.manifest["workers"].items() if worker.get("eligible")}
    if not eligible:
        raise JudgePacketError("no eligible candidates")
    # Stable public slots (B06/T07): reuse the creation-time slot mapping; the
    # judge packet must never reshuffle identities across the run.
    blind_map = {
        slot: worker_id
        for slot, worker_id in sorted(run.slot_to_worker.items())
        if worker_id in eligible
    }
    if not blind_map:
        blind_map = {chr(ord("A") + index): worker_id for index, worker_id in enumerate(sorted(eligible))}
    _atomic_write(run.run_dir / "blind-map.json", json.dumps(blind_map, indent=2, sort_keys=True) + "\n")
    # CR-030: every registered adapter's display/product name must be in the
    # redaction list — a packet built for a grok/pi/stepcode run leaked those
    # names because only the four launch adapters were listed.
    identities = list(run.manifest["workers"]) + [
        "Claude Code", "Codex", "Antigravity", "OpenCode", "Grok CLI", "Pi", "StepCode",
    ]
    paths = [str(run.run_dir), str(run.manifest.get("source_root") or "")]
    try:
        runtime = json.loads((run.run_dir / "worker-runtime.json").read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        runtime = {"workers": []}
    for worker in runtime.get("workers", []):
        if worker.get("cwd"):
            paths.append(str(worker["cwd"]))
    packet = run.run_dir / "judge" / "packet"
    packet.mkdir(parents=True, exist_ok=True, mode=0o700)
    residual_risk = False
    index = ["# Judge Packet", "", "## Task", "", (run.run_dir / "task.md").read_text(encoding="utf-8"), "", "## Candidates", ""]
    for slot, worker_id in blind_map.items():
        candidate_dir = packet / f"candidate-{slot}"
        candidate_dir.mkdir(exist_ok=True, mode=0o700)
        source_dir = run.run_dir / "workers" / worker_id
        for filename in ["result.json", "result.md", "diff.patch", "test-changes.patch"]:
            source = source_dir / filename
            if not source.exists() and filename in {"result.json", "result.md"}:
                source = source_dir / "snapshot" / filename
            if not source.exists() and filename in {"result.json", "result.md"}:
                source = source_dir / "snapshot" / "output" / filename
            if source.exists():
                text = source.read_text(errors="replace", encoding="utf-8")
                clean, risk = _sanitize_text(text, identities, paths, redact_identities=not filename.endswith(".patch"))
                residual_risk = residual_risk or risk
                _atomic_write(candidate_dir / filename, clean)
        verification = source_dir / "verification" / "verification.json"
        if verification.exists():
            data = json.loads(verification.read_text(encoding="utf-8"))
            for raw_key in ("stdout_tail", "stderr_tail"):
                data.pop(raw_key, None)
            clean, risk = _sanitize_json(data, identities, paths)
            residual_risk = residual_risk or risk
            _atomic_write(candidate_dir / "verification.json", json.dumps(clean, indent=2, ensure_ascii=False) + "\n")
        index.append(f"- candidate-{slot}: result.json, result.md, verification.json when present")
    raw_manifest = run.manifest.get("input_manifest") or {}
    clean_manifest, manifest_risk = _sanitize_json(raw_manifest, identities, paths)
    residual_risk = residual_risk or manifest_risk
    _atomic_write(packet / "input-manifest.json", json.dumps(clean_manifest, indent=2, ensure_ascii=False) + "\n")
    raw_task, task_risk = _sanitize_text((run.run_dir / "task.md").read_text(encoding="utf-8"), identities, paths)
    residual_risk = residual_risk or task_risk
    _atomic_write(packet / "task.md", raw_task)
    index_text = "\n".join(index)
    index_clean, index_risk = _sanitize_text(index_text, identities, paths)
    _atomic_write(packet / "index.md", index_clean + "\n")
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
    from .runtime import lifecycle

    lifecycle.transition_if(run, "VERIFYING", "JUDGING", reason="judge_packet_built")
    return packet


def freeze_verdict(run: Run, verdict_text: str, scorecard: dict[str, Any]) -> None:
    judge = run.run_dir / "judge"
    freeze_path = judge / "freeze.json"
    from .runtime import lifecycle
    from .runtime import state as state_machine

    # GA-003: freeze only from the canonical JUDGING state with complete artifacts.
    canonical = lifecycle.canonical_state(run)
    if canonical != "JUDGING":
        raise JudgePacketError(f"freeze refused: run state {canonical} is not JUDGING")
    if not (judge / "packet-hash.json").exists() or not (judge / "packet").is_dir():
        raise JudgePacketError("freeze refused: judge packet artifacts are incomplete")
    if freeze_path.exists():
        raise JudgePacketError("verdict is already frozen; revision requires a new versioned record")
    # BA03 R11a: review strategy requires completed Rule+Evidence review first;
    # a deterministic veto failure cannot be overridden by any vote.
    # BB02 R11b: Deep adds the completed-deep + arbitration precondition.
    strategy = run.manifest.get("strategy") or "race"
    review = run.manifest.get("review") or {}
    if strategy in {"review", "debate"} and not review.get("completed"):
        raise JudgePacketError("REVIEW_INCOMPLETE: review strategy requires completed Rule+Evidence review before freeze")
    if run.manifest.get("review_depth") == "Deep" and strategy in {"review", "debate"}:
        if not review.get("deep", {}).get("completed"):
            raise JudgePacketError("REVIEW_INCOMPLETE: Deep review did not complete before freeze")
        deep_dir = run.run_dir / "review" / "arbitration"
        if not deep_dir.exists() or not any(deep_dir.glob("*.json")):
            raise JudgePacketError("ARBITRATION_PENDING: Deep freeze requires recorded arbitration")
    if review.get("deterministic_failure"):
        raise JudgePacketError("DETERMINISTIC_FAILURE: veto hit cannot be overridden by voting")
    # BB02: Deep verdicts must bind baseline/arbitration/judge hashes BEFORE any
    # artifact is written (a failed binding must not leave a frozen freeze.json).
    rubric_report = run.run_dir / "review" / "report.json"
    checks_summary = run.run_dir / "evidence" / "manifest-summary.json"
    baseline_hash = _baseline_hash(run)
    arbitration_hash = _latest_arbitration_hash(run)
    judge_reviews_hash = _judge_reviews_hash(run)
    if run.manifest.get("review_depth") == "Deep" and strategy in {"review", "debate"}:
        # R11b binds the hashes the Deep review chain PRODUCES (baseline,
        # arbitration, judge reviews). CR-030 (stale comment removed): team/
        # hybrid + Deep is REFUSED at config validation since RC09/CR-013, so
        # this branch only ever executes for review|debate — the old note
        # about Team/Hybrid freezing "with their own bounds" described a
        # configuration that can no longer exist.
        if not (baseline_hash and arbitration_hash and judge_reviews_hash):
            raise JudgePacketError("HASH_BINDING_INCOMPLETE: Deep verdict must bind baseline/arbitration/judge_review hashes")
    if strategy in {"review", "debate"}:
        # F-R01/F-R02: a manifest boolean is a derived VIEW. Freeze re-reads the
        # authoritative review artifacts and the frozen baseline; a hand-edited
        # manifest flag, a missing report or a baseline derived from nothing
        # cannot buy a verdict.
        report_path = run.run_dir / "review" / "report.json"
        if not report_path.exists():
            raise JudgePacketError("REVIEW_INCOMPLETE: no review report artifact exists")
        try:
            report_artifact = json.loads(report_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise JudgePacketError(f"REVIEW_INCOMPLETE: review report is unreadable ({exc})")
        if not isinstance(report_artifact, dict) or not report_artifact.get("completed"):
            raise JudgePacketError("REVIEW_INCOMPLETE: review report did not complete")
        evidence_domain = report_artifact.get("evidence_domain") or {}
        if evidence_domain.get("evaluator_source") in {None, "none"}:
            raise JudgePacketError(
                "REVIEW_INCOMPLETE: no Evidence/Domain evaluator answered the claim set"
            )
        if evidence_domain.get("uncovered_claims"):
            raise JudgePacketError("REVIEW_INCOMPLETE: required claims were never answered")
        baseline_path = run.run_dir / "review" / "baseline" / "baseline.json"
        if not baseline_path.exists():
            raise JudgePacketError("REVIEW_INCOMPLETE: no frozen baseline exists")
        try:
            baseline_artifact = json.loads(baseline_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise JudgePacketError(f"REVIEW_INCOMPLETE: frozen baseline is unreadable ({exc})")
        if int(baseline_artifact.get("schema_version") or 0) < 2:
            raise JudgePacketError(
                "REVIEW_INCOMPLETE: baseline carries hashes only (schema_version < 2)"
            )
        # ANY incomplete baseline blocks the verdict, not only the
        # no-frozen-evidence case: "incomplete:no_verified_fact" and friends mean
        # the baseline established nothing, so a verdict grounded on it would be
        # grounded on nothing (10 §4: 无真实输入 hash/证据内容不能仅存空值标 PASS).
        content_status = str(baseline_artifact.get("content_status") or "")
        if content_status != "complete":
            raise JudgePacketError(
                "REVIEW_INCOMPLETE: baseline content is not complete "
                f"(content_status={content_status or 'missing'})"
            )
    state_machine.validate_run_transition(canonical, "VERDICT_FROZEN")
    _atomic_write(judge / "verdict.md", verdict_text)
    _atomic_write(judge / "scorecard.json", json.dumps(scorecard, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    freeze = {
        "verdict_sha256": _sha256(judge / "verdict.md"),
        "scorecard_sha256": _sha256(judge / "scorecard.json"),
        "packet_hash_sha256": _sha256(judge / "packet-hash.json"),
        "blind_map_sha256": _sha256(run.run_dir / "blind-map.json"),
        "baseline_hash": baseline_hash,
        "arbitration_hash": arbitration_hash,
        "judge_reviews_hash": judge_reviews_hash,
    }
    _atomic_write(freeze_path, json.dumps(freeze, indent=2, sort_keys=True) + "\n")
    # S14/F-R16: a frozen BUILD winner must produce the apply binding here, at
    # the moment the winner becomes authoritative. Before this, nothing in the
    # repository wrote run/apply/winner-binding.json — only the Web reader did —
    # so a Web plan was impossible without hand-writing the fixture.
    binding_status = _produce_apply_binding(run)
    lifecycle.append_run_event(
        run,
        "VERDICT_FROZEN",
        {
            "verdict_hash": freeze["verdict_sha256"],
            "scorecard_hash": freeze["scorecard_sha256"],
            "packet_hash": freeze["packet_hash_sha256"],
            "blind_map_hash": freeze["blind_map_sha256"],
            "rubric_hash": _sha256(rubric_report) if rubric_report.exists() else None,
            "baseline_hash": baseline_hash,
            "arbitration_hash": arbitration_hash,
            "judge_reviews_hash": judge_reviews_hash,
            "checks_hash": _sha256(checks_summary) if checks_summary.exists() else None,
            "apply_binding": binding_status,
            "version": 1,
        },
        key=f"verdict-frozen:{run.manifest['run_id']}",
        visibility="public",
    )
    lifecycle.transition_if(run, "JUDGING", "VERDICT_FROZEN", reason="verdict_frozen")


def _produce_apply_binding(run: Run) -> dict:
    """Derive the Build apply binding from the winner that was just frozen.

    Only a Build run has an applicable diff. A Document run legitimately has no
    binding, so it is recorded as "not_applicable" rather than treated as an
    error. A Build run that cannot produce a binding says so plainly — the
    verdict stays frozen (it is the run's reviewed outcome) but the operator is
    told the plan cannot be built, instead of the Web surface failing later with
    "no frozen winner diff binding" and blaming the run.
    """
    from .delivery.winner_binding import WinnerBindingError, produce_winner_binding

    if run.manifest.get("workspace_type") != "Build":
        return {"status": "not_applicable", "reason": "only a Build run has an applicable diff"}
    try:
        binding = produce_winner_binding(run.run_dir)
    except WinnerBindingError as exc:
        return {"status": "unavailable", "reason": str(exc)[:300]}
    binding_path = run.run_dir / "apply" / "winner-binding.json"
    try:
        import hashlib as _binding_hashlib

        binding_sha256 = _binding_hashlib.sha256(binding_path.read_bytes()).hexdigest()
    except OSError:
        return {"status": "unavailable", "reason": "binding file disappeared after it was written"}
    return {
        "status": "written",
        "winning_slot": binding["winning_slot"],
        "winning_worker": binding["winning_worker"],
        "files": binding["files"],
        "deletions": binding.get("deletions") or [],
        "no_changes": binding["no_changes"],
        "base_head": binding["base_head"],
        "binding_sha256": binding_sha256,
    }


def _load_run(root: str | Path, run_id: str) -> Run:
    from .runner import load_run

    return load_run(root, run_id)


def reveal(root: str | Path, run_id: str) -> dict[str, Any]:
    run = _load_run(root, run_id)
    from .runtime import lifecycle
    from .runtime import state as state_machine

    # GA-003: reveal only from canonical VERDICT_FROZEN with an intact SEALED blind state.
    canonical = lifecycle.canonical_state(run)
    if canonical != "VERDICT_FROZEN":
        raise JudgePacketError(f"reveal refused: run state {canonical} is not VERDICT_FROZEN")
    blind_state = run.manifest.get("blind_state", "SEALED")
    if blind_state != "SEALED":
        raise JudgePacketError(f"reveal refused: blind state {blind_state} is irreversible")
    state_machine.validate_blind_transition(blind_state, "REVEALED")
    state_machine.validate_run_transition(canonical, "COMPLETED")
    judge = run.run_dir / "judge"
    freeze_path = judge / "freeze.json"
    if not freeze_path.exists():
        raise JudgePacketError("verdict and scorecard are not frozen")
    freeze = json.loads(freeze_path.read_text(encoding="utf-8"))
    if freeze["verdict_sha256"] != _sha256(judge / "verdict.md"):
        raise JudgePacketError("verdict hash mismatch")
    if freeze["scorecard_sha256"] != _sha256(judge / "scorecard.json"):
        raise JudgePacketError("scorecard hash mismatch")
    if freeze["packet_hash_sha256"] != _sha256(judge / "packet-hash.json"):
        raise JudgePacketError("packet hash mismatch")
    blind_map_path = run.run_dir / "blind-map.json"
    if freeze.get("blind_map_sha256") and freeze["blind_map_sha256"] != _sha256(blind_map_path):
        raise JudgePacketError("blind map hash mismatch")
    expected = json.loads((judge / "packet-hash.json").read_text(encoding="utf-8"))
    packet = judge / "packet"
    actual = {}
    for path in sorted(packet.rglob("*")):
        if path.is_file():
            actual[path.relative_to(packet).as_posix()] = _sha256(path)
    if actual != expected:
        raise JudgePacketError("packet content hash mismatch")
    blind_map = json.loads(blind_map_path.read_text(encoding="utf-8"))

    lifecycle.append_run_event(
        run,
        "REVEALED",
        {
            "verdict_hash": freeze["verdict_sha256"],
            "reason": "operator_reveal_after_freeze",
        },
        key=f"revealed:{run_id}",
        visibility="public",
    )
    run.manifest["blind_state"] = "REVEALED"
    run.save_manifest()
    lifecycle.transition_if(run, "VERDICT_FROZEN", "COMPLETED", reason="revealed")
    return {
        "run_id": run_id,
        "mapping": blind_map,
        "quorum": run.manifest.get("quorum"),
        "blind_compromised": run.manifest.get("blind_compromised", False),
    }


def verify_evidence(root: str | Path, run_id: str, slot: str, finding_id: str) -> dict[str, Any]:
    run = _load_run(root, run_id)
    blind_map = json.loads((run.run_dir / "blind-map.json").read_text(encoding="utf-8"))
    if slot not in blind_map:
        raise JudgePacketError("unknown anonymous slot")
    worker_id = blind_map[slot]
    result_path = run.run_dir / "workers" / worker_id / "result.json"
    if not result_path.exists():
        result_path = run.run_dir / "workers" / worker_id / "snapshot" / "result.json"
    if not result_path.exists():
        raise JudgePacketError("candidate result is unavailable")
    result = json.loads(result_path.read_text(encoding="utf-8-sig"))  # tolerate BOM from Windows CLIs
    finding = next((item for item in result.get("findings", []) if item.get("finding_id") == finding_id), None)
    if finding is None:
        raise JudgePacketError("finding not found")
    checks = []
    overall = "verified"
    manifest_files = (run.manifest.get("input_manifest") or {}).get("files") or {}
    for evidence in finding.get("evidence_refs", []):
        relative = str(evidence.get("relative_path") or "")
        locator = evidence.get("locator")
        excerpt = str(evidence.get("excerpt_or_value") or "")
        # CR-009: evidence paths must be plain POSIX relatives. A Windows path
        # (``\\``, a drive letter like ``C:/``) would traverse on a Windows
        # host even though POSIX ``Path`` treats it as one name here.
        from pathlib import PureWindowsPath

        if (
            not relative
            or relative.startswith("/")
            or relative.startswith("\\")
            or "\\" in relative
            or ".." in Path(relative).parts
            or PureWindowsPath(relative).drive
        ):
            checks.append({"relative_path": relative, "status": "rejected", "reason": "path_not_relative"})
            overall = "rejected"
            continue
        if run.manifest["workspace_type"] == "Document":
            inner = relative.removeprefix("input/")
            if inner not in manifest_files:
                checks.append({"relative_path": relative, "status": "rejected", "reason": "not_in_approved_manifest"})
                overall = "rejected"
                continue
            source = Path(run.manifest["source_root"]) / inner
            if not source.exists():
                checks.append({"relative_path": relative, "status": "unresolved", "reason": "file_missing"})
                if overall == "verified":
                    overall = "unresolved"
                continue
            if _sha256(source) != manifest_files[inner].get("sha256"):
                checks.append({"relative_path": relative, "status": "rejected", "reason": "source_changed_since_freeze"})
                overall = "rejected"
                continue
        else:
            # CR-009: the Build snapshot is the only allowed root — the
            # resolved source must stay inside it even after symlink/`..`
            # games the simple parts check cannot see.
            snapshot_root = run.run_dir / "workers" / worker_id / "snapshot"
            source = snapshot_root / relative
            if not source.exists() or source.is_symlink():
                checks.append({"relative_path": relative, "status": "rejected", "reason": "file_missing_or_symlink"})
                overall = "rejected"
                continue
            if not source.resolve().is_relative_to(snapshot_root.resolve()):
                checks.append({"relative_path": relative, "status": "rejected", "reason": "path_escapes_snapshot"})
                overall = "rejected"
                continue
        text = source.read_text(errors="replace", encoding="utf-8")
        matched = bool(excerpt and excerpt in text)
        locator_ok = True
        locator_supported = True
        locator_text = str(locator or "")
        locator_match = re.search(r"(?:line|row)\s+(\d+)", locator_text, re.IGNORECASE)
        section_match = re.search(r"section\s+([0-9A-Za-z.]+)", locator_text, re.IGNORECASE)
        if locator_match:
            number = int(locator_match.group(1))
            lines = text.splitlines()
            if 1 <= number <= len(lines):
                locator_ok = bool(excerpt and excerpt in lines[number - 1])
            else:
                locator_ok = False
        elif re.search(r"rows?\s", locator_text, re.IGNORECASE):
            row_tokens = [tok for tok in re.findall(r"[A-Za-z0-9][A-Za-z0-9_-]*", re.split(r"rows?\s", locator_text, maxsplit=1, flags=re.IGNORECASE)[1]) if tok.lower() not in {"and", "column", "amount", "columns"}]
            if not row_tokens:
                locator_supported = False
            else:
                row_lines = [
                    line for line in text.splitlines()
                    if line.split(",")[0].strip() in row_tokens
                ]
                if not row_lines:
                    locator_supported = False
                else:
                    locator_ok = bool(excerpt and any(excerpt in line for line in row_lines))
        elif section_match:
            token = section_match.group(1)
            heading_pattern = re.compile(rf"^#+\s*{re.escape(token)}(?:[.)\s]|$)", re.IGNORECASE | re.MULTILINE)
            headings = list(re.finditer(r"^#+\s.*$", text, re.MULTILINE))
            section_start = None
            for index, heading in enumerate(headings):
                if heading_pattern.match(heading.group(0)):
                    section_start = heading.start()
                    section_end = headings[index + 1].start() if index + 1 < len(headings) else len(text)
                    break
            if section_start is None:
                locator_ok = False
            else:
                locator_ok = bool(excerpt and excerpt in text[section_start:section_end])
        elif locator_text.strip():
            locator_supported = False
        if not locator_supported:
            status = "unresolved" if matched else "rejected"
        else:
            status = "verified" if (matched and locator_ok) else "rejected"
        checks.append({
            "relative_path": relative,
            "locator": locator,
            "status": status,
            "excerpt_matched": matched,
            "locator_matched": locator_ok,
            "locator_supported": locator_supported,
        })
        if status == "rejected":
            overall = "rejected"
        elif status == "unresolved" and overall == "verified":
            overall = "unresolved"
    if not checks:
        overall = "unresolved"
    return {"slot": slot, "finding_id": finding_id, "status": overall, "checks": checks}


def _baseline_hash(run) -> str | None:
    """The frozen baseline's CONTENT hash, as every other artefact records it.

    F11: this used to hash the FILE BYTES, so ``freeze.json.baseline_hash``
    never equalled ``baseline.json.baseline_hash`` for the same baseline and an
    auditor chaining hashes across artefacts hit a false mismatch. The content
    hash is the identity the baseline itself publishes; the file hash changes
    with formatting and is not the same object.
    """
    path = run.run_dir / "review" / "baseline" / "baseline.json"
    if not path.exists():
        return None
    import json

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    recorded = str(data.get("baseline_hash") or "")
    if not recorded:
        return None
    # The published hash must describe the content actually on disk, otherwise
    # the binding would vouch for a record that has since been edited.
    from .review.baseline import baseline_content_hash

    if baseline_content_hash(data) != recorded:
        raise ValueError("BASELINE_TAMPERED: the frozen baseline content does not match its recorded hash")
    return recorded


def _latest_arbitration_hash(run):
    return _latest_arbitration_hash_impl(run)


def _latest_arbitration_hash_impl(run) -> str | None:
    import hashlib
    from pathlib import Path

    arbitration_dir = run.run_dir / "review" / "arbitration"
    if not arbitration_dir.exists():
        return None
    paths = sorted(arbitration_dir.glob("*.json"))
    if not paths:
        return None
    return hashlib.sha256(paths[-1].read_bytes()).hexdigest()[:32]


def _judge_reviews_hash(run) -> str | None:
    import hashlib
    from pathlib import Path

    judges_dir = run.run_dir / "review" / "judges"
    if not judges_dir.exists():
        return None
    parts = []
    for path in sorted(judges_dir.glob("*.json")):
        parts.append(hashlib.sha256(path.read_bytes()).hexdigest())
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()[:32] if parts else None
