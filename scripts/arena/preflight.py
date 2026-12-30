from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
from pathlib import Path

from .config import ArenaConfig
from .runtime.locks import StreamWriteLock

# Which config keys each CLI's expectation may carry.
EXPECTED_KEYS: dict[str, set[str]] = {
    "codex": {"model", "reasoning_effort"},
    "agy": {"model"},
    "claude": {"model", "effort"},
    "grok": {"model", "effort"},
    "opencode": {"model", "effort"},
    "pi": {"model", "effort"},
    "stepcode": {"model", "effort"},
}


class PreflightError(ValueError):
    def __init__(self, message: str, report: dict):
        super().__init__(message)
        self.report = report


def codex_config_path() -> Path:
    home = os.environ.get("CODEX_HOME") or (Path.home() / ".codex")
    return Path(home) / "config.toml"


def agy_settings_path() -> Path:
    return Path.home() / ".gemini" / "antigravity-cli" / "settings.json"


def claude_settings_path() -> Path:
    home = os.environ.get("CLAUDE_CONFIG_DIR") or (Path.home() / ".claude")
    return Path(home) / "settings.json"


def opencode_config_path() -> Path:
    home = Path(os.environ.get("OPENCODE_CONFIG_DIR") or (Path.home() / ".config" / "opencode"))
    for candidate in (home / "opencode.json", home / "opencode.jsonc"):
        if candidate.exists():
            return candidate
    return home / "opencode.json"


def _strip_jsonc(text: str) -> str:
    """Remove // and /* */ comments and trailing commas outside of strings."""
    output: list[str] = []
    i = 0
    in_string = False
    escape = False
    length = len(text)
    while i < length:
        ch = text[i]
        if in_string:
            output.append(ch)
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            i += 1
            continue
        if ch == '"':
            in_string = True
            output.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < length and text[i + 1] == "/":
            while i < length and text[i] != "\n":
                i += 1
            continue
        if ch == "/" and i + 1 < length and text[i + 1] == "*":
            i += 2
            while i + 1 < length and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i += 2
            continue
        output.append(ch)
        i += 1
    stripped = "".join(output)
    return re.sub(r",(\s*[}\]])", r"\1", stripped)


def _load_jsonc(text: str):
    return json.loads(_strip_jsonc(text))


def _backup(path: Path) -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup = path.with_name(f"{path.name}.bak-preflight-{stamp}")
    counter = 1
    while backup.exists():
        backup = path.with_name(f"{path.name}.bak-preflight-{stamp}-{counter}")
        counter += 1
    backup.write_bytes(path.read_bytes())
    try:
        backup.chmod(0o600)
    except OSError:
        pass
    return backup


def _atomic_write(path: Path, text: str) -> None:
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o600
    tmp = path.with_name(f".{path.name}.repair-{os.getpid()}")
    try:
        tmp.write_text(text, encoding="utf-8", newline="\n")
        try:
            tmp.chmod(mode)
        except OSError:
            pass
        os.replace(tmp, path)
    except Exception:
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass
        raise


def _repair(path: Path, writer) -> dict:
    """Authorized persistent repair: lock -> backup -> atomic write -> read-back.

    The lock lives in a temp lock directory keyed by the target path so we do
    not create extra files inside the user's CLI config directories.
    """
    digest = hashlib.sha256(str(path.resolve()).encode("utf-8")).hexdigest()[:16]
    lock_target = Path(tempfile.gettempdir()) / "arena-preflight-locks" / digest
    with StreamWriteLock(lock_target, timeout=10):
        _backup(path)
        writer()
    return {"readback": _read_back(path)}


def _read_back(path: Path):
    return path.read_text(encoding="utf-8")


def _toml_top_level_head(text: str) -> tuple[str, str]:
    """Split config text into top-level region and everything from the first [section]."""
    lines = text.splitlines(keepends=True)
    section_start = next((i for i, line in enumerate(lines) if line.lstrip().startswith("[")), len(lines))
    return "".join(lines[:section_start]), "".join(lines[section_start:])


def _read_toml_scalar(head: str, key: str) -> str | None:
    match = re.search(rf"^{re.escape(key)}\s*=\s*(\"[^\"]*\"|'[^']*')", head, re.MULTILINE)
    if not match:
        return None
    return match.group(1).strip("\"'")


def _write_toml_scalar(head: str, tail: str, key: str, value: str) -> str:
    new_line = f'{key} = "{value}"\n'
    pattern = re.compile(rf"^{re.escape(key)}\s*=\s*(\"[^\"]*\"|'[^']*')[^\n]*$", re.MULTILINE)
    if pattern.search(head):
        return pattern.sub(lambda _m: new_line.rstrip("\n"), head, count=1) + tail
    if head and not head.endswith("\n"):
        head += "\n"
    return head + new_line + tail


