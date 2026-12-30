"""Local Web API (Phase A, R16/T19-T24): stdlib http.server, loopback only.

No third-party dependencies; no arbitrary file/command access. All mutations
require same-origin + CSRF + an authorized session; candidate/verdict views are
sanitized projections of the judge packet, never private run metadata.
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import socket
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from ..config import ConfigError, resolve_config
from ..judge_packet import JudgePacketError, reveal
from ..preflight import PreflightError, run_model_preflight
from ..runner import TERMINAL_STATES, SlotError, cancel_run, cancel_slot, load_run, replay_slot, start_run, status_run
from ..runtime.events import replay as replay_events
from ..storage import projection
from .auth import ExchangeError, SessionRegistry, cookie_name, cookie_header, validate_landing_path
from .handles import HandleError, list_handles, resolve_handle

MAX_BODY_BYTES = 1024 * 1024
SSE_POLL_SECONDS = 0.5
SSE_MAX_SECONDS = 60
# CR-010: each stream pins a handler thread plus file reads for up to
# SSE_MAX_SECONDS; loopback single-operator UIs open one or two streams, so a
# small bound turns saturation into an explicit 429 instead of unbounded
# thread/memory growth.
SSE_MAX_CONCURRENT_STREAMS = 8


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, retryable: bool = False):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.retryable = retryable


def _run_manifest(root: Path, run_id: str) -> dict:
    try:
        return json.loads((root / "runs" / run_id / "manifest.json").read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        raise ApiError(404, "NOT_FOUND", "run not found")


def _expected_version(root: Path, run_id: str) -> int:
    stream = root / "runs" / run_id / "events.jsonl"
    if not stream.exists():
        return 0
    return max((record.seq for record in replay_events(stream)), default=0)


def _check_version(root: Path, run_id: str, body: dict) -> None:
    # R02 strict CAS contract: expected_version is REQUIRED for mutations on
    # existing runs — strict integer (bool/float/str/empty rejected), drift
    # is 409. No silent apply on a stale read.
    if "expected_version" not in body or body["expected_version"] is None:
        raise ApiError(422, "MISSING_EXPECTED_VERSION", "expected_version is required for mutations")
    expected = body["expected_version"]
    if isinstance(expected, bool) or not isinstance(expected, int):
        raise ApiError(422, "INVALID_EXPECTED_VERSION", "expected_version must be a strict integer")
    current = _expected_version(root, run_id)
    if expected != current:
        raise ApiError(409, "VERSION_CONFLICT", f"expected_version {expected} != {current}")


def _load_json_file(path: Path, default):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default
    return value if isinstance(value, type(default)) else default


def _query_int(query: dict, name: str) -> int | None:
    try:
        return int((query.get(name) or [None])[0])
    except (TypeError, ValueError):
        return None


def _anchor_view(anchor: dict, file_entry: dict | None = None) -> dict:
    """One anchor as the evidence workbench needs it: locator + excerpt + hash."""
    view = {
        "anchor_id": anchor.get("anchor_id"),
        "file_id": anchor.get("file_id"),
        "locator_type": anchor.get("locator_type"),
        "locator_payload": anchor.get("locator_payload") or {},
        "excerpt_or_value": anchor.get("excerpt_or_value"),
        "content_hash": anchor.get("content_hash"),
        "source_hash": anchor.get("source_hash"),
        "extractor_version": anchor.get("extractor_version"),
    }
    if isinstance(file_entry, dict):
        view.update(
            relative_path=file_entry.get("relative_path"),
            file_type=file_entry.get("type"),
            parse_status=file_entry.get("parse_status"),
            coverage_limitations=file_entry.get("coverage_limitations") or [],
        )
    return view


def _persisted_checks(run_dir: Path) -> list[dict]:
    """CHECK records actually persisted by the verify path (dedupe by check_id)."""
    checks: dict[str, dict] = {}
    path = run_dir / "evidence" / "checks.jsonl"
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(record, dict) and record.get("check_id"):
                checks[record["check_id"]] = record
    summary = _load_json_file(run_dir / "evidence" / "manifest-summary.json", {})
    for record in summary.get("checks") or []:
        if isinstance(record, dict) and record.get("check_id") and record["check_id"] not in checks:
            checks[record["check_id"]] = record
    return list(checks.values())


def _decision_rows(run_dir: Path) -> list[dict]:
    rows: list[dict] = []
    path = run_dir / "decisions.jsonl"
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(item, dict):
                rows.append(item)
    rows.sort(key=lambda item: (str(item.get("claim_id")), int(item.get("version") or 0)))
    return rows


def _decision_by_key(run_dir: Path, key: str) -> dict | None:
    if not key:
        return None
    for row in _decision_rows(run_dir):
        if row.get("idempotency_key") == key:
            return row
    return None


def _claim_check_views(
    run_dir: Path, claim: dict, anchors: dict, files: dict,
    *, persisted: list[dict] | None = None,
) -> list[dict]:
    """Deterministic L1-L4 views for one snapshot claim.

    L1/L2/L3/L4 are recomputed from the frozen anchors and the frozen source
    root with the project's own rule functions; they are labelled
    ``source: computed`` and carry their rule_version + inputs hash, so a
    reader can recompute them. Persisted CHECK records for this claim (or its
    anchors) are merged first and never overwritten.
    """
    from ..evidence.checks import check_accuracy, check_existence, resolve_evidence_root
    from ..evidence.claims import check_support, check_sufficiency

    claim_id = str(claim.get("claim_id") or "")
    verified = [ref for ref in claim.get("evidence_refs") or [] if isinstance(ref, dict)]
    rejected = [ref for ref in claim.get("rejected_refs") or [] if isinstance(ref, dict)]
    unresolved = [ref for ref in claim.get("unresolved_refs") or [] if isinstance(ref, dict)]
    relevant_ids = {claim_id} | {
        str(ref.get("anchor_id")) for ref in verified + rejected + unresolved
        if ref.get("anchor_id")
    }

    checks: list[dict] = [
        dict(item, source="persisted")
        for item in (persisted if persisted is not None else _persisted_checks(run_dir))
        if str(item.get("claim_id")) in relevant_ids
    ]
    seen = {item.get("check_id") for item in checks}

    def add(record: dict, *, anchor_id: str | None = None):
        record["source"] = "computed"
        if anchor_id is not None:
            record["anchor_id"] = anchor_id
        if record.get("check_id") in seen:
            return
        seen.add(record.get("check_id"))
        checks.append(record)

    resolved_anchor_ids: list[str] = []
    all_refs = verified + rejected + unresolved
    for ref in all_refs:
        anchor_id = ref.get("anchor_id")
        anchor = anchors.get(anchor_id) if isinstance(anchor_id, str) else None
        if not isinstance(anchor, dict):
            continue
        resolved_anchor_ids.append(str(anchor_id))
        path = (anchor.get("locator_payload") or {}).get("path") or ref.get("relative_path") or ""
        add(
            check_existence(
                anchor_id=str(anchor_id),
                relative_path=str(path),
                source_hash=anchor.get("source_hash"),
                root=resolve_evidence_root(run_dir, str(path)) if path else None,
            ),
            anchor_id=str(anchor_id),
        )
        add(
            check_accuracy(
                claim_id=claim_id,
                excerpt=str(ref.get("excerpt_or_value") or anchor.get("excerpt_or_value") or ""),
                content_hash=anchor.get("content_hash"),
                text=str(anchor.get("excerpt_or_value") or ""),
                locator_payload=anchor.get("locator_payload") or {},
            ),
            anchor_id=str(anchor_id),
        )

    evidence_ids = [
        str(ref.get("anchor_id")) for ref in verified
        if anchor_is_resolved(ref, anchors)
    ]
    counter_ids = [
        item for item in (claim.get("counter_evidence") or [])
        if isinstance(item, str) and item in anchors
    ]
    coverage_ok = True
    for anchor_id in resolved_anchor_ids:
        entry = files.get(anchors[anchor_id].get("file_id"))
        if isinstance(entry, dict) and entry.get("coverage_limitations"):
            coverage_ok = False
            break

    l3 = check_support(
        {
            "claim_id": claim_id,
            "kind": claim.get("kind") or "fact",
            "statement": claim.get("statement") or "",
            "evidence": evidence_ids,
            "counter_evidence": counter_ids,
        },
        anchors=anchors,
        evidence_ok=bool(evidence_ids) and not rejected,
        anchors_resolved=not unresolved,
    )
    l4 = check_sufficiency(
        {
            "claim_id": claim_id,
            "kind": claim.get("kind") or "fact",
            "evidence": evidence_ids,
            "counter_evidence": counter_ids,
        },
        anchors=anchors,
        coverage_ok=coverage_ok,
    )
    add(l3)
    add(l4)
    return checks


def anchor_is_resolved(ref: dict, anchors: dict) -> bool:
    anchor_id = ref.get("anchor_id")
    return isinstance(anchor_id, str) and isinstance(anchors.get(anchor_id), dict)


def _review_claim_checks(run_dir: Path) -> dict[str, list[dict]]:
    """L1-L4 views per snapshot claim for the review pane (same rules as claims)."""
    from ..review.claims import ClaimSnapshotError, latest_snapshot

    try:
        snapshot = latest_snapshot(run_dir)
    except ClaimSnapshotError:
        return {}
    if snapshot is None:
        return {}
    anchors = _load_json_file(run_dir / "evidence" / "anchors.json", {})
    summary = _load_json_file(run_dir / "evidence" / "manifest-summary.json", {})
    files = {entry.get("file_id"): entry for entry in summary.get("files") or [] if isinstance(entry, dict)}
    persisted = _persisted_checks(run_dir)
    views: dict[str, list[dict]] = {}
    for claim in snapshot.get("claims") or []:
        if not isinstance(claim, dict):
            continue
        claim_id = str(claim.get("claim_id") or "")
        views[claim_id] = _claim_check_views(
            run_dir, claim, anchors, files, persisted=persisted,
        )
    return views


class ArenaApp:
    def __init__(self, root: str | Path, host: str = "127.0.0.1", port: int = 0, scoped_run: str | None = None):
        self.root = Path(root).resolve()
        self.host = host
        self.port = port
        self.instance_id = uuid.uuid4().hex
        self.sessions = SessionRegistry(self.instance_id)
        self.startup_code = self.sessions.issue_code()
        self._idempotency_path = self.root / "web" / "idempotency.json"
        self._lock = threading.Lock()
        self._create_locks: dict[str, threading.Lock] = {}
        self._mutation_locks: dict[str, threading.Lock] = {}
        # CR-010: bounded SSE concurrency (429 TOO_MANY_STREAMS when full).
        self.sse_stream_slots = threading.BoundedSemaphore(SSE_MAX_CONCURRENT_STREAMS)
        # R13/ADR-R01: an explicitly authorized CLI run may be pre-granted to
        # the first Web session (scoped one-shot — never blanket access).
        self.scoped_run = scoped_run
        self._scoped_granted = False
        self._scoped_valid = False
        self._scoped_reason: str | None = None
        if scoped_run:
            self._scoped_valid, self._scoped_reason = self._validate_scoped_run()

    def _validate_scoped_run(self) -> tuple[bool, str | None]:
        """A CLI scope is usable only for a registered run with a real stream.

        RC05: an unknown/deleted/unregistered id yields NO grant and a
        read-only session (never a full-operator fallback). Validation failures
        are deliberately non-fatal at startup so the operator gets a working
        read-only server plus a precise reason instead of a hidden full session.
        """
        from ..runtime.events import replay as _replay_events
        from ..storage.catalog import catalog_path, validate_run_id

        run_id = str(self.scoped_run)
        try:
            validate_run_id(run_id)
        except Exception as exc:
            return False, f"invalid scoped run id: {exc}"
        runs_root = (self.root / "runs").resolve()
        run_dir = (runs_root / run_id).resolve()
        if runs_root not in run_dir.parents:
            return False, "scoped run path escapes the runs root"
        manifest_path = run_dir / "manifest.json"
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return False, "scoped run is not registered (manifest unreadable)"
        if not isinstance(manifest, dict) or manifest.get("run_id") != run_id:
            return False, "scoped run manifest does not identify this run"
        events_path = run_dir / "events.jsonl"
        try:
            if not events_path.exists() or not _replay_events(events_path):
                return False, "scoped run has no authoritative event stream"
        except Exception as exc:
            return False, f"scoped run stream unreadable: {exc}"
        catalog = catalog_path(runs_root)
        if catalog.exists():
            registered: dict[str, Any] = {}
            tombstoned: set[str] = set()
            try:
                for record in _replay_events(catalog):
                    event = record.event
                    if event.get("kind") == "RUN_REGISTERED":
                        registered[str((event.get("payload") or {}).get("run_id"))] = event
                    elif event.get("kind") == "RUN_TOMBSTONED":
                        tombstoned.add(str((event.get("payload") or {}).get("run_id")))
            except Exception as exc:
                return False, f"catalog unreadable: {exc}"
            if run_id not in registered or run_id in tombstoned:
                return False, "scoped run is not registered in the catalog"
        return True, None

    def _mutation_lock(self, run_id: str) -> threading.Lock:
        # R02: CAS + event append + side effect run inside one per-run critical
        # section — check-then-unlock-then-write races are impossible.
        with self._lock:
            return self._mutation_locks.setdefault(run_id, threading.Lock())

    # ---- idempotency for run creation ----
    def _load_idempotency(self) -> dict:
        try:
            return json.loads(self._idempotency_path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            return {}

    def _save_idempotency(self, data: dict) -> None:
        self._idempotency_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = self._idempotency_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
        tmp.chmod(0o600)
        import os

        os.replace(tmp, self._idempotency_path)

    def create_run(self, body: dict, session) -> tuple[int, dict]:
        create_key = body.get("create_key")
        if not isinstance(create_key, str) or not create_key:
            raise ApiError(422, "MISSING_CREATE_KEY", "create_key is required")
        # GA-009: serialize per create_key so concurrent identical requests
        # create exactly one run; the second waits and replays the original.
        with self._lock:
            key_lock = self._create_locks.setdefault(create_key, threading.Lock())
        with key_lock:
            return self._create_run_serialized(body, session, create_key)

    def _create_run_serialized(self, body: dict, session, create_key: str) -> tuple[int, dict]:
        # R02: idempotency keys are scoped to the AUTHENTICATED SESSION — the
        # same create_key from a different session must never replay the
        # original run (no cross-session leakage). Permission (session/
        # mutation/CSRF) is already enforced by the route before this point.
        # RC05: persist a non-secret namespace, never the session bearer value.
        scoped_key = f"{session.namespace}:{create_key}"
        request_hash = json.dumps({k: body[k] for k in sorted(body) if k != "expected_version"}, sort_keys=True)
        with self._lock:
            store = self._load_idempotency()
            existing = store.get(scoped_key)
            if existing:
                if existing.get("request_hash") != request_hash:
                    raise ApiError(409, "IDEMPOTENCY_CONFLICT", "create_key reused with a different request")
                return 200, {"run_id": existing["run_id"], "version": _expected_version(self.root, existing["run_id"]), "run_state": _run_manifest(self.root, existing["run_id"]).get("run_state")}

        workspace_type = body.get("workspace_type", "Document")
        if workspace_type not in {"Document", "Build"}:
            raise ApiError(422, "INVALID_WORKSPACE", "workspace_type must be Document or Build")
        input_handle = body.get("input_handle")
        if not input_handle:
            raise ApiError(422, "MISSING_INPUT", "input_handle is required")
        try:
            input_entry = resolve_handle(self.root, input_handle, expected_kind="input")
            input_path = Path(input_entry["path"])
        except HandleError as exc:
            raise ApiError(403, "HANDLE_UNAUTHORIZED", str(exc))
        task_text = body.get("task_text")
        if task_text is None and body.get("task_handle"):
            try:
                task_path = Path(resolve_handle(self.root, body["task_handle"], expected_kind="input")["path"])
            except HandleError as exc:
                raise ApiError(422, "INVALID_TASK", str(exc))
            # CR-003: a directory handle must never reach read_text() as a 500.
            if not task_path.is_file():
                raise ApiError(422, "INVALID_TASK", "task_handle must reference a regular file")
            task_text = task_path.read_text(encoding="utf-8")
        if not isinstance(task_text, str) or not task_text.strip():
            raise ApiError(422, "MISSING_TASK", "task_text or task_handle is required")
        config = None
        config_path = None
        if body.get("config_ref"):
            try:
                config_path = Path(resolve_handle(self.root, body["config_ref"], expected_kind="config")["path"])
            except HandleError as exc:
                raise ApiError(403, "HANDLE_UNAUTHORIZED", str(exc))
        resolved = resolve_config(config_path, root=self.root)
        config = resolved.config
        requested_strategy = body.get("strategy")
        if requested_strategy in {"direct", "review", "race", "debate", "team", "hybrid"} and config.strategy != requested_strategy:
            # A web run request may choose the run strategy.
            config.strategy = requested_strategy
        pack_ref = body.get("pack_ref") or body.get("pack")
        pack_hash = None
        if pack_ref:
            from ..strategy.taskpacks import PackInjectionError, resolve_pack

            try:
                pack_hash = resolve_pack(self.root, str(pack_ref))[1]["pack_hash"]
            except PackInjectionError as exc:
                raise ApiError(404, "PACK_NOT_FOUND", str(exc))
        if body.get("plan_hash"):
            # Reuse a frozen plan: recompute the canonical hash from THIS
            # request and compare — a supplied hash for different task/input/
            # content is refused (C-T01 plan binding).
            from arena.strategy.planner import PlanError as _PlanError
            from arena.strategy.planner import build_execution_plan as _build_plan
            from arena.workspaces import content_input_hash as _content_hash

            if not re.fullmatch(r"[0-9a-f]{64}", str(body.get("plan_hash") or "")):
                raise ApiError(404, "PLAN_NOT_FOUND", "plan_hash must be a 64-hex fingerprint")
            persisted = Path(self.root) / "plans" / f"{body['plan_hash']}.json"
            if not persisted.resolve().is_relative_to((Path(self.root) / "plans").resolve()):
                raise ApiError(404, "PLAN_NOT_FOUND", "plan_hash escapes the plans root")
            if not persisted.is_file():
                raise ApiError(404, "PLAN_NOT_FOUND", "frozen plan is not persisted for reuse")
            try:
                expected_plan = _build_plan(
                    task_text=task_text,
                    input_hash=_content_hash(input_path, workspace_type=workspace_type),
                    workspace_type=workspace_type,
                    race_type=config.race_type,
                    review_depth=body.get("review_depth", "Standard"),
                    strategy=config.strategy,
                    permissions=body.get("permissions") or {},
                    limits=body.get("limits") or {},
                    risk=body.get("risk"),
                    pack_ref=pack_ref,
                    pack_hash=pack_hash,
                    strategy_budget=getattr(config, "strategy_budget", {}),
                )
            except _PlanError as exc:
                raise ApiError(422, "INVALID_PLAN", str(exc))
            if expected_plan["plan_hash"] != body["plan_hash"]:
                raise ApiError(409, "PLAN_MISMATCH", "plan_hash does not match the requested task/input/parameters")
        if body.get("review_depth") == "Deep" and config.strategy not in {"review", "debate"}:
            # Deep is gated on the EFFECTIVE strategy (request override or the
            # referenced config), never on the request body alone.
            raise ApiError(422, "DEEP_UNSUPPORTED", "Deep review requires strategy=review or debate; team/hybrid Deep has no executable review plan")
        if body.get("review_depth") == "Standard" and config.strategy == "debate":
            raise ApiError(422, "DEEP_UNSUPPORTED", "debate strategy requires review_depth=Deep")
        preflight_report = None
        if config.model_expectations:
            try:
                preflight_report = run_model_preflight(config)
            except PreflightError as exc:
                raise ApiError(409, "PREFLIGHT_MISMATCH", str(exc))
        tasks_dir = self.root / "web" / "tasks"
        tasks_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        temp_task = tasks_dir / f"task-{uuid.uuid4().hex}.md"
        temp_task.write_text(task_text, encoding="utf-8", newline="\n")
        try:
            run_id = start_run(
                self.root,
                temp_task,
                input_path,
                config=config,
                workspace_type=workspace_type,
                quick=bool(body.get("quick", False)),
                rotation=int(body.get("rotation", 0) or 0),
                review_depth=body.get("review_depth", "Standard"),
                preflight_report=preflight_report,
                config_source={"source": resolved.source, "path": resolved.path},
                pack_ref=pack_ref,
            )
        except ConfigError as exc:
            raise ApiError(422, "INVALID_CONFIG", str(exc))
        finally:
            temp_task.unlink(missing_ok=True)
        self.sessions.grant_run(session.session_token, run_id)
        with self._lock:
            store = self._load_idempotency()
            store[scoped_key] = {"request_hash": request_hash, "run_id": run_id}
            self._save_idempotency(store)
        return 201, {"run_id": run_id, "version": _expected_version(self.root, run_id), "run_state": "QUEUED"}

    def list_runs(self) -> dict:
        db = self.root / "runs" / "index.db"
        state = projection.index_state(db)
        if state != "OK":
            return {"items": [], "next_cursor": None, "index_state": state}
        items = projection.indexed_runs(db)
        return {"items": items, "next_cursor": None, "index_state": "OK"}

    def candidates(self, run_id: str) -> dict:
        manifest = _run_manifest(self.root, run_id)
        packet = manifest.get("judge_packet")
        if not packet or not Path(packet).exists():
            return {"pending": True, "run_id": run_id}
        packet_dir = Path(packet)
        items = []
        for candidate_dir in sorted(packet_dir.glob("candidate-*")):
            slot = candidate_dir.name.replace("candidate-", "")
            entry: dict[str, Any] = {"slot": slot, "score": None}
            result_path = candidate_dir / "result.json"
            if result_path.exists():
                try:
                    entry["result"] = json.loads(result_path.read_text(encoding="utf-8"))
                except json.JSONDecodeError:
                    entry["result"] = None
            verification = candidate_dir / "verification.json"
            if verification.exists():
                try:
                    entry["verification"] = json.loads(verification.read_text(encoding="utf-8"))
                except json.JSONDecodeError:
                    entry["verification"] = None
            items.append(entry)
        return {"pending": False, "run_id": run_id, "candidates": items}

    def verdict(self, run_id: str) -> dict:
        judge = self.root / "runs" / run_id / "judge"
        if not (judge / "freeze.json").exists():
            return {"pending": True, "run_id": run_id}
        verdict_text = (judge / "verdict.md").read_text(encoding="utf-8") if (judge / "verdict.md").exists() else ""
        scorecard = None
        try:
            scorecard = json.loads((judge / "scorecard.json").read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            pass
        return {"pending": False, "run_id": run_id, "verdict_markdown": verdict_text, "scorecard": scorecard}


class ArenaRequestHandler(BaseHTTPRequestHandler):
    server_version = "arena"
    sys_version = ""
    # CR-010: bound stalled readers/writers. The socket timeout applies per
    # operation; SSE streams stay healthy because they write a heartbeat every
    # SSE_POLL_SECONDS and never block on a read while streaming.
    timeout = 30

    def log_message(self, fmt, *args):  # no logs with identity/path leakage
        return

    @property
    def app(self) -> ArenaApp:
        return self.server.app  # type: ignore[attr-defined]

    # ---- helpers ----
    def _base_origin(self) -> str:
        return f"http://{self.headers.get('Host', '')}"

    def _check_host(self) -> None:
        host = self.headers.get("Host", "")
        port = self.server.server_port
        expected = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if self.app.host == "127.0.0.1":
            expected.add(f"127.0.0.1:{port}")
        if self.app.host == "::1":
            # CR-028: the server is bound to the IPv6 loopback only, so only
            # the bracketed IPv6 Host header is legitimate (a Host header
            # never resolves to both families).
            expected = {f"[::1]:{port}"}
        if host not in expected:
            raise ApiError(403, "HOST_DENIED", "host not allowed")

    def _origin_allowed(self) -> bool:
        origin = self.headers.get("Origin")
        return origin is not None and origin == self._base_origin()

    def _session(self):
        cookie = self.headers.get("Cookie", "")
        name = cookie_name(self.app.instance_id)
        for part in cookie.split(";"):
            key, _, value = part.strip().partition("=")
            if key == name and value:
                try:
                    return self.app.sessions.session_by_token(value)
                except ExchangeError as exc:
                    raise ApiError(exc.http_status, exc.error_code, str(exc))
        raise ApiError(401, "NO_SESSION", "session required")

    def _require_mutation(self):
        session = self._session()
        if not self._origin_allowed():
            raise ApiError(403, "ORIGIN_DENIED", "origin denied")
        try:
            self.app.sessions.check_csrf(session.session_token, self.headers.get("X-CSRF-Token", ""))
        except ExchangeError as exc:
            raise ApiError(403, "CSRF_DENIED", str(exc))
        return session

    def _require_instance_write(self, session) -> None:
        """R13 (ADR-R01): a CLI-scoped read-only session holds the MINIMUM
        permission — it cannot create runs, import packs or touch golden cases.
        Without this a read-only session would self-grant full access through
        create_run ("creation source must not decide permission", 06 §R13)."""
        if getattr(session, "scoped_readonly", False):
            raise ApiError(
                403, "RUN_READONLY",
                "scoped grant is read-only; instance-level writes require a full session",
            )

    def _require_authorized(self, session, run_id: str) -> None:
        try:
            self.app.sessions.authorize_run(session.session_token, run_id)
        except ExchangeError as exc:
            raise ApiError(403, "RUN_UNAUTHORIZED", str(exc))
        # R13 (ADR-R01): a CLI-issued scoped grant is READ-ONLY by default —
        # "minimal read permission, explicit approval for writes" (R-T42).
        # Enforced here once for every run-scoped route so no mutation site
        # can forget it; GET (reads/SSE/artifact preview) stays allowed.
        if getattr(self, "command", "GET") != "GET":
            try:
                readonly = self.app.sessions.is_readonly_grant(session.session_token, run_id)
            except ExchangeError as exc:
                raise ApiError(403, "RUN_UNAUTHORIZED", str(exc))
            if readonly:
                raise ApiError(
                    403, "RUN_READONLY",
                    "scoped grant is read-only; writes require explicit approval",
                )

    def _read_json(self) -> dict:
        # CR-010: the body length is untrusted input. A negative value used to
        # bypass the size cap and read(-1) blocked/reader-unbounded memory; a
        # non-integer crashed into a 500. Fail closed with 400 instead.
        transfer_encoding = (self.headers.get("Transfer-Encoding") or "").strip().lower()
        if transfer_encoding and transfer_encoding != "identity":
            raise ApiError(
                400, "INVALID_CONTENT_LENGTH", "chunked transfer encoding is not supported",
            )
        length_headers = self.headers.get_all("Content-Length") or []
        if len({value.strip() for value in length_headers}) > 1:
            raise ApiError(400, "INVALID_CONTENT_LENGTH", "conflicting Content-Length headers")
        if not length_headers or not length_headers[0].strip():
            length = 0
        else:
            try:
                length = int(length_headers[0].strip())
            except ValueError:
                raise ApiError(400, "INVALID_CONTENT_LENGTH", "Content-Length must be an integer")
            if length < 0:
                raise ApiError(400, "INVALID_CONTENT_LENGTH", "Content-Length must not be negative")
        if length > MAX_BODY_BYTES:
            raise ApiError(413, "BODY_TOO_LARGE", "request body too large")
        raw = self.rfile.read(length) if length else b""
        if not raw:
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise ApiError(400, "INVALID_JSON", "invalid JSON body")
        if not isinstance(data, dict):
            raise ApiError(400, "INVALID_JSON", "JSON body must be an object")
        return data

    def _send_json(self, status: int, payload: dict, headers: dict | None = None) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if status != 204 else b""
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'",
        )
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _send_export_download(self, run_id: str, export_id: str) -> None:
        run_dir = self.app.root / "runs" / run_id
        record_path = run_dir / "deliveries" / "exports" / f"{export_id}.json"
        try:
            record = json.loads(record_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raise ApiError(404, "EXPORT_NOT_FOUND", "export is not available")
        if record.get("run_id") != run_id:
            raise ApiError(404, "EXPORT_NOT_FOUND", "export is not available")
        # RC03 stale policy: an export of a superseded/withdrawn delivery is no
        # longer a current result; the audit record remains, download does not.
        from ..delivery.version import DeliveryError, RunContext, delivery_version_record

        try:
            current = delivery_version_record(
                RunContext(run_dir),
                delivery_id=str(record.get("delivery_id") or ""),
                version=int(record.get("version") or 0),
            )
        except (DeliveryError, ValueError):
            current = None
        if not current or current.get("state") != "READY":
            raise ApiError(409, "DELIVERY_STALE", "export belongs to a superseded delivery version")
        deliveries = (run_dir / "deliveries").resolve()
        artifact = (deliveries / str(record.get("path") or "")).resolve()
        if not artifact.is_relative_to(deliveries) or not artifact.is_file():
            raise ApiError(404, "EXPORT_NOT_FOUND", "export artifact is not available")
        data = artifact.read_bytes()
        if hashlib.sha256(data).hexdigest() != record.get("sha256"):
            raise ApiError(409, "EXPORT_HASH_MISMATCH", "export artifact changed since it was written")
        suffix = artifact.suffix.lower()
        content_type = {
            ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            ".pdf": "application/pdf",
            ".md": "text/markdown; charset=utf-8",
            ".json": "application/json; charset=utf-8",
        }.get(suffix, "application/octet-stream")
        filename = artifact.name.replace('"', "")
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(data)

    def _error(self, exc: ApiError) -> None:
        self._send_json(
            exc.status,
            {"error_code": exc.code, "message": exc.message, "retryable": exc.retryable, "request_id": uuid.uuid4().hex},
        )

    def _send_html(self, body: bytes, content_type: str = "text/html; charset=utf-8") -> None:
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; style-src 'self'; script-src 'self'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'self'",
        )
        self.end_headers()
        self.wfile.write(body)

    def _static_file(self, name: str) -> Path:
        allowed = {"app.js": "application/javascript; charset=utf-8", "style.css": "text/css; charset=utf-8"}
        if name not in allowed:
            raise ApiError(404, "NOT_FOUND", "static asset not found")
        path = Path(__file__).resolve().parent / "static" / name
        self._send_html(path.read_bytes(), allowed[name])
        return path

    def _route(self, method: str) -> None:
        try:
            self._check_host()
            path = urlsplit(self.path).path
            if method == "GET" and path == "/":
                self._send_html((Path(__file__).resolve().parent / "static" / "index.html").read_bytes())
                return
            if method == "GET" and path.startswith("/static/"):
                self._static_file(path[len("/static/"):])
                return
            if method == "GET" and path == "/api/v1/health":
                self._send_json(200, {"status": "ok"})
                return
            if method == "GET" and path == "/api/v1/session":
                session = self._session()
                self._send_json(200, {
                    "csrf_token": session.csrf_token,
                    "mode": session.mode,
                    # S22: a scoped read-only grant is visible to the client so
                    # the UI can disable mutations WITH the reason; the backend
                    # still refuses them regardless.
                    "readonly": bool(getattr(session, "scoped_readonly", False)),
                })
                return
            if method == "GET" and path == "/api/v1/handles":
                session = self._session()
                if getattr(session, "scoped_readonly", False):
                    raise ApiError(403, "RUN_READONLY", "scoped sessions cannot list instance handles")
                public = [
                    {"handle": item["handle"], "kind": item["kind"], "label": item.get("label")}
                    for item in list_handles(self.app.root)
                ]
                self._send_json(200, {"handles": public})
                return
            if method == "POST" and path == "/api/v1/session/exchange":
                self._exchange()
                return
            if method == "POST" and path == "/api/v1/session/logout":
                self._logout()
                return
            if method == "POST" and path == "/api/v1/runs":
                session = self._require_mutation()
                self._require_instance_write(session)
                body = self._read_json()
                status, payload = self.app.create_run(body, session)
                self._send_json(status, payload)
                return
            if method == "GET" and path == "/api/v1/runs":
                session = self._session()
                payload = self.app.list_runs()
                if getattr(session, "scoped_readonly", False):
                    # A scoped session sees only its authorized runs — never the
                    # existence/metadata of other runs (RC05).
                    payload = {
                        **payload,
                        "items": [
                            item for item in payload.get("items") or []
                            if str(item.get("run_id") or "") in session.run_ids
                        ],
                        "scoped": True,
                    }
                self._send_json(200, payload)
                return
            match = re.fullmatch(r"/api/v1/runs/([A-Za-z0-9._-]+)", path)
            if method == "GET" and match:
                session = self._session()
                self._require_authorized(session, match.group(1))
                self._send_json(200, status_run(self.app.root, match.group(1)))
                return
            match = re.fullmatch(r"/api/v1/runs/([A-Za-z0-9._-]+)/events", path)
            if method == "GET" and match:
                session = self._session()
                self._require_authorized(session, match.group(1))
                self._stream_events(match.group(1))
                return
            match = re.fullmatch(
                r"/api/v1/runs/([A-Za-z0-9._-]+)/artifacts/([A-Za-z0-9._-]+)/preview", path,
            )
            if method == "GET" and match:
                # S22: anchored preview is run-scoped (a foreign run's artifact
                # can never be addressed, even with a known anchor id).
                session = self._session()
                self._require_authorized(session, match.group(1))
                query = parse_qs(urlsplit(self.path).query)
                self._send_json(
                    200,
                    self._run_artifact_preview(
                        self.app.root, match.group(1), match.group(2), query,
                    ),
                )
                return
            match = re.fullmatch(r"/api/v1/runs/([A-Za-z0-9._-]+)/candidates", path)
            if method == "GET" and match:
                session = self._session()
                self._require_authorized(session, match.group(1))
                self._send_json(200, self.app.candidates(match.group(1)))
                return
            match = re.fullmatch(r"/api/v1/runs/([A-Za-z0-9._-]+)/verdict", path)
            if method == "GET" and match:
                session = self._session()
                self._require_authorized(session, match.group(1))
                self._send_json(200, self.app.verdict(match.group(1)))
                return
            match = re.fullmatch(r"/api/v1/runs/([A-Za-z0-9._-]+)/cancel", path)
            if method == "POST" and match:
                self._mutate_run(match.group(1), lambda body: cancel_run(self.app.root, match.group(1)), status=202)
                return
            match = re.fullmatch(r"/api/v1/runs/([A-Za-z0-9._-]+)/slots/([A-D])/cancel", path)
            if method == "POST" and match:
                self._mutate_run(
                    match.group(1),
                    lambda body: cancel_slot(self.app.root, match.group(1), match.group(2)),
                    status=202,
                )
                return
            match = re.fullmatch(r"/api/v1/runs/([A-Za-z0-9._-]+)/slots/([A-D])/replay", path)
            if method == "POST" and match:
                self._mutate_run(
                    match.group(1),
                    lambda body: replay_slot(self.app.root, match.group(1), match.group(2)),
                    status=202,
                )
                return
            match = re.fullmatch(r"/api/v1/runs/([A-Za-z0-9._-]+)/reveal", path)
            if method == "POST" and match:
                def do_reveal(body):
                    try:
                        return reveal(self.app.root, match.group(1))
                    except JudgePacketError as exc:
                        raise ApiError(409, "REVEAL_REFUSED", str(exc))

                self._mutate_run(match.group(1), do_reveal)
                return
            match = re.fullmatch(r"/api/v1/runs/([A-Za-z0-9._-]+)/freeze", path)
            if method == "POST" and match:
                self._session()
                raise ApiError(409, "FREEZE_CLI_ONLY", "freeze is CLI-only in Phase A")
            match = re.fullmatch(r"/api/v1/runs/([A-Za-z0-9._-]+)/evidence", path)
            if method == "GET" and match:
                session = self._session()
                self._require_authorized(session, match.group(1))
                self._send_json(200, self._evidence_payload(self.app.root, match.group(1)))
                return
            match = re.fullmatch(r"/api/v1/runs/([A-Za-z0-9._-]+)/claims", path)
            if method == "GET" and match:
                session = self._session()
                self._require_authorized(session, match.group(1))
                self._send_json(200, self._claims_payload(self.app.root, match.group(1)))
                return
            match = re.fullmatch(r"/api/v1/runs/([A-Za-z0-9._-]+)/review", path)
            if method == "GET" and match:
                session = self._session()
                self._require_authorized(session, match.group(1))
                self._send_json(200, self._review_payload(self.app.root, match.group(1)))
                return
            match = re.fullmatch(r"/api/v1/runs/([A-Za-z0-9._-]+)/usage", path)
            if method == "GET" and match:
                session = self._session()
                self._require_authorized(session, match.group(1))
                self._send_json(200, self._usage_payload(self.app.root, match.group(1)))
                return
            match = re.fullmatch(r"/api/v1/runs/([A-Za-z0-9._-]+)/verify", path)
            if method == "POST" and match:
                self._mutate_run(match.group(1), self._verify_action(match.group(1)), status=200)
                return
            match = re.fullmatch(r"/api/v1/artifacts/([A-Za-z0-9._-]+)/preview", path)
            if method == "GET" and match:
                # D2: the artifact preview is run-scoped — it resolves only to
                # runs the session is authorized for (a second session must
                # not read a foreign run's artifact by deterministic file id).
                session = self._session()
                if not self._preview_allowed(session, match.group(1)):
                    raise ApiError(403, "RUN_UNAUTHORIZED", "artifact preview requires an authorized run")
                self._send_json(200, self._preview_payload(match.group(1), session=session))
                return
            match = re.fullmatch(r"/api/v1/runs/([A-Za-z0-9._-]+)/deliver", path)
            if method == "POST" and match:
                session = self._require_mutation()
                self._require_authorized(session, match.group(1))
                body = self._read_json()
                with self.app._mutation_lock(match.group(1)):
                    _check_version(self.app.root, match.group(1), body)
                    status, payload = self._deliver_impl(self.app.root, match.group(1), body)
                self._send_json(status, payload)
                return
            match = re.fullmatch(r"/api/v1/runs/([A-Za-z0-9._-]+)/decisions", path)
            if method == "POST" and match:
                session = self._require_mutation()
                self._require_authorized(session, match.group(1))
                body = self._read_json()
                with self.app._mutation_lock(match.group(1)):
                    key = body.get("idempotency_key") or body.get("key")
                    replay = _decision_by_key(
                        self.app.root / "runs" / match.group(1), str(key)
                    ) if key else None
                    if replay is None:
                        # A retry with the SAME key returns the original record
                        # even though the run's seq moved on (10 §1); a new key
                        # must present the current version.
                        _check_version(self.app.root, match.group(1), body)
                    payload = self._decisions_impl(self.app.root, match.group(1), body)
                self._send_json(201, payload)
                return
            match = re.fullmatch(r"/api/v1/runs/([A-Za-z0-9._-]+)/exports", path)
            if method == "POST" and match:
                session = self._require_mutation()
                self._require_authorized(session, match.group(1))
                body = self._read_json()
                with self.app._mutation_lock(match.group(1)):
                    _check_version(self.app.root, match.group(1), body)
                    status, payload = self._export_impl(self.app.root, match.group(1), body)
                self._send_json(status, payload)
                return
            match = re.fullmatch(
                r"/api/v1/runs/([A-Za-z0-9._-]+)/exports/([A-Za-z0-9._-]+)", path,
            )
            if method == "GET" and match:
                # S23: download is run-scoped, authorized, and verifies the
                # export's recorded hash before any bytes leave the server.
                session = self._session()
                self._require_authorized(session, match.group(1))
                self._send_export_download(match.group(1), match.group(2))
                return
            match = re.fullmatch(r"/api/v1/runs/([A-Za-z0-9._-]+)/deliveries", path)
            if method == "GET" and match:
                # S23: version/export inventory for the delivery page. Read-only
                # and run-scoped; the page uses it to show READY/SUPERSEDED and
                # to offer explicit numeric version selection.
                session = self._session()
                self._require_authorized(session, match.group(1))
                self._send_json(200, self._deliveries_impl(self.app.root, match.group(1)))
                return
            match = re.fullmatch(r"/api/v1/plans", path)
            if method == "POST" and match:
                session = self._require_mutation()
                self._require_instance_write(session)
                body = self._read_json()
                status, payload = self._plans_impl(self.app.root, body)
                self._send_json(status, payload)
                return
            match = re.fullmatch(r"/api/v1/packs", path)
            if method == "GET" and match:
                session = self._session()
                self._send_json(200, self._packs_impl(self.app.root))
                return
            if method == "POST" and match:
                session = self._require_mutation()
                self._require_instance_write(session)
                body = self._read_json()
                # S20: no single-shot import. The hard gate refuses anything
                # that is not the explicit preview/confirm protocol.
                mode = body.get("mode")
                if mode == "preview":
                    status, payload = self._packs_preview_impl(
                        self.app.root, body, session,
                    )
                elif mode == "confirm":
                    status, payload = self._packs_confirm_impl(
                        self.app.root, body, session,
                    )
                else:
                    raise ApiError(
                        403, "PACK_IMPORT_DISABLED",
                        "pack import requires mode=preview then mode=confirm",
                    )
                self._send_json(status, payload)
                return
            match = re.fullmatch(r"/api/v1/history/metrics", path)
            if method == "GET" and match:
                session = self._session()
                self._send_json(200, self._history_metrics_impl(session))
                return
            match = re.fullmatch(r"/api/v1/golden-cases", path)
            if method == "POST" and match:
                session = self._require_mutation()
                self._require_instance_write(session)
                body = self._read_json()
                status, payload = self._golden_propose_impl(session, body)
                self._send_json(status, payload)
                return
            match = re.fullmatch(r"/api/v1/golden-cases/([A-Za-z0-9._-]+)/confirm", path)
            if method == "POST" and match:
                session = self._require_mutation()
                self._require_instance_write(session)
                body = self._read_json()
                self._send_json(200, self._golden_confirm_impl(session, match.group(1), body))
                return
            match = re.fullmatch(r"/api/v1/golden-cases/([A-Za-z0-9._-]+)/oracle", path)
            if method == "GET" and match:
                session = self._session()
                # RC05: Oracle/holdout truth is FULL_OPERATOR-only (or an
                # explicit evaluator scope, which this build does not grant).
                if getattr(session, "scoped_readonly", False):
                    raise ApiError(403, "ORACLE_FORBIDDEN", "scoped sessions cannot read oracle truth")
                self._send_json(200, self._golden_show_impl(match.group(1)))
                return
            match = re.fullmatch(r"/api/v1/golden-cases/([A-Za-z0-9._-]+)/tombstone", path)
            if method == "POST" and match:
                session = self._require_mutation()
                self._require_instance_write(session)
                body = self._read_json()
                self._send_json(200, self._golden_tombstone_impl(session, match.group(1), body))
                return
            match = re.fullmatch(r"/api/v1/agents", path)
            if method == "GET" and match:
                session = self._session()
                self._send_json(200, self._agents_impl(session))
                return
            match = re.fullmatch(r"/api/v1/runs/([A-Za-z0-9._-]+)/escalate", path)
            if method == "POST" and match:
                session = self._require_mutation()
                self._require_authorized(session, match.group(1))
                body = self._read_json()
                with self.app._mutation_lock(match.group(1)):
                    _check_version(self.app.root, match.group(1), body)
                    status, payload = self._escalate_impl(self.app.root, match.group(1), body)
                self._send_json(status, payload)
                return
            match = re.fullmatch(r"/api/v1/runs/([A-Za-z0-9._-]+)/apply", path)
            if method == "POST" and match:
                session = self._require_mutation()
                self._require_authorized(session, match.group(1))
                body = self._read_json()
                with self.app._mutation_lock(match.group(1)):
                    _check_version(self.app.root, match.group(1), body)
                    status, payload = self._apply_impl(self.app.root, match.group(1), body)
                self._send_json(status, payload)
                return
            if path.startswith("/api/v1/artifacts/"):
                self._session()
                raise ApiError(404, "ARTIFACT_NOT_FOUND", "artifact is not available")
            raise ApiError(404, "NOT_FOUND", "path not found")
        except ApiError as exc:
            self._error(exc)
        except Exception:
            self._error(ApiError(500, "INTERNAL_ERROR", "internal error"))

    def _mutate_run(self, run_id: str, action, *, status: int = 200) -> None:
        session = self._require_mutation()
        self._require_authorized(session, run_id)
        body = self._read_json()
        with self.app._mutation_lock(run_id):
            _check_version(self.app.root, run_id, body)
            try:
                payload = action(body)
            except SlotError as exc:
                raise ApiError(409, "STATE_CONFLICT", str(exc), retryable=False)
            except (ConfigError, JudgePacketError) as exc:
                raise ApiError(409, "STATE_CONFLICT", str(exc))
        self._send_json(status, payload)

    def _evidence_payload(self, root, run_id: str) -> dict:
        run_dir = Path(root) / "runs" / run_id
        if not run_dir.is_dir():
            raise ApiError(404, "NOT_FOUND", "run not found")
        summary = _load_json_file(run_dir / "evidence" / "manifest-summary.json", {})
        anchors = _load_json_file(run_dir / "evidence" / "anchors.json", {})
        if not summary:
            return {"items": [], "legacy_unverified": True, "extractor_version": None, "next_cursor": None}
        files = {entry.get("file_id"): entry for entry in summary.get("files") or [] if isinstance(entry, dict)}
        items = [
            _anchor_view(anchor, files.get(anchor.get("file_id")))
            for _, anchor in sorted(anchors.items())
            if isinstance(anchor, dict)
        ]
        return {
            "items": items,
            "files": [
                {
                    "file_id": entry.get("file_id"),
                    "relative_path": entry.get("relative_path"),
                    "type": entry.get("type"),
                    "parse_status": entry.get("parse_status"),
                    "size": entry.get("size"),
                    "coverage_limitations": entry.get("coverage_limitations") or [],
                }
                for entry in files.values()
            ],
            "next_cursor": None,
            "extractor_version": summary.get("extractor_version"),
        }

    def _claims_payload(self, root, run_id: str) -> dict:
        """Evidence centre: the REVIEWED ClaimSnapshot, enriched with anchors,
        deterministic L1-L4 checks and operator decisions.

        The old payload re-globbed ``workers/*/result.json``. That is forbidden
        (10 §4): the claims a reviewer sees must be the frozen snapshot the
        review actually produced. A run without a snapshot is reported as
        legacy and projects NO claims rather than borrowing raw worker output.
        """
        run_dir = Path(root) / "runs" / run_id
        if not run_dir.is_dir():
            raise ApiError(404, "NOT_FOUND", "run not found")
        from ..review.claims import ClaimSnapshotError, latest_snapshot

        try:
            snapshot = latest_snapshot(run_dir)
        except ClaimSnapshotError as exc:
            raise ApiError(409, "CLAIM_SNAPSHOT_INVALID", str(exc))

        anchors = _load_json_file(run_dir / "evidence" / "anchors.json", {})
        summary = _load_json_file(run_dir / "evidence" / "manifest-summary.json", {})
        files = {entry.get("file_id"): entry for entry in summary.get("files") or [] if isinstance(entry, dict)}
        persisted = _persisted_checks(run_dir)
        decisions = _decision_rows(run_dir)
        base = {
            "run_id": run_id,
            "anchor_count": len(anchors),
            "check_count": len(persisted),
            "legacy_unverified": snapshot is None,
        }
        if snapshot is None:
            return {
                **base,
                "snapshot": None,
                "claims": [],
                "counts": {"claims": 0, "verified_evidence": 0, "decided": 0},
                "reason": (
                    "this run has no ClaimSnapshot; legacy worker output is not projected "
                    "(re-run the review to produce a hash-bound snapshot)"
                ),
            }

        claims: list[dict] = []
        decided = 0
        with_evidence = 0
        for claim in snapshot.get("claims") or []:
            if not isinstance(claim, dict):
                continue
            claim_id = str(claim.get("claim_id") or "")
            anchor_views = [
                _anchor_view(anchors[ref["anchor_id"]], files.get(anchors[ref["anchor_id"]].get("file_id")))
                for ref in claim.get("evidence_refs") or []
                if isinstance(ref, dict) and isinstance(anchors.get(ref.get("anchor_id")), dict)
            ]
            rejected_views = [
                _anchor_view(anchors[ref["anchor_id"]], files.get(anchors[ref["anchor_id"]].get("file_id")))
                if isinstance(anchors.get(ref.get("anchor_id")), dict) else dict(ref, reason=ref.get("reason"))
                for ref in claim.get("rejected_refs") or [] if isinstance(ref, dict)
            ]
            counter_views = [
                _anchor_view(anchors[item], files.get(anchors[item].get("file_id")))
                for item in (claim.get("counter_evidence") or [])
                if isinstance(item, str) and isinstance(anchors.get(item), dict)
            ]
            history = [item for item in decisions if item.get("claim_id") == claim_id]
            if history:
                decided += 1
            if anchor_views:
                with_evidence += 1
            claims.append({
                "claim_id": claim_id,
                "public_slot": claim.get("public_slot"),
                "source_finding_id": claim.get("source_finding_id"),
                "legacy_claim_id": claim.get("legacy_claim_id"),
                "statement": claim.get("statement"),
                "subject": claim.get("subject"),
                "period": claim.get("period"),
                "amount_decimal": claim.get("amount_decimal"),
                "currency": claim.get("currency"),
                "kind": claim.get("kind"),
                "severity": claim.get("severity"),
                "confidence": claim.get("confidence"),
                "status": claim.get("status"),
                "limitations": claim.get("limitations") or [],
                "recommendation": claim.get("recommendation"),
                "evidence_refs": anchor_views,
                "rejected_refs": rejected_views,
                "unresolved_refs": [
                    {
                        "anchor_id": ref.get("anchor_id"),
                        "reason": ref.get("reason"),
                        "relative_path": ref.get("relative_path"),
                        "locator": ref.get("locator"),
                    }
                    for ref in claim.get("unresolved_refs") or [] if isinstance(ref, dict)
                ],
                "counter_evidence": claim.get("counter_evidence") or [],
                "counter_anchors": counter_views,
                "checks": _claim_check_views(
                    run_dir, claim, anchors, files, persisted=persisted,
                ),
                "decision": history[-1] if history else None,
                "decision_history": history,
            })

        return {
            **base,
            "snapshot": {
                "snapshot_id": snapshot.get("snapshot_id"),
                "version": snapshot.get("version"),
                "snapshot_sha256": snapshot.get("snapshot_sha256"),
                "previous_sha256": snapshot.get("previous_sha256"),
                "input_snapshot_hash": snapshot.get("input_snapshot_hash"),
                "baseline_hash": snapshot.get("baseline_hash"),
                "rubric_hash": snapshot.get("rubric_hash"),
                "public_slots": snapshot.get("public_slots") or [],
                "verified": True,
            },
            "claims": claims,
            "counts": {
                "claims": len(claims),
                "verified_evidence": with_evidence,
                "decided": decided,
            },
        }

    def _review_payload(self, root, run_id: str) -> dict:
        run_dir = Path(root) / "runs" / run_id
        review_dir = run_dir / "review"
        disputes: list[dict] = []
        challenges_by_id: dict[str, dict] = {}
        for path in sorted((review_dir / "challenges").glob("*.json")) if (review_dir / "challenges").exists() else []:
            try:
                item = json.loads(path.read_text(encoding="utf-8"))
                challenges_by_id[item.get("dispute_id")] = item
            except (OSError, json.JSONDecodeError):
                continue
        for path in sorted((review_dir / "disputes").glob("*.json")) if (review_dir / "disputes").exists() else []:
            try:
                dispute = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            record = challenges_by_id.get(dispute.get("dispute_id")) or {}
            # R08 (I3): the Web payload shows the REAL challenger/minority
            # outputs persisted by the review stages — not the frozen empty
            # dispute record.
            dispute["challenges"] = record.get("challenges", dispute.get("challenges") or [])
            dispute["challenge_status"] = record.get("challenge_status", dispute.get("challenge_status"))
            dispute["challenge_reason"] = (
                record.get("challenge_reason", dispute.get("challenge_reason"))
                or None
            )
            dispute["minority_opinions"] = record.get("minority_opinions") or []
            dispute["chief_minority_opinion"] = record.get("chief_minority_opinion")
            dispute["record_hash"] = record.get("record_hash")
            dispute["unmatched_challenges"] = record.get("unmatched_challenges") or []
            disputes.append(dispute)
        correction = None
        correction_path = review_dir / "correction" / "correction.json"
        if correction_path.is_file():
            try:
                correction = json.loads(correction_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                correction = None
        arbitrations = []
        for path in sorted((review_dir / "arbitration").glob("*.json")) if (review_dir / "arbitration").exists() else []:
            try:
                arbitrations.append(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError):
                continue
        judge_reviews = []
        for path in sorted((review_dir / "judges").glob("*.json")) if (review_dir / "judges").exists() else []:
            try:
                item = json.loads(path.read_text(encoding="utf-8"))
                judge_reviews.append(
                    {
                        "role": item.get("role"),
                        "order_seed": item.get("order_seed"),
                        "veto": item.get("veto"),
                        "rationale": item.get("rationale"),
                    }
                )
            except (OSError, json.JSONDecodeError):
                continue
        pending = self._pending_review_items(run_id)
        payload = {
            "disputes": disputes,
            "arbitration_versions": arbitrations,
            "judge_reviews": judge_reviews,
            "pending": pending,
            "correction": correction,
            # 10-core-contracts §4: the reviewed claim set is the document every
            # downstream consumer (decision UI, evidence view, delivery) reads.
            # Exposed with its own content hash so the client can prove it saw
            # exactly what was reviewed.
            "claim_snapshot": self._claim_snapshot_payload(run_dir),
            "decisions": _decision_rows(run_dir),
            "claim_checks": _review_claim_checks(run_dir),
        }
        return payload

    @staticmethod
    def _claim_snapshot_payload(run_dir: Path) -> dict | None:
        """The newest ClaimSnapshot (v2 over v1), verified against its hash.

        A snapshot whose content no longer hashes to its recorded value is
        refused rather than projected — a consumer must never review content it
        cannot prove is the frozen content.
        """
        from ..review.claims import ClaimSnapshotError, latest_snapshot

        try:
            snapshot = latest_snapshot(run_dir)
        except ClaimSnapshotError as exc:
            return {"error": str(exc), "verified": False}
        if snapshot is None:
            return None
        return {
            "snapshot_id": snapshot.get("snapshot_id"),
            "version": snapshot.get("version"),
            "snapshot_sha256": snapshot.get("snapshot_sha256"),
            "previous_sha256": snapshot.get("previous_sha256"),
            "input_snapshot_hash": snapshot.get("input_snapshot_hash"),
            "baseline_hash": snapshot.get("baseline_hash"),
            "rubric_hash": snapshot.get("rubric_hash"),
            "candidate_source": snapshot.get("candidate_source"),
            "public_slots": snapshot.get("public_slots") or [],
            "claims": snapshot.get("claims") or [],
            "refused": snapshot.get("refused") or [],
            "corrections": snapshot.get("corrections") or {},
            "verified": True,
        }

    def _pending_review_items(self, run_id: str) -> list[dict]:
        """Pending items come from REAL L3/L4 check records (never fabricated)."""
        run_dir = Path(self.app.root) / "runs" / run_id
        evidence_dir = run_dir / "evidence"
        if not evidence_dir.exists():
            return []
        checks_path = evidence_dir / "checks.jsonl"
        pending: list[dict] = []
        if checks_path.exists():
            for line in checks_path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if item.get("layer") == "L3" and item.get("support_status") in {"unresolved", "contradicted"}:
                    pending.append({"claim_id": item.get("claim_id"), "kind": "L3", "refs": item.get("evidence_refs") or []})
                elif item.get("layer") == "L4" and item.get("sufficiency_status") in {"insufficient", "disputed"}:
                    pending.append({"claim_id": item.get("claim_id"), "kind": "L4", "refs": item.get("evidence_refs") or []})
        return pending

    def _deliveries_impl(self, root, run_id: str) -> dict:
        """Inventory of delivery versions and exports for one authorized run.

        Read-only. Two independent facts are projected: the version record's
        state (SUPERSEDED markers override it) and whether the recorded
        artifacts still hash to their signed values. A version whose bytes
        changed is reported as TAMPERED, never as READY.
        """
        import hashlib as _hashlib

        run_dir = Path(root) / "runs" / run_id
        deliveries_dir = run_dir / "deliveries"
        versions: list[dict] = []
        superseded: set[tuple[str, int]] = set()
        if deliveries_dir.is_dir():
            for candidate in deliveries_dir.iterdir():
                marker = re.fullmatch(r"(.+)-v(\d+)-superseded\.json", candidate.name)
                if marker and candidate.is_file():
                    superseded.add((marker.group(1), int(marker.group(2))))
            for candidate in deliveries_dir.iterdir():
                match = re.fullmatch(
                    r"([A-Za-z0-9][A-Za-z0-9._-]*)-v(\d+)\.json", candidate.name
                )
                if not match or not candidate.is_file():
                    continue
                delivery_id, version = match.group(1), int(match.group(2))
                from ..delivery.version import DeliveryError, RunContext, delivery_version_record

                try:
                    record = delivery_version_record(
                        RunContext(run_dir), delivery_id=delivery_id, version=version
                    )
                except (DeliveryError, ValueError):
                    record = None
                if not isinstance(record, dict):
                    versions.append({
                        "delivery_id": delivery_id, "version": version,
                        "state": "CORRUPT", "exportable": False,
                    })
                    continue
                state = str(record.get("state") or "UNKNOWN")
                if (delivery_id, version) in superseded:
                    state = "SUPERSEDED"
                hashes = record.get("artifact_hashes") or {}
                verified = state == "READY"
                if verified:
                    for key, artifact in (
                        ("json_file_sha256", deliveries_dir / delivery_id / f"v{version}.json"),
                        ("md_file_sha256", deliveries_dir / delivery_id / f"v{version}.md"),
                    ):
                        if not artifact.is_file() or _hashlib.sha256(
                            artifact.read_bytes()
                        ).hexdigest() != hashes.get(key):
                            verified = False
                            break
                if state == "READY" and not verified:
                    state = "TAMPERED"
                versions.append({
                    "delivery_id": delivery_id,
                    "version": version,
                    "state": state,
                    "exportable": state == "READY",
                    "delivery_strategy": record.get("delivery_strategy"),
                    "artifact_hashes": hashes,
                    "validation": record.get("validation"),
                    "created_at": record.get("created_at"),
                    "ready_at": record.get("ready_at"),
                    "superseded_reason": record.get("superseded_reason"),
                })
        versions.sort(key=lambda item: (item["delivery_id"], item["version"]))
        exports: list[dict] = []
        exports_dir = deliveries_dir / "exports"
        if exports_dir.is_dir():
            for candidate in exports_dir.glob("*.json"):
                try:
                    record = json.loads(candidate.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                if not isinstance(record, dict) or record.get("run_id") != run_id:
                    continue
                exports.append({
                    "export_id": record.get("export_id"),
                    "delivery_id": record.get("delivery_id"),
                    "version": record.get("version"),
                    "format": record.get("format"),
                    "path": record.get("path"),
                    "sha256": record.get("sha256"),
                    "render_status": record.get("render_status"),
                    "coverage_limitations": record.get("coverage_limitations") or [],
                    "download_url": f"/api/v1/runs/{run_id}/exports/{record.get('export_id')}",
                })
        exports.sort(key=lambda item: (item.get("version") or 0, item.get("format") or ""))
        return {"run_id": run_id, "versions": versions, "exports": exports}

    def _export_impl(self, root, run_id: str, body: dict):
        from ..delivery.export import ExportError, export_delivery
        from ..runtime.events import append as append_event

        fmt = body.get("format")
        if fmt not in {"word", "excel", "pdf", "markdown", "json"}:
            raise ApiError(
                422, "UNSUPPORTED_FORMAT",
                "format must be word, excel, pdf, markdown or json",
            )
        run_dir = Path(root) / "runs" / run_id
        delivery_id = str(body.get("delivery_id") or run_id)
        # Validate BEFORE any glob: a simple name only. A delivery_id that is
        # interpolated into a glob pattern is otherwise the attack surface
        # (traversal out of deliveries/, wildcard matching other deliveries).
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", delivery_id):
            raise ApiError(
                422, "INVALID_DELIVERY_ID", "delivery_id must be a simple name without path or wildcard characters"
            )
        requested_version = body.get("version")
        delivery_dir = run_dir / "deliveries"
        version_dir = delivery_dir / delivery_id
        if requested_version is not None:
            # An explicit version is loaded exactly; it is never silently
            # substituted with the latest one.
            try:
                requested_version = int(requested_version)
            except (TypeError, ValueError):
                raise ApiError(422, "INVALID_VERSION", "version must be an integer")
            version_path = version_dir / f"v{requested_version}.json"
            if not version_path.is_file():
                raise ApiError(404, "NOT_FOUND", f"delivery {delivery_id} has no version {requested_version}")
            try:
                doc = json.loads(version_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise ApiError(409, "STREAM_CORRUPT", f"delivery version unreadable: {exc}")
        else:
            available: list[tuple[int, Path]] = []
            if version_dir.is_dir():
                for candidate in version_dir.glob("v*.json"):
                    match = re.fullmatch(r"v(\d+)\.json", candidate.name)
                    if match and candidate.is_file():
                        available.append((int(match.group(1)), candidate))
            if not available:
                raise ApiError(409, "STATE_CONFLICT", "no delivery version to export")
            # Highest integer version — never lexicographic (v10 sorts before v2).
            try:
                doc = json.loads(max(available, key=lambda item: item[0])[1].read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise ApiError(409, "STREAM_CORRUPT", f"delivery version unreadable: {exc}")
        source_bytes = (
            sum(path.stat().st_size for path in (run_dir / "evidence").rglob("*") if path.is_file())
            if (run_dir / "evidence").exists()
            else 0
        )
        try:
            record = export_delivery(
                doc, output_dir=delivery_dir, fmt=fmt, source_bytes=source_bytes
            )
        except ExportError as exc:
            append_event(
                run_dir / "events.jsonl",
                "EXPORT_REFUSED",
                {"reason": str(exc)[:200], "format": fmt, "delivery_id": doc.get("delivery_id")},
                idempotency_key=f"export-refused:{doc.get('delivery_id')}:{doc.get('version')}:{fmt}:{str(exc)[:40]}",
                stream_id=run_id,
                run_id=run_id,
            )
            raise ApiError(
                409 if "exists" in str(exc) or "ratio" in str(exc) else 422,
                "EXPORT_REFUSED",
                str(exc),
            )

        exports_dir = run_dir / "deliveries" / "exports"
        exports_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        record["run_id"] = run_id
        (exports_dir / f"{record['export_id']}.json").write_text(
            json.dumps(record, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
        )
        append_event(
            run_dir / "events.jsonl",
            "DELIVERY_EXPORTED",
            {
                "export_id": record["export_id"], "format": fmt,
                "path": record["path"], "sha256": record["sha256"],
            },
            idempotency_key=f"export:{record['delivery_id']}:{record['version']}:{fmt}",
            stream_id=run_id,
            run_id=run_id,
            visibility="public",
        )
        record.pop("repo", None)
        record.pop("git_common_dir", None)
        record.pop("target_head", None)
        record["download_url"] = f"/api/v1/runs/{run_id}/exports/{record['export_id']}"
        return 201, record

    #: CR-004: identity-bearing fields a pre-reveal usage payload must omit.
    _USAGE_IDENTITY_KEYS = frozenset({
        "worker_id", "attempt_id", "requested", "observed", "request_id",
        "session_id", "magpie_correlation", "raw_usage",
    })

    def _usage_payload(self, root, run_id: str) -> dict:
        """Run usage (actual/estimated/unknown honestly visible, C-T11)."""
        from ..runtime.usage import load_usage

        run_dir = Path(root) / "runs" / run_id
        records = load_usage(run_dir)
        unknown_cost = [r for r in records if r.get("cost_status") == "unknown"]
        # CR-004: until the blind reveal, usage records must stay anonymous —
        # attempt ids (and any embedded worker id) disclose which agent sits
        # behind each slot. Aggregate token/cost/duration/status stay intact.
        if _run_manifest(root, run_id).get("blind_state") == "REVEALED":
            return {
                "records": records,
                "unknown_cost_records": len(unknown_cost),
                "identity_redacted": False,
                "note": "unknown costs are visible as null + warnings — never recorded as 0",
            }
        redacted: list[dict] = []
        for record in records:
            if not isinstance(record, dict):
                continue
            item = {
                key: value for key, value in record.items()
                if key not in self._USAGE_IDENTITY_KEYS
            }
            extra = item.get("extra")
            if isinstance(extra, dict):
                item["extra"] = {
                    key: value for key, value in extra.items()
                    if key not in self._USAGE_IDENTITY_KEYS
                }
            item["identity_redacted"] = True
            redacted.append(item)
        return {
            "records": redacted,
            "unknown_cost_records": len(unknown_cost),
            "identity_redacted": True,
            "note": (
                "unknown costs are visible as null + warnings — never recorded as 0; "
                "attempt/worker identity is omitted until the blind reveal"
            ),
        }

    def _plans_impl(self, root, body: dict):
        """POST /plans: preview a frozen execution plan (public-safe)."""
        from ..strategy.planner import PlanError, build_execution_plan

        task_text = body.get("task_text")
        workspace_type = body.get("workspace_type", "Document")
        input_hash = str(body.get("input_hash") or "")
        if not input_hash and body.get("input_handle"):
            # Content hash computed server-side from the authorized handle.
            try:
                entry = resolve_handle(root, body["input_handle"], expected_kind="input")
                from ..workspaces import content_input_hash

                input_hash = content_input_hash(Path(entry["path"]), workspace_type=workspace_type)
            except HandleError as exc:
                raise ApiError(403, "HANDLE_UNAUTHORIZED", str(exc))
        pack_ref = body.get("pack_ref") or body.get("pack")
        # Same defaults as CLI `arena plan` / POST /runs: config-sourced
        # race_type + strategy_budget keep one hash across all three surfaces.
        config_path = None
        if isinstance(body.get("config_ref"), str) and body["config_ref"].strip():
            try:
                config_path = Path(resolve_handle(root, body["config_ref"], expected_kind="config")["path"])
            except HandleError as exc:
                raise ApiError(403, "HANDLE_UNAUTHORIZED", str(exc))
        resolved = resolve_config(config_path, root=root)
        race_type = body.get("race_type") or resolved.config.race_type
        review_depth = body.get("review_depth", "Standard")
        strategy = body.get("strategy") or resolved.config.strategy
        pack_hash = None
        if pack_ref:
            from ..strategy.taskpacks import PackInjectionError, pack_hash_for_ref

            try:
                pack_hash = pack_hash_for_ref(root, str(pack_ref))
            except PackInjectionError as exc:
                raise ApiError(404, "PACK_NOT_FOUND", str(exc))
        try:
            plan = build_execution_plan(
                task_text=task_text or "",
                input_hash=input_hash,
                workspace_type=workspace_type,
                race_type=race_type,
                review_depth=review_depth,
                strategy=strategy,
                permissions=body.get("permissions") or {},
                limits=body.get("limits") or {},
                risk=body.get("risk"),
                pack_ref=pack_ref,
                pack_hash=pack_hash,
                strategy_budget=getattr(resolved.config, "strategy_budget", {}),
            )
        except PlanError as exc:
            raise ApiError(422, "INVALID_PLAN", str(exc))
        plans_dir = Path(root) / "plans"
        plans_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        plan_path = plans_dir / f"{plan['plan_hash']}.json"
        self._persist_json(plan_path, plan)
        from ..runtime.events import append as append_event

        append_event(
            plans_dir.parent / "plans-events.jsonl",
            "PLAN_FROZEN",
            {"plan_hash": plan["plan_hash"], "policy_hash": plan["policy_hash"]},
            idempotency_key=f"plan:{plan['plan_hash']}",
            stream_id="plans",
            run_id=plan["plan_hash"][:16],
            visibility="public",
        )
        return 201, {"plan_hash": plan["plan_hash"], "policy_hash": plan["policy_hash"]}

    def _packs_impl(self, root) -> dict:
        """GET /packs: built-in + runtime packs, hash-verified when registered."""
        from ..taskpacks.loader import (PackError, compute_pack_hash,
                                        registration_state)

        repo_packs = Path(__file__).resolve().parents[3] / "packs"
        packs = []
        for base, source in ((Path(root) / "packs", "runtime"), (repo_packs, "builtin")):
            if not base.is_dir():
                continue
            for pack_dir in sorted(base.iterdir()):
                if not pack_dir.is_dir() or pack_dir.name.startswith("."):
                    continue
                for version_dir in sorted(pack_dir.iterdir()):
                    doc_path = version_dir / "pack.yaml"
                    if not version_dir.is_dir() or not doc_path.is_file():
                        continue
                    try:
                        doc = json.loads(doc_path.read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError):
                        continue
                    entry = {
                        "pack_id": doc.get("id"),
                        "version": doc.get("version"),
                        "workspace_type": doc.get("workspace_type"),
                        "roles": doc.get("roles"),
                        "permissions": doc.get("permissions") or {},
                        "source": source,
                        "pack_hash": compute_pack_hash(version_dir),
                        "registration": "builtin" if source == "builtin" else None,
                        "verified": True if source == "builtin" else None,
                    }
                    if source == "runtime":
                        try:
                            entry.update(registration_state(root, version_dir))
                        except PackError as exc:
                            raise ApiError(500, "PACK_REGISTRY_CORRUPT", str(exc))
                    packs.append(entry)
        return {"packs": packs}

    @staticmethod
    def _decode_pack_body(body: dict) -> tuple[bytes, str, str]:
        import base64

        encoded = body.get("pack_bytes_base64")
        source_ref = str(body.get("source_ref") or "")
        authorization_ref = str(body.get("authorization_ref") or "")
        if not encoded:
            raise ApiError(422, "MISSING_PACK_FIELDS", "pack_bytes_base64 is required")
        try:
            payload = base64.b64decode(str(encoded), validate=True)
        except Exception as exc:
            raise ApiError(422, "INVALID_PACK_BYTES", str(exc))
        return payload, source_ref, authorization_ref

    def _packs_preview_impl(self, root, body: dict, session):
        """POST /packs mode=preview: read-only validation + one-time token."""
        from ..taskpacks.loader import PackError, preview_pack

        payload, source_ref, authorization_ref = self._decode_pack_body(body)
        try:
            preview = preview_pack(
                root, pack_bytes=payload,
                source_ref=source_ref, authorization_ref=authorization_ref,
                session_token=session.session_token,
                instance_id=self.app.instance_id,
                pack_id=(str(body["pack_id"]) if body.get("pack_id") else None),
                version=(str(body["version"]) if body.get("version") else None),
            )
        except PackError as exc:
            raise ApiError(422, "PACK_IMPORT_REFUSED", str(exc))
        return 200, preview

    def _packs_confirm_impl(self, root, body: dict, session):
        """POST /packs mode=confirm: consume the token and publish atomically."""
        from ..taskpacks.loader import PackError, confirm_pack

        payload, _, _ = self._decode_pack_body(body)
        try:
            result = confirm_pack(
                root, confirm_token=str(body.get("confirm_token") or ""),
                pack_bytes=payload,
                idempotency_key=str(body.get("idempotency_key") or ""),
                session_token=session.session_token,
                instance_id=self.app.instance_id,
            )
        except PackError as exc:
            raise ApiError(422, "PACK_IMPORT_REFUSED", str(exc))
        return 201, result

    @staticmethod
    def _production_attempt_counts(root) -> list[dict]:
        """Production cohort attempts from the run index — REAL states only.

A run that failed/was cancelled/tombstoned is never reported completed
(D-T08 honest denominators); unmappable states stay 'unknown'.
"""
        attempts = []
        path = Path(root) / "runs" / "catalog.jsonl"
        if path.is_file():
            from ..runtime.events import replay as _replay

            for record in _replay(path):
                event = record.event
                if event.get("kind") != "RUN_REGISTERED":
                    continue
                run_id = (event.get("payload") or {}).get("run_id", "")
                status = "unknown"
                manifest_path = Path(root) / "runs" / run_id / "manifest.json"
                if manifest_path.is_file():
                    try:
                        state = json.loads(manifest_path.read_text(encoding="utf-8")).get("run_state")
                        status = {
                            "COMPLETED": "completed", "AWAITING_JUDGE": "completed",
                            "FAILED": "failed", "CANCELLED": "cancelled",
                            "INTERRUPTED": "crashed",
                        }.get(state, "unknown")
                    except (OSError, json.JSONDecodeError):
                        status = "unknown"
                attempts.append({"status": status})
        return attempts

    @staticmethod
    def _track_attempt_counts(root) -> list[dict]:
        """Controlled cohort attempts from the tracks-catalog (never production runs)."""
        attempts = []
        catalog = Path(root) / "benchmark" / "tracks-catalog.jsonl"
        if catalog.is_file():
            from ..runtime.events import replay as _replay

            for record in _replay(catalog):
                event = record.event
                if event.get("kind") == "TRIAL_CREATED":
                    attempts.append({"status": (event.get("payload") or {}).get("status", "incomplete")})
        return attempts

    @staticmethod
    def _confirmed_verified_points(root) -> list[str]:
        points = []
        golden_catalog = Path(root) / "benchmark" / "golden-catalog.jsonl"
        if golden_catalog.is_file():
            from ..runtime.events import replay as _replay

            for record in _replay(golden_catalog):
                event = record.event
                if event.get("kind") == "GOLDEN_CASE_CONFIRMED":
                    case = (event.get("payload") or {}).get("case") or {}
                    points.append(case.get("point_id") or case.get("case_id"))
        return points

    def _history_metrics_impl(self, session):
        """GET /history/metrics: cohort-split snapshots from the SAME
        aggregation core as CLI `arena history` (R11 C3: identical inputs,
        identical keys — oracle resolution happens inside aggregation).

        S16: ``cohort`` now really filters the facts, and a session that holds
        only scoped grants receives ONLY those runs. Handing a scoped session
        the full cohort statistics would leak every other run's existence and
        results through aggregate numbers (11 §1: "scope 仅授权 Run 数据，不把
        全量统计给 scoped A").
        """
        import arena.benchmark.aggregation as aggregation

        root = self.app.root
        # A session with a restricted run set is scoped: it gets aggregate
        # numbers for its own runs only. A full session (no per-run grant list)
        # keeps the whole cohort.
        # RC05: a scoped session with zero grants must get EMPTY aggregates, not
        # the global cohort (empty run_ids is not "full operator").
        if getattr(session, "scoped_readonly", False):
            scope = sorted(session.run_ids)
        else:
            scope = sorted(session.run_ids) if session.run_ids else None
        cohorts = [
            aggregation.evaluate(root, cohort=cohort_name, scope=scope)
            for cohort_name in ("production", "track")
        ]
        return {
            "cohorts": cohorts,
            "metric_definition_version": aggregation.METRIC_DEFINITION_VERSION,
            "scoped": scope is not None,
        }

    def _golden_propose_impl(self, session, body: dict):
        """POST /golden-cases: propose (pending) — Web interactive session only."""
        import arena.benchmark.golden as golden

        try:
            record = golden.propose(
                self.app.root,
                case_id=str(body.get("case_id") or ""),
                version=str(body.get("version") or ""),
                input_hash=str(body.get("input_hash") or ""),
                oracle_version=str(body.get("oracle_version") or ""),
                split=str(body.get("split") or ""),
                claim=str(body.get("claim") or ""),
                project_id=body.get("project_id"),
                task_family=body.get("task_family"),
                near_duplicate_key=body.get("near_duplicate_key"),
                provenance=body.get("provenance"),
            )
        except golden.GoldenError as exc:
            code = "SPLIT_LEAK_RISK" if isinstance(exc, golden.GoldenLeakRisk) else "GOLDEN_ENTRY_REFUSED"
            raise ApiError(409 if code == "SPLIT_LEAK_RISK" else 422, code, str(exc))
        return 201, {"case_id": record["case_id"], "version": record["version"], "status": "pending"}

    def _golden_confirm_impl(self, session, case_id: str, body: dict):
        """POST /golden-cases/{id}/confirm — interactive session binds the reviewed oracle."""
        import arena.benchmark.golden as golden

        try:
            confirmed = golden.confirm(
                self.app.root,
                case_id=case_id,
                version=str(body.get("version") or ""),
                redaction_confirmed=bool(body.get("redaction_confirmed")),
                authorization_ref=str(body.get("authorization_ref") or ""),
                reason=str(body.get("reason") or ""),
                oracle_reviewed_hash=str(body.get("oracle_reviewed_hash") or ""),
                channel="web_interactive",  # derived from the authenticated session, never the body
                actor="human",
                human_reviewer=getattr(session, "label", None) or "web-operator",
            )
        except golden.GoldenLeakRisk as exc:
            raise ApiError(409, "SPLIT_LEAK_RISK", str(exc))
        except golden.GoldenPending as exc:
            raise ApiError(409, "GOLDEN_PENDING", str(exc))
        except golden.GoldenError as exc:
            raise ApiError(409 if "PENDING" in str(exc).upper() or "leak" in str(exc).lower() else 422,
                          "GOLDEN_PENDING" if "pending" in str(exc).lower() else "GOLDEN_ENTRY_REFUSED",
                          str(exc))
        return {"case_id": confirmed["case_id"], "version": confirmed["version"], "status": "confirmed"}

    def _golden_show_impl(self, case_id: str):
        """GET /golden-cases/{id}/oracle — session-visible oracle text (audit event)."""
        import arena.benchmark.golden as golden

        try:
            record = golden.show(self.app.root, case_id=case_id)
        except golden.GoldenError as exc:
            raise ApiError(404, "NOT_FOUND", str(exc))
        return {"case_id": record["case_id"], "version": record["version"], "claim": record["claim"]}

    def _golden_tombstone_impl(self, session, case_id: str, body: dict):
        """POST /golden-cases/{id}/tombstone — authorization + reason required."""
        import arena.benchmark.golden as golden

        try:
            record = golden.tombstone(
                self.app.root,
                case_id=case_id,
                version=str(body.get("version") or ""),
                authorization_ref=str(body.get("authorization_ref") or ""),
                reason=str(body.get("reason") or ""),
            )
        except golden.GoldenEntryRefused as exc:
            raise ApiError(409, "GOLDEN_REFERENCED", str(exc)) if "referenced" in str(exc) else ApiError(422, "GOLDEN_ENTRY_REFUSED", str(exc))
        except golden.GoldenError as exc:
            # Client errors (empty/unknown version, not-yet-confirmed case) —
            # never a 500 (N1).
            raise ApiError(422, "GOLDEN_TOMBSTONE_REFUSED", str(exc))
        return record

    def _agents_impl(self, session=None) -> dict:
        """GET /agents: effective, safe capability/config view.

        Three facts stay separate (T04), exactly as the runner records them per
        run: ``requested`` (agent config), ``configured`` (model expectation /
        preflight) and ``observed`` (the CLI envelope of a real attempt). A
        directory entry or a configured model never implies the worker actually
        ran that model; with no run evidence the status is ``configured_only``
        or ``unobserved``, never "verified".

        Never returns credentials, commands or private paths: only booleans and
        the effective model/effort strings the operator already configured.

        CR-004/RC05: evidence aggregation is session-scoped — a SCOPED_READ_ONLY
        session never sees model evidence from a run outside its explicit
        grant, and no session sees ``observed`` evidence from a run whose blind
        identity is not yet revealed (the slot→agent mapping is still sealed).
        """
        from ..config import default_config, resolve_config

        scoped = bool(getattr(session, "scoped_readonly", False))
        granted = set(getattr(session, "run_ids", set()) or set()) if scoped else None
        config_source = "default"
        config_error = None
        expectations: dict = {}
        try:
            resolved = resolve_config(None, root=self.app.root)
            agents_config = resolved.config.agents
            config_source = resolved.source
            expectations = resolved.config.model_expectations or {}
            capability_probe = bool(getattr(resolved.config, "capability_probe", True))
            environment_policy = getattr(resolved.config, "environment_policy", None)
        except Exception as exc:  # unreadable ambient config: honest fallback
            agents_config = default_config().agents
            config_error = type(exc).__name__
            capability_probe = True
            environment_policy = None

        # Latest attempt evidence per agent, from the runs' frozen manifests.
        latest: dict[str, dict] = {}
        runs_root = Path(self.app.root) / "runs"
        candidates = sorted(
            runs_root.glob("*/manifest.json"), key=lambda path: path.stat().st_mtime, reverse=True
        ) if runs_root.is_dir() else []
        for manifest_path in candidates:
            run_id = manifest_path.parent.name
            if scoped and run_id not in granted:
                continue  # RC05: a scoped session never aggregates foreign runs
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if manifest.get("blind_state") != "REVEALED":
                continue  # CR-004: observed evidence is identity until reveal
            # Attempt-scoped evidence lives on the worker record (observed may
            # differ per attempt); the manifest-level copy is the run-start
            # snapshot. Prefer the worker's current record, fall back to the
            # manifest one.
            evidence: dict = {}
            workers = manifest.get("workers") or {}
            if isinstance(workers, dict):
                for agent_id, worker in workers.items():
                    if isinstance(worker, dict) and isinstance(worker.get("model_evidence"), dict):
                        evidence[agent_id] = worker["model_evidence"]
            manifest_evidence = manifest.get("model_evidence") or {}
            if isinstance(manifest_evidence, dict):
                for agent_id, record in manifest_evidence.items():
                    evidence.setdefault(agent_id, record)
            for agent_id, record in evidence.items():
                if agent_id in latest or not isinstance(record, dict):
                    continue
                latest[agent_id] = {"run_id": run_id, **record}
            if len(latest) >= len(agents_config):
                break

        agents = []
        for name, agent in agents_config.items():
            requested = latest.get(name, {}).get("requested") or {
                "model": getattr(agent, "model", None),
                "effort": getattr(agent, "effort", None),
                "source": "agent_config" if (getattr(agent, "model", None) or getattr(agent, "effort", None)) else "inherit",
            }
            configured = latest.get(name, {}).get("configured") or {
                "expectation": expectations.get(name),
                "preflight": None,
                "source": "model_expectations" if name in expectations else "not_configured",
            }
            observed = latest.get(name, {}).get("observed") or {
                "model": None, "provider": None, "reason": "no_run_evidence"
            }
            observed_model = observed.get("model") if isinstance(observed, dict) else None
            if observed_model:
                status = "observed"
            elif configured.get("expectation") or requested.get("model"):
                status = "configured_only"
            else:
                status = "unobserved"
            agents.append({
                "agent_id": name,
                "enabled": bool(getattr(agent, "enabled", True)),
                "command_configured": bool(getattr(agent, "command", None)),
                "model": getattr(agent, "model", None),
                "effort": getattr(agent, "effort", None),
                "requested": requested,
                "configured": configured,
                "observed": observed,
                "verification": {
                    "status": status,
                    "observed_model": observed_model,
                    "observed_provider": (observed or {}).get("provider") if isinstance(observed, dict) else None,
                    "reason": (observed or {}).get("reason") if isinstance(observed, dict) else None,
                    "run_id": (latest.get(name) or {}).get("run_id"),
                },
                "capabilities": {
                    "capability_probe": capability_probe,
                    "environment_policy": environment_policy,
                    "structured_output": True,
                },
                "restrictions": {
                    "shell": False,
                    "network": False,
                    "private_paths": "never exposed",
                },
            })
        return {
            "agents": agents,
            "config_source": config_source,
            "config_error": config_error,
            "evidence_note": (
                "observed 只来自真实 attempt 的 CLI envelope；没有运行证据时为 "
                "configured_only/unobserved，不凭配置宣称已验证"
            ),
        }

    def _escalate_impl(self, root, run_id: str, body: dict):
        """POST /runs/{id}/escalate: versioned escalation inside VERIFYING/JUDGING."""
        from ..strategy.escalation import ESCALATION_REFUSED_STATES, EscalationError, record_escalation

        manifest_path = Path(root) / "runs" / run_id / "manifest.json"
        if not manifest_path.exists():
            raise ApiError(404, "NOT_FOUND", "run not found")
        manifest = {}
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ApiError(409, "STREAM_CORRUPT", f"run manifest unreadable: {exc}")
        # CR-022: BLOCKED/INTERRUPTED are terminal too; the authoritative
        # (event-stream derived) check runs inside record_escalation — this
        # manifest pre-check only produces the earlier STATE_CONFLICT shape.
        if manifest.get("run_state") in ESCALATION_REFUSED_STATES:
            raise ApiError(409, "STATE_CONFLICT", "escalation refused: run is terminal")
        try:
            record = record_escalation(
                Path(root) / "runs" / run_id,
                run_id=run_id,
                reason=str(body.get("reason") or ""),
                trigger=str(body.get("trigger") or "major_dispute"),
                budget_delta=body.get("budget_delta"),
                authorization_ref=body.get("authorization_ref"),
                model_combination_diff=body.get("model_combination_diff"),
                substitute_not_equivalent=bool(body.get("substitute_not_equivalent")),
                run_state=manifest.get("run_state"),
                runs_root=Path(root) / "runs",
            )
        except EscalationError as exc:
            from ..runtime.events import append as append_event

            append_event(
                Path(root) / "runs" / run_id / "events.jsonl",
                "ESCALATION_REJECTED",
                {"reason": str(exc)[:200], "trigger": body.get("trigger")},
                # The key must bind the REQUEST (normalized reason), not the
                # exception wording — the same request rejected twice is one event.
                idempotency_key=(
                    f"escalation-rejected:{run_id}:{body.get('trigger')}:"
                    f"{hashlib.sha256((str(body.get('reason') or '') + '|' + str(body.get('trigger') or '')).encode()).hexdigest()[:16]}"
                ),
                stream_id=run_id,
                run_id=run_id,
            )
            raise ApiError(409, "ESCALATION_REFUSED", str(exc))
        return 201, {"version": record["version"], "trigger": record["trigger"]}

    def _apply_impl(self, root, run_id: str, body: dict):
        # CR-030: approve/apply are CLI-only (the handler 403s them), so only
        # the plan/preview/verify callables are imported here.
        from ..delivery.build_apply import (
            ApplyError,
            plan_apply,
            verify_apply,
        )
        from pathlib import Path as _Path

        mode = body.get("mode")
        if mode not in {"plan", "preview", "approve", "apply", "verify"}:
            raise ApiError(422, "INVALID_SCHEMA", "mode must be plan/preview/approve/apply/verify")
        run_dir = _Path(root) / "runs" / run_id
        manifest_path = run_dir / "manifest.json"
        repo = None
        if manifest_path.exists():
            try:
                repo = json.loads(manifest_path.read_text(encoding="utf-8")).get("source_root")
            except (OSError, json.JSONDecodeError):
                repo = None
        if not repo:
            raise ApiError(409, "STATE_CONFLICT", "run has no source repo")
        plan_hash = body.get("plan_hash")
        if mode in {"approve", "apply", "verify"} and not plan_hash:
            raise ApiError(422, "INVALID_SCHEMA", "plan_hash is required")
        manifest_path = run_dir / "manifest.json"
        manifest = {}
        if manifest_path.exists():
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                manifest = {}
        if manifest.get("workspace_type") != "Build":
            raise ApiError(409, "STATE_CONFLICT", "apply is only available for Build runs")
        run_state = manifest.get("run_state") or "CREATED"
        revealed = run_state in {"COMPLETED", "DELIVERED"} and manifest.get("blind_state") == "REVEALED"
        if mode in {"plan", "approve", "apply", "verify"} and not revealed:
            raise ApiError(409, "STATE_CONFLICT", "apply requires a revealed terminal run")
        if mode in {"approve", "apply"}:
            # ADR-R03: Build actual approval/Apply is CLI-only. The Web
            # surface is read-only for real plans — this is a backend
            # rejection, not a hidden button. Authoritative BEFORE any plan
            # bookkeeping so an authorized request can never reach Apply.
            raise ApiError(
                403, "CLI_ONLY",
                "Build approve/apply is CLI-only; the Web surface is read-only for plans",
            )
        plans_dir = run_dir / "apply" / "plan.json"
        stored_plan = {}
        if plans_dir.exists():
            try:
                stored_plan = json.loads(plans_dir.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                stored_plan = {}
        if mode in {"approve", "apply", "verify"} and stored_plan.get("plan_hash") != plan_hash:
            raise ApiError(409, "STATE_CONFLICT", "unknown plan_hash: no persisted plan matches")
        plan = stored_plan
        try:
            if mode == "plan":
                # R03/ADR-R03: the Web surface must NOT fabricate an empty
                # plan (plan_apply(repo, files=[], patches={}) is a fake).
                # A real plan binds the frozen winner diff: base HEAD,
                # changed files, patch hashes, result hash — or it is
                # explicit no_changes. CLI builds real plans from the
                # operator-specified diff.
                binding_path = run_dir / "apply" / "winner-binding.json"
                binding = {}
                if binding_path.exists():
                    try:
                        binding = json.loads(binding_path.read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError):
                        binding = {}
                if not isinstance(binding, dict) or not binding:
                    raise ApiError(
                        409,
                        "PLAN_NOT_FROZEN",
                        "no frozen winner diff binding; real plans are CLI-only",
                    )
                # RC04: the binding must match the hash frozen in VERDICT_FROZEN;
                # a hand-edited binding file is never a plan source.
                from ..runtime.events import replay as _replay_events

                frozen = None
                events_path = run_dir / "events.jsonl"
                if events_path.exists():
                    for record in _replay_events(events_path):
                        if record.event.get("kind") != "VERDICT_FROZEN":
                            continue
                        apply_binding = (record.event.get("payload") or {}).get("apply_binding") or {}
                        if apply_binding.get("status") == "written":
                            frozen = dict(apply_binding)
                            frozen["verdict_hash"] = (
                                (record.event.get("payload") or {}).get("verdict_hash")
                            )
                if frozen is None:
                    raise ApiError(409, "PLAN_NOT_FROZEN", "no frozen apply binding event")
                binding_sha256 = hashlib.sha256(binding_path.read_bytes()).hexdigest()
                if frozen.get("binding_sha256") != binding_sha256:
                    raise ApiError(409, "PLAN_NOT_FROZEN", "winner binding does not match its frozen hash")
                if binding.get("base_head") != frozen.get("base_head"):
                    raise ApiError(409, "PLAN_NOT_FROZEN", "winner binding base head differs from the frozen event")
                files = sorted(str(f) for f in (binding.get("files") or []))
                patches = {str(k): str(v) for k, v in (binding.get("patches") or {}).items()}
                deletions = sorted(str(f) for f in (binding.get("deletions") or []))
                modes = {str(k): int(v) for k, v in (binding.get("modes") or {}).items()}
                if not files and not patches and not deletions:
                    if binding.get("no_changes") is True:
                        payload = plan_apply(
                            repo, files=[], patches={}, deletions=[], modes={},
                            expected_head=binding.get("base_head"),
                            run_id=run_id, source="frozen_winner",
                            binding={
                                "binding_sha256": binding_sha256,
                                "verdict_hash": frozen.get("verdict_hash"),
                                "winning_worker": frozen.get("winning_worker"),
                            },
                            allow_empty=True,
                        )
                        payload["no_changes"] = True
                        self._persist_json(plans_dir, payload)
                        self._emit_apply_event(run_dir, payload, "PLANNED")
                        return 200, {k: v for k, v in payload.items() if k != "repo"}
                    raise ApiError(
                        409,
                        "PLAN_NOT_FROZEN",
                        "no frozen winner diff binding; real plans are CLI-only",
                    )
                payload = plan_apply(
                    repo,
                    files=files,
                    patches=patches,
                    deletions=deletions,
                    modes=modes,
                    expected_head=binding.get("base_head"),
                    run_id=run_id,
                    source="frozen_winner",
                    binding={
                        "binding_sha256": binding_sha256,
                        "verdict_hash": frozen.get("verdict_hash"),
                        "winning_worker": frozen.get("winning_worker"),
                    },
                )
                self._persist_json(plans_dir, payload)
                self._emit_apply_event(run_dir, payload, "PLANNED")
                return 200, {k: v for k, v in payload.items() if k != "repo"}
            if mode == "preview":
                return 200, {"mode": "preview", "plan_hash": plan_hash, "note": "preview records no writes"}
            approvals_dir = run_dir / "apply" / "approvals"
            approval_path = approvals_dir / f"{plan['plan_hash']}.json"
            # CR-030: the former approve/apply bodies here were UNREACHABLE —
            # the CLI_ONLY 403 above already refuses both modes before any
            # plan bookkeeping (ADR-R03).
            if not approval_path.exists():
                raise ApplyError("unapproved: no persisted approval for this plan")
            approval = json.loads(approval_path.read_text(encoding="utf-8"))
            acceptance_argv = (manifest.get("config") or {}).get("acceptance_argv")
            if not (isinstance(acceptance_argv, list) and acceptance_argv):
                acceptance_argv = None
            payload = verify_apply(
                repo, plan, run_dir=run_dir, acceptance_argv=acceptance_argv
            )
            if payload.get("acceptance") is None:
                payload["acceptance"] = {
                    "status": "NOT_CONFIGURED",
                    "passed": False,
                    "reason": "no acceptance command was frozen in the run config",
                }
            return 200, payload
        except ApplyError as exc:
            self._emit_apply_rejected(run_dir, plan_hash, str(exc))
            raise ApiError(
                409,
                "APPLY_REJECTED" if any(token in str(exc) for token in ("unapproved", "dirty", "head_drift", "expired", "refused")) else "STATE_CONFLICT",
                str(exc),
            )

    @staticmethod
    def _git_head(repo: str) -> str:
        import subprocess

        if not repo:
            return ""
        proc = subprocess.run(
            ["git", "-C", repo, "rev-parse", "HEAD"], capture_output=True, text=True
        )
        return proc.stdout.strip() if proc.returncode == 0 else ""


    @staticmethod
    def _persist_json(path: Path, payload: dict) -> None:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
        import os

        os.chmod(tmp, 0o600)
        os.replace(tmp, path)


    @staticmethod
    def _emit_apply_event(run_dir: Path, payload: dict, step: str) -> None:
        import hashlib

        from ..runtime.events import append as append_event

        key = f"apply:{run_dir.name}:{step.lower()}:{payload.get('plan_hash', '')}"
        append_event(
            run_dir / "events.jsonl",
            f"BUILD_APPLY_{step}",
            {"step": step.lower(), "plan_hash": payload.get("plan_hash"), "ok": True},
            idempotency_key=key,
            stream_id=run_dir.name,
            run_id=run_dir.name,
        )


    @staticmethod
    def _emit_apply_rejected(run_dir: Path, plan_hash: str, reason: str) -> None:
        from ..runtime.events import append as append_event

        append_event(
            run_dir / "events.jsonl",
            "APPLY_REJECTED",
            {"reason": reason[:200], "plan_hash": plan_hash},
            idempotency_key=f"apply-rejected:{run_dir.name}:{plan_hash}:{reason[:40]}",
            stream_id=run_dir.name,
            run_id=run_dir.name,
        )


    def _verify_action(self, run_id: str):
        def action(body: dict) -> dict:
            run_dir = Path(self.app.root) / "runs" / run_id
            anchors_path = run_dir / "evidence" / "anchors.json"
            if not anchors_path.exists():
                return {"results": [], "legacy_unverified": True}
            try:
                anchors = json.loads(anchors_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                raise ApiError(409, "STREAM_CORRUPT", "evidence stream unreadable")
            from ..evidence.checks import check_accuracy, check_existence, record_check, resolve_evidence_root

            anchor_id = body.get("anchor_id")
            excerpt = body.get("excerpt")
            if anchor_id is None and body.get("claim_id"):
                decisions_path = run_dir / "decisions.jsonl"
                if decisions_path.exists():
                    for line in decisions_path.read_text(encoding="utf-8").splitlines():
                        if not line.strip():
                            continue
                        item = json.loads(line)
                        if item.get("claim_id") != body.get("claim_id"):
                            continue
                        anchor_id = next(
                            (candidate for candidate in (item.get("source_hashes") or []) if candidate in anchors),
                            None,
                        )
                if anchor_id is None:
                    raise ApiError(404, "UNKNOWN_REF", "claim carries no resolvable anchor")
            results = []
            anchor_match = False
            if anchor_id is not None:
                anchor = anchors.get(str(anchor_id))
                if anchor is None:
                    raise ApiError(404, "UNKNOWN_REF", f"anchor not found: {anchor_id}")
                anchor_match = True
                relative_path = anchor.get("locator_payload", {}).get("path", "")
                source_root = resolve_evidence_root(run_dir, relative_path)
                results.append(
                    check_existence(
                        anchor_id=str(anchor_id),
                        relative_path=relative_path,
                        source_hash=anchor.get("source_hash"),
                        root=source_root,
                    )
                )
                if excerpt is not None:
                    results.append(
                        check_accuracy(
                            claim_id=str(anchor_id),
                            excerpt=str(excerpt),
                            content_hash=anchor.get("content_hash"),
                            text=str(anchor.get("excerpt_or_value") or ""),
                            locator_payload=anchor.get("locator_payload", {}),
                        )
                    )
            for check in results:
                record_check(run_dir, check)
            return {"results": results, "anchor_match": anchor_match}

        return action

    def _preview_allowed(self, session, artifact_id: str) -> bool:
        """True when the artifact resolves to at least one run the session is
        authorized for (D2: run-scoped artifact preview)."""
        found = False
        for summary_path in sorted((Path(self.app.root) / "runs").glob("*/evidence/manifest-summary.json")):
            try:
                summary = json.loads(summary_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            matched = False
            for location in (summary.get("artifacts") or []) or summary.get("files") or []:
                # "files" entries may be sorted (file_id, sha256) tuples or
                # dicts — accept both shapes.
                if isinstance(location, dict):
                    matched = location.get("file_id") == artifact_id
                else:
                    matched = bool(location) and location[0] == artifact_id
                if matched:
                    break
            if not matched:
                continue
            found = True
            if session.authorize(summary_path.parent.parent.name):
                return True
        if not found:
            raise ApiError(404, "ARTIFACT_NOT_FOUND", "artifact is not available")
        return False

    def _preview_payload(self, artifact_id: str, *, session=None) -> dict:
        root = Path(self.app.root)
        for summary_path in sorted((root / "runs").glob("*/evidence/manifest-summary.json")):
            try:
                summary = json.loads(summary_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            run_id = summary_path.parent.parent.name
            if session is not None and not session.authorize(run_id):
                continue  # D2: foreign-run artifacts are not projected
            for entry in summary.get("files", []):
                entry_id = entry.get("file_id") if isinstance(entry, dict) else (entry[0] if entry else None)
                if entry_id == artifact_id:
                    parse_status = entry.get("parse_status") if isinstance(entry, dict) else None
                    if parse_status != "parsed":
                        return {"unsupported": True, "parse_status": parse_status}
                    from ..evidence.formats import read_text

                    run_dir = summary_path.parent.parent
                    entry_type = entry.get("type") if isinstance(entry, dict) else None
                    suffix = ".md" if entry_type in {"text", "markdown"} else ".csv"
                    parsed = read_text(run_dir / "evidence" / "view" / f"{artifact_id}{suffix}", line_end=500)
                    if not parsed.ok:
                        return {"unsupported": True, "reason": parsed.coverage_limitations}
                    return {"content": parsed.text, "truncated": parsed.truncated, "parse_status": "parsed"}
        raise ApiError(404, "ARTIFACT_NOT_FOUND", "artifact is not available")

    def _run_artifact_preview(self, root, run_id: str, artifact_id: str, query: dict) -> dict:
        """Run-scoped, anchored preview of one frozen artifact.

        Returns the ACTUAL locator + excerpt + hash for an anchor, with a
        bounded context window. Formats this extractor cannot parse are
        reported as unsupported with their coverage limitations — never with
        fabricated line/page/cell coordinates.
        """
        from ..evidence.formats import csv_reader, read_text

        run_dir = Path(root) / "runs" / run_id
        summary = _load_json_file(run_dir / "evidence" / "manifest-summary.json", {})
        files = [entry for entry in summary.get("files") or [] if isinstance(entry, dict)]
        entry = next((item for item in files if item.get("file_id") == artifact_id), None)
        if entry is None:
            raise ApiError(404, "ARTIFACT_NOT_FOUND", "artifact is not available in this run")
        anchors = _load_json_file(run_dir / "evidence" / "anchors.json", {})
        anchor_id = (query.get("anchor_id") or [None])[0]
        anchor = anchors.get(anchor_id) if anchor_id else None
        if anchor_id and not isinstance(anchor, dict):
            raise ApiError(404, "ANCHOR_NOT_FOUND", f"anchor not found: {anchor_id}")
        if anchor and anchor.get("file_id") != artifact_id:
            raise ApiError(409, "ANCHOR_ARTIFACT_MISMATCH", "the anchor belongs to another artifact")
        if entry.get("parse_status") != "parsed":
            return {
                "run_id": run_id,
                "artifact_id": artifact_id,
                "anchor_id": anchor_id,
                "supported": False,
                "parse_status": entry.get("parse_status"),
                "coverage_limitations": entry.get("coverage_limitations") or [],
                "reason": "this extractor did not parse this format; no locator is claimed",
            }

        locator = (anchor or {}).get("locator_payload") or {}
        view_dir = run_dir / "evidence" / "view"
        file_type = str(entry.get("type") or "")
        if file_type in {"xlsx", "pdf"} and anchor:
            # RC06: the anchor carries the REAL cell/page locator and the text
            # extracted by the structured parser; never a fabricated line view.
            from ..evidence.formats import ParsedRange

            parsed = ParsedRange(
                ok=True,
                text=str(anchor.get("excerpt_or_value") or ""),
                excerpt_or_value=str(anchor.get("excerpt_or_value") or ""),
                locator_payload=locator,
                coverage_limitations=list(entry.get("coverage_limitations") or []),
            )
            context = parsed.text
        elif file_type == "csv":
            view = view_dir / f"{artifact_id}.csv"
            if not view.is_file():
                return {"run_id": run_id, "artifact_id": artifact_id, "supported": False,
                        "parse_status": "unsupported", "reason": "readable view is missing"}
            row_id = (query.get("row_id") or [locator.get("row_id")])[0]
            column = (query.get("column") or [locator.get("column_name")])[0]
            parsed = csv_reader(view, row_id=row_id, column_name=column or None)
            context = self._csv_context(view, row_id) if row_id else ""
        else:
            view = view_dir / f"{artifact_id}.md"
            if not view.is_file():
                return {"run_id": run_id, "artifact_id": artifact_id, "supported": False,
                        "parse_status": "unsupported", "reason": "readable view is missing"}
            line_start = _query_int(query, "line_start")
            line_end = _query_int(query, "line_end")
            if line_start is None and locator.get("line_start"):
                line_start = max(1, int(locator["line_start"]) - 2)
            if line_end is None and locator.get("line_end"):
                line_end = int(locator["line_end"]) + 2
            parsed = read_text(view, line_start=line_start, line_end=line_end)
            context = parsed.text
        if not parsed.ok:
            return {
                "run_id": run_id,
                "artifact_id": artifact_id,
                "anchor_id": anchor_id,
                "supported": False,
                "parse_status": parsed.parse_status,
                "coverage_limitations": parsed.coverage_limitations,
            }
        excerpt = (anchor or {}).get("excerpt_or_value")
        return {
            "run_id": run_id,
            "artifact_id": artifact_id,
            "anchor_id": anchor_id,
            "supported": True,
            "parse_status": "parsed",
            "file_type": file_type,
            "relative_path": entry.get("relative_path"),
            "locator_type": (anchor or {}).get("locator_type"),
            "locator_payload": locator,
            "excerpt_or_value": excerpt,
            "context": context,
            "text": parsed.text,
            "content_hash": (anchor or {}).get("content_hash"),
            "source_hash": (anchor or {}).get("source_hash"),
            "coverage_limitations": (entry.get("coverage_limitations") or [])
            + (parsed.coverage_limitations or []),
            "truncated": parsed.truncated or bool(entry.get("coverage_limitations")),
        }

    @staticmethod
    def _csv_context(view: Path, row_id: str) -> str:
        import csv
        import io

        try:
            rows = list(csv.reader(io.StringIO(view.read_text(encoding="utf-8"))))
            index = int(str(row_id).lstrip("rR"))
        except (OSError, ValueError, csv.Error):
            return ""
        if not rows or index < 1 or index >= len(rows):
            return ""
        header = ",".join(rows[0])
        start = max(1, index - 2)
        end = min(len(rows) - 1, index + 2)
        lines = ["header: " + header]
        for row_number in range(start, end + 1):
            marker = ">" if row_number == index else " "
            lines.append(f"{marker} r{row_number}: " + ",".join(rows[row_number]))
        return "\n".join(lines)

    def _deliver_impl(self, root, run_id: str, body: dict):
        mode = body.get("mode")
        strategy = body.get("delivery_strategy")
        if mode not in {"plan", "preview", "execute"}:
            raise ApiError(422, "UNSUPPORTED_FORMAT", "mode must be plan, preview or execute")
        from ..delivery.synthesis import assemble_delivery, build_delivery, resolve_delivery_strategy
        from ..delivery.version import RunContext, delivery_version_record, validate_delivery_id

        run_dir = Path(root) / "runs" / run_id
        try:
            strategy = resolve_delivery_strategy(run_dir, strategy)
        except ValueError as exc:
            raise ApiError(422, "UNSUPPORTED_FORMAT", str(exc))
        if strategy not in {"winner", "fusion"}:
            raise ApiError(422, "UNSUPPORTED_FORMAT", "delivery_strategy must be winner or fusion")
        delivery_id = body.get("delivery_id") or run_id
        # Shared simple-name gate BEFORE RunContext()/build_delivery build any
        # path from it (the /exports sibling defect, fixed once for every writer).
        try:
            validate_delivery_id(delivery_id)
        except RuntimeError as exc:
            raise ApiError(422, "INVALID_DELIVERY_ID", str(exc))
        context = RunContext(run_dir)
        if mode in {"plan", "preview"}:
            # Real draft (same assembler as execute) but NO version is allocated.
            try:
                doc, md_text, validation = assemble_delivery(
                    context, delivery_id=delivery_id, delivery_strategy=strategy,
                )
            except RuntimeError as exc:
                if "no anonymous projection" in str(exc):
                    raise ApiError(409, "BLIND_COMPROMISED", str(exc))
                raise ApiError(409, "STATE_CONFLICT", str(exc))
            return 200, {
                "mode": mode,
                "delivery_strategy": strategy,
                "body_claims": doc.get("body_claims") or [],
                "unresolved_claims": doc.get("unresolved_claims") or [],
                "strategy_report": doc.get("strategy_report"),
                "validation": validation,
                "markdown": md_text,
                "snapshot_sha256": doc.get("snapshot_sha256"),
                "note": "preview does not allocate a delivery version",
            }
        try:
            doc = build_delivery(context, delivery_id=delivery_id, delivery_strategy=strategy)
        except RuntimeError as exc:
            # Validation failures and non-frozen runs are state conflicts, not
            # blind-compromise events (the compromise refusal is rare and
            # distinguished by message).
            if "no anonymous projection" in str(exc):
                raise ApiError(409, "BLIND_COMPROMISED", str(exc))
            raise ApiError(409, "STATE_CONFLICT", str(exc))
        record = delivery_version_record(
            context, delivery_id=delivery_id, version=int(doc["version"]),
        ) or {}
        version = int(doc["version"])
        markdown_path = run_dir / "deliveries" / delivery_id / f"v{version}.md"
        return 201, {
            "delivery_id": delivery_id,
            "version": version,
            "state": doc.get("state") or record.get("state"),
            "snapshot_sha256": doc.get("snapshot_sha256"),
            "artifact_hashes": record.get("artifact_hashes") or {},
            "validation": doc.get("validation") or record.get("validation"),
            "body_claims": doc.get("body_claims") or [],
            "unresolved_claims": doc.get("unresolved_claims") or [],
            "strategy_report": doc.get("strategy_report"),
            "markdown": markdown_path.read_text(encoding="utf-8") if markdown_path.is_file() else "",
            "downloads": [
                {"format": fmt, "path": f"runs/{run_id}/deliveries/{delivery_id}/v{version}{suffix}"}
                for fmt, suffix in (("markdown", ".md"), ("json", ".json"))
            ],
        }

    @staticmethod
    def _decided_claim_preview(run_dir: Path) -> list[dict]:
        preview: list[dict] = []
        decisions_path = run_dir / "decisions.jsonl"
        if decisions_path.exists():
            for line in decisions_path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    item = json.loads(line)
                    preview.append(
                        {"claim_id": item.get("claim_id"), "decision_type": item.get("decision_type"), "version": item.get("version")}
                    )
        return preview

    def _decisions_impl(self, root, run_id: str, body: dict) -> dict:
        claim_id = body.get("claim_id")
        decision_type = body.get("decision_type")
        reason = body.get("reason")
        if not claim_id or not decision_type or not reason:
            raise ApiError(422, "INVALID_SCHEMA", "claim_id, decision_type and reason are required")
        from ..delivery.version import RunContext, DecisionError, create_decision

        context = RunContext(Path(root) / "runs" / run_id)
        try:
            decision = create_decision(
                context,
                claim_id=str(claim_id),
                decision_type=str(decision_type),
                reason=str(reason),
                base_version=body.get("base_version"),
                # F13 / 11 §3: the request names the snapshot the operator was
                # looking at. Without it a V2 landing between view and click
                # silently transfers their approval onto content they never saw.
                expected_snapshot_sha256=body.get("snapshot_sha256"),
                idempotency_key=body.get("idempotency_key") or body.get("key"),
            )
        except DecisionError as exc:
            if "invalid decision_type" in str(exc):
                raise ApiError(422, "INVALID_SCHEMA", str(exc))
            if "SNAPSHOT_SUPERSEDED" in str(exc):
                raise ApiError(409, "SNAPSHOT_SUPERSEDED", str(exc))
            if "IDEMPOTENCY_CONFLICT" in str(exc):
                raise ApiError(409, "IDEMPOTENCY_CONFLICT", str(exc))
            raise ApiError(
                409,
                "VERSION_CONFLICT" if "VERSION_CONFLICT" in str(exc) else "BASE_SUPERSEDED",
                str(exc),
            )
        return {
            "decision_id": decision["decision_id"],
            "version": decision["version"],
            "snapshot_sha256": decision.get("snapshot_sha256"),
        }

    def _exchange(self) -> None:
        body = self._read_json()
        code = str(body.get("code") or "")
        landing = str(body.get("landing_path") or "/")
        try:
            session, target = self.app.sessions.exchange(
                code,
                origin=self.headers.get("Origin", ""),
                expected_origin=self._base_origin(),
                landing_path=landing,
            )
        except ExchangeError as exc:
            raise ApiError(exc.http_status, exc.error_code, str(exc))
        if self.app.scoped_run:
            # RC05: scoped mode is explicit and deny-by-default. Every session
            # is SCOPED_READ_ONLY; only a VALID registered run is granted (once).
            session.scoped_readonly = True
            with self.app._lock:
                if not self.app._scoped_granted:
                    # Re-validate at grant time: the run may have been
                    # registered after the server started, or deleted since.
                    self.app._scoped_valid, self.app._scoped_reason = (
                        self.app._validate_scoped_run()
                    )
                    if self.app._scoped_valid:
                        self.app.sessions.grant_run(
                            session.session_token, self.app.scoped_run, readonly=True,
                        )
                        self.app._scoped_granted = True
        header = cookie_header(self.app.instance_id, session.session_token)
        self._send_json(
            200,
            {"landing_path": target, "csrf_token": session.csrf_token},
            headers={"Set-Cookie": header},
        )

    def _logout(self) -> None:
        session = self._require_mutation()
        self.app.sessions.logout(session.session_token)
        self._send_json(204, {})

    def _stream_session_alive(self) -> bool:
        """CR-010: re-validate the session INSIDE the stream loop.

        Logout or TTL expiry must close an open stream immediately instead of
        keeping an authorized feed alive for SSE_MAX_SECONDS.
        """
        cookie = self.headers.get("Cookie", "")
        name = cookie_name(self.app.instance_id)
        for part in cookie.split(";"):
            key, _, value = part.strip().partition("=")
            if key == name and value:
                try:
                    self.app.sessions.session_by_token(value)
                    return True
                except ExchangeError:
                    return False
        return False

    def _stream_events(self, run_id: str) -> None:
        run_dir = self.app.root / "runs" / run_id
        if not (run_dir / "events.jsonl").exists():
            raise ApiError(404, "NOT_FOUND", "run not found")
        last_event_id = self.headers.get("Last-Event-ID")
        try:
            cursor = int(last_event_id) if last_event_id else 0
        except ValueError:
            raise ApiError(422, "INVALID_CURSOR", "invalid Last-Event-ID")
        stream = run_dir / "events.jsonl"
        telemetry_path = run_dir / "telemetry.jsonl"
        # CR-004: before the blind reveal, telemetry must not carry identity.
        # The runner now emits slot-based attempt ids, but older/foreign
        # telemetry lines are sanitized here as well (defense in depth).
        blind = _run_manifest(self.app.root, run_id).get("blind_state") != "REVEALED"
        # CR-010: bounded SSE concurrency — refuse with 429 before any stream
        # headers when the semaphore is exhausted.
        if not self.app.sse_stream_slots.acquire(blocking=False):
            raise ApiError(429, "TOO_MANY_STREAMS", "too many concurrent event streams")
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            deadline = time.monotonic() + SSE_MAX_SECONDS
            # CR-010: incremental tailing. events.jsonl grew a full re-parse
            # (replay_events re-verifies the whole hash chain) and telemetry a
            # full re-read every SSE_POLL_SECONDS — O(size × polls) per
            # client. Both files are now read from byte offsets, parsing only
            # newly appended complete lines.
            events_offset = 0
            telemetry_offset = 0

            def _read_complete_lines(path, offset):
                """Return (new_offset, [complete lines appended since offset])."""
                try:
                    with path.open("rb") as handle:
                        handle.seek(offset)
                        chunk = handle.read()
                except OSError:
                    return offset, []
                newline = chunk.rfind(b"\n")
                if newline == -1:
                    return offset, []  # partial line: wait for the rest
                lines = chunk[: newline + 1].splitlines()
                return offset + newline + 1, lines

            while time.monotonic() < deadline:
                if not self._stream_session_alive():
                    return
                events_offset, event_lines = _read_complete_lines(stream, events_offset)
                for line in event_lines:
                    if not line.strip():
                        continue
                    try:
                        event = json.loads(line.decode("utf-8", errors="replace"))
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(event, dict):
                        continue
                    seq = event.get("seq")
                    if not isinstance(seq, int) or seq <= cursor:
                        continue
                    if event.get("visibility") != "public":
                        continue
                    data = json.dumps(
                        {"seq": seq, "kind": event.get("kind"), "run_id": run_id,
                         "slot": event.get("public_slot"), "payload": event.get("payload")},
                        ensure_ascii=False,
                    )
                    self.wfile.write(f"id: {seq}\nevent: public_state\ndata: {data}\n\n".encode())
                    self.wfile.flush()
                    cursor = seq
                telemetry_offset, telemetry_lines = _read_complete_lines(telemetry_path, telemetry_offset)
                for line in telemetry_lines:
                    try:
                        entry = json.loads(line.decode("utf-8", errors="replace"))
                    except json.JSONDecodeError:
                        continue
                    if blind and isinstance(entry, dict):
                        entry.pop("worker_id", None)
                        if entry.get("attempt_id"):
                            entry["attempt_id"] = (
                                f"{run_id}-slot-{entry.get('slot', '?')}-1"
                            )
                    self.wfile.write(
                        f"event: telemetry\ndata: {json.dumps(entry, ensure_ascii=False)}\n\n".encode()
                    )
                    self.wfile.flush()
                self.wfile.write(b": heartbeat\n\n")
                self.wfile.flush()
                manifest = _run_manifest(self.app.root, run_id)
                if manifest.get("state") in TERMINAL_STATES:
                    break
                time.sleep(SSE_POLL_SECONDS)
        except (BrokenPipeError, ConnectionResetError):
            return
        finally:
            self.app.sse_stream_slots.release()

    def do_GET(self):
        self._route("GET")

    def do_POST(self):
        self._route("POST")

    def do_PUT(self):
        self._error(ApiError(405, "METHOD_NOT_ALLOWED", "method not allowed"))

    def do_DELETE(self):
        self._error(ApiError(405, "METHOD_NOT_ALLOWED", "method not allowed"))


class _ThreadingHTTPServerV6(ThreadingHTTPServer):
    """CR-028: AF_INET6 twin so ``--host ::1`` binds the IPv6 loopback.

    The default ThreadingHTTPServer is AF_INET; passing the IPv6 literal
    raised socket.gaierror before this subclass existed, so the documented
    ``::1`` entry of the loopback allowlist was unusable.
    """

    address_family = socket.AF_INET6


def create_server(root: str | Path, host: str = "127.0.0.1", port: int = 0, scoped_run: str | None = None) -> ThreadingHTTPServer:
    if host not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("web is loopback-only; refusing non-loopback host")
    app = ArenaApp(root, host=host, port=port, scoped_run=scoped_run)
    server_class = _ThreadingHTTPServerV6 if host == "::1" else ThreadingHTTPServer
    server = server_class((host, port), ArenaRequestHandler)
    server.app = app  # type: ignore[attr-defined]
    server.daemon_threads = True
    return server


def issue_startup_url(server: ThreadingHTTPServer) -> str:
    app: ArenaApp = server.app  # type: ignore[attr-defined]
    port = server.server_port
    # CR-028: an IPv6 literal must be bracketed in a URL, or the startup link
    # (and its origin checks) point at a malformed address.
    host_display = "[::1]" if app.host == "::1" else "127.0.0.1"
    return f"http://{host_display}:{port}/#code={app.startup_code}"
