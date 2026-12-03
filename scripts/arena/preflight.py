from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from .config import ArenaConfig


class PreflightError(ValueError):
    def __init__(self, message: str, report: dict):
        super().__init__(message)
        self.report = report


# Which config keys each CLI's expectation may carry.
EXPECTED_KEYS: dict[str, set[str]] = {
    "codex": {"model", "reasoning_effort"},
    "agy": {"model"},
    "claude": {"model"},
    "opencode": {"model", "effort"},
}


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


def _check_codex(expectation: dict[str, str]) -> dict:
    path = codex_config_path()
    if not path.exists():
        return {"status": "error", "detail": f"codex config not found: {path}"}
    text = path.read_text(encoding="utf-8")
    head, tail = _toml_top_level_head(text)
    key_by_field = {"model": "model", "reasoning_effort": "model_reasoning_effort"}
    changed: list[str] = []
    mismatches: list[str] = []
    for field, toml_key in key_by_field.items():
        desired = expectation.get(field)
        if desired is None:
            continue
        current = _read_toml_scalar(head, toml_key)
        if current == desired:
            continue
        mismatches.append(f"{toml_key}: {current!r} -> {desired!r}")
        head = _write_toml_scalar(head, tail, toml_key, desired)
        changed.append(toml_key)
    if changed:
        _backup(path)
        path.write_text(head + tail, encoding="utf-8", newline="\n")
        return {"status": "fixed", "changed": changed, "detail": "; ".join(mismatches)}
    return {"status": "ok", "detail": "codex defaults match expectations"}


def _check_agy(expectation: dict[str, str]) -> dict:
    path = agy_settings_path()
    if not path.exists():
        return {"status": "error", "detail": f"agy settings not found: {path}"}
    data = json.loads(path.read_text(encoding="utf-8"))
    desired = expectation.get("model")
    current = data.get("model")
    if current == desired:
        return {"status": "ok", "detail": "agy default model matches expectation"}
    _backup(path)
    data["model"] = desired
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return {
        "status": "fixed",
        "changed": ["model"],
        "detail": f"model: {current!r} -> {desired!r}",
    }


def _check_json_model(path: Path, label: str) -> tuple[dict, str | None, str]:
    if not path.exists():
        return {}, None, f"{label} config not found: {path}"
    try:
        return _load_jsonc(path.read_text(encoding="utf-8")), None, ""
    except json.JSONDecodeError as exc:
        return {}, None, f"{label} config is not valid JSON: {exc}"


def _check_claude(expectation: dict[str, str]) -> dict:
    path = claude_settings_path()
    data, _, error = _check_json_model(path, "claude")
    if error:
        return {"status": "error", "detail": error}
    desired = expectation.get("model")
    current = data.get("model")
    if current == desired:
        return {"status": "ok", "detail": "claude default model matches expectation"}
    _backup(path)
    data["model"] = desired
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return {"status": "fixed", "changed": ["model"], "detail": f"model: {current!r} -> {desired!r}"}


def _check_opencode(expectation: dict[str, str]) -> dict:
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
    if changed:
        _backup(path)
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return {"status": "fixed", "changed": changed, "detail": "; ".join(details)}
    return {"status": "ok", "detail": "opencode default model and effort variant match expectations"}


_CHECKERS = {"codex": _check_codex, "agy": _check_agy, "claude": _check_claude, "opencode": _check_opencode}


def run_model_preflight(config: ArenaConfig) -> dict:
    """Verify and repair CLI default model settings against config.model_expectations.

    Returns a report keyed by agent id. Raises PreflightError when an expectation
    cannot be satisfied, so a race never starts on the wrong model silently.
    """
    if not config.model_expectations:
        return {}
    report: dict = {}
    failures: list[str] = []
    for agent_id, expectation in config.model_expectations.items():
        if agent_id not in config.agents or not config.agents[agent_id].enabled:
            report[agent_id] = {"status": "skipped_disabled", "detail": "worker is not enabled"}
            continue
        entry = _CHECKERS[agent_id](expectation)
        report[agent_id] = entry
        if entry["status"] == "error":
            failures.append(f"{agent_id}: {entry['detail']}")
    if failures:
        raise PreflightError("model preflight failed: " + " | ".join(failures), report)
    return report


def preflight_passed(report: dict) -> bool:
    return all(entry.get("status") in {"ok", "fixed", "skipped_disabled"} for entry in report.values())