def _check_codex(expectation: dict[str, str], *, repair: bool = False) -> dict:
    path = codex_config_path()
    if not path.exists():
        return {"status": "error", "detail": f"codex config not found: {path}"}
    text = path.read_text(encoding="utf-8")
    head, tail = _toml_top_level_head(text)
    key_by_field = {"model": "model", "reasoning_effort": "model_reasoning_effort"}
    changed: list[str] = []
    mismatches: list[str] = []
    new_head = head
    for field, toml_key in key_by_field.items():
        desired = expectation.get(field)
        if desired is None:
            continue
        current = _read_toml_scalar(new_head, toml_key)
        if current == desired:
            continue
        mismatches.append(f"{toml_key}: {current!r} -> {desired!r}")
        new_head = _write_toml_scalar(new_head, tail, toml_key, desired)
        changed.append(toml_key)
    if not changed:
        return {"status": "ok", "detail": "codex defaults match expectations"}
    if not repair:
        return {
            "status": "mismatch",
            "changed": changed,
            "detail": "; ".join(mismatches) + " (check-only; run preflight --repair to fix)",
        }
    _repair(path, lambda: _atomic_write(path, new_head + tail))
    readback_head, _ = _toml_top_level_head(path.read_text(encoding="utf-8"))
    if any(_read_toml_scalar(readback_head, key) != expectation.get(field) for field, key in key_by_field.items() if expectation.get(field) is not None):
        return {"status": "error", "detail": "codex repair read-back mismatch"}
    return {"status": "fixed", "changed": changed, "detail": "; ".join(mismatches)}


def _check_agy(expectation: dict[str, str], *, repair: bool = False) -> dict:
    path = agy_settings_path()
    if not path.exists():
        return {"status": "error", "detail": f"agy settings not found: {path}"}
    data = json.loads(path.read_text(encoding="utf-8"))
    desired = expectation.get("model")
    current = data.get("model")
    if current == desired:
        return {"status": "ok", "detail": "agy default model matches expectation"}
    if not repair:
        return {"status": "mismatch", "changed": ["model"], "detail": f"model: {current!r} -> {desired!r} (check-only)"}
    data["model"] = desired

    def write() -> None:
        _atomic_write(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")

    _repair(path, write)
    if json.loads(path.read_text(encoding="utf-8")).get("model") != desired:
        return {"status": "error", "detail": "agy repair read-back mismatch"}
    return {"status": "fixed", "changed": ["model"], "detail": f"model: {current!r} -> {desired!r}"}


def _check_json_model(path: Path, label: str) -> tuple[dict, str | None, str]:
    if not path.exists():
        return {}, None, f"{label} config not found: {path}"
    try:
        return _load_jsonc(path.read_text(encoding="utf-8")), None, ""
    except json.JSONDecodeError as exc:
        return {}, None, f"{label} config is not valid JSON: {exc}"


def _check_claude(expectation: dict[str, str], *, repair: bool = False) -> dict:
    path = claude_settings_path()
    data, _, error = _check_json_model(path, "claude")
    if error:
        return {"status": "error", "detail": error}
    desired = expectation.get("model")
    current = data.get("model")
    if current == desired:
        return {"status": "ok", "detail": "claude default model matches expectation"}
    if not repair:
        return {"status": "mismatch", "changed": ["model"], "detail": f"model: {current!r} -> {desired!r} (check-only)"}
    data["model"] = desired
    _repair(path, lambda: _atomic_write(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n"))
    if json.loads(path.read_text(encoding="utf-8")).get("model") != desired:
        return {"status": "error", "detail": "claude repair read-back mismatch"}
    return {"status": "fixed", "changed": ["model"], "detail": f"model: {current!r} -> {desired!r}"}


def _check_opencode(expectation: dict[str, str], *, repair: bool = False) -> dict:
    path = opencode_config_path()
    data, _, error = _check_json_model(path, "opencode")
    if error:
        return {"status": "error", "detail": error}
    changed: list[str] = []
    details: list[str] = []
    desired_model = expectation.get("model")
    current_model = data.get("model")
    if desired_model and current_model != desired_model:
        data["model"] = desired_model
        changed.append("model")
        details.append(f"model: {current_model!r} -> {desired_model!r}")
    desired_effort = expectation.get("effort")
    if desired_effort and desired_model and "/" in desired_model:
        provider, model_id = desired_model.split("/", 1)
        providers = data.setdefault("providers", {})
        entry = providers.setdefault(provider, {})
        models = entry.setdefault("models", {})
        model_def = models.setdefault(model_id, {})
        variants = model_def.get("variants")
        target = None
        if isinstance(variants, list):
            target = next((v for v in variants if isinstance(v, dict) and v.get("id") == desired_effort), None)
        if target is None:
            if not isinstance(variants, list):
                variants = []
            variants = [v for v in variants if not (isinstance(v, dict) and v.get("id") == desired_effort)]
            variants.append({"id": desired_effort, "body": {"reasoning_effort": desired_effort}})
            model_def["variants"] = variants
            changed.append(f"variant#{desired_effort}")
            details.append(f"variant #{desired_effort}: created with reasoning_effort")
        elif (target.get("body") or {}).get("reasoning_effort") != desired_effort:
            target["body"] = {"reasoning_effort": desired_effort}
            changed.append(f"variant#{desired_effort}")
            details.append(f"variant #{desired_effort}: body.reasoning_effort -> {desired_effort}")
    if not changed:
        return {"status": "ok", "detail": "opencode default model and effort variant match expectations"}
    if not repair:
        return {"status": "mismatch", "changed": changed, "detail": "; ".join(details) + " (check-only)"}

    def write() -> None:
        _atomic_write(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")

    _repair(path, write)
    readback, _, readback_error = _check_json_model(path, "opencode")
    if readback_error or readback.get("model") != desired_model:
        return {"status": "error", "detail": "opencode repair read-back mismatch"}
    return {"status": "fixed", "changed": changed, "detail": "; ".join(details)}


_CHECKERS = {"codex": _check_codex, "agy": _check_agy, "claude": _check_claude, "opencode": _check_opencode}


def run_model_preflight(config: ArenaConfig, *, repair: bool = False) -> dict:
    """Verify CLI default model settings against config.model_expectations.

    Default is CHECK-ONLY: mismatches are reported and block startup, nothing
    is written. Persistent repair requires explicit authorization (repair=True,
    CLI: preflight --repair) and then uses lock + backup + atomic write +
    read-back verification. Magpie config is never touched.
    """
    if not config.model_expectations:
        return {}
    report: dict = {}
    failures: list[str] = []
    for agent_id, expectation in config.model_expectations.items():
        if agent_id not in config.agents or not config.agents[agent_id].enabled:
            report[agent_id] = {"status": "skipped_disabled", "detail": "worker is not enabled"}
            continue
        entry = _CHECKERS[agent_id](expectation, repair=repair)
        report[agent_id] = entry
        if entry["status"] in {"error", "mismatch"}:
            failures.append(f"{agent_id}: {entry['detail']}")
    if failures:
        raise PreflightError("model preflight failed: " + " | ".join(failures), report)
    return report


def preflight_passed(report: dict) -> bool:
    return all(entry.get("status") in {"ok", "fixed", "skipped_disabled", "unknown"} for entry in report.values())


def run_contract_preflight(config: ArenaConfig) -> dict:
    """Read-only model/effort contract check for every enabled worker."""
    from .adapters.base import BaseAdapter
    from .runtime.model_evidence import normalize_model, supported_efforts
    from .runner import ADAPTERS

    report: dict[str, dict] = {}
    failures: list[str] = []
    for worker_id, agent in config.agents.items():
        if not agent.enabled:
            report[worker_id] = {"status": "skipped_disabled"}
            continue
        adapter = ADAPTERS.get(worker_id, BaseAdapter)()
        model = adapter.selected_model(config)
        effort = adapter.selected_effort(config)
        efforts = supported_efforts(model)
        entry: dict = {
            "status": "ok",
            "requested": {"model": model, "effort": effort},
            "configured": {"model": agent.model, "effort": agent.effort},
            "supported_efforts": list(efforts) if efforts else None,
        }
        if effort and not model:
            entry["status"] = "error"
            entry["detail"] = "effort requires an explicit model"
        elif worker_id == "agy" and effort:
            entry["status"] = "error"
            entry["detail"] = "agy does not expose a separate effort control"
        elif efforts is not None and effort and effort not in efforts:
            entry["status"] = "error"
            entry["detail"] = f"effort {effort!r} unsupported for {normalize_model(model)}; supported={list(efforts)}"
        elif efforts is None:
            entry["status"] = "unknown"
            entry["detail"] = "model capability not declared; observed evidence required"
        if entry["status"] == "error":
            failures.append(f"{worker_id}: {entry['detail']}")
        report[worker_id] = entry
    if failures:
        raise PreflightError("model contract preflight failed: " + " | ".join(failures), report)
    return report
