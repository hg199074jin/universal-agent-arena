from __future__ import annotations

import json
import re
from pathlib import Path, PurePosixPath
from typing import Any


class SchemaError(ValueError):
    pass


SUPPORTED_KEYWORDS = {
    "$schema",
    "title",
    "description",
    "type",
    "required",
    "properties",
    "items",
    "enum",
    "const",
    "additionalProperties",
    "minimum",
    "maximum",
    "minItems",
    "maxItems",
    "maxBytes",
    "maxProperties",
}


def load_worker_schema(path: str | Path) -> dict[str, Any]:
    schema_path = Path(path)
    if not schema_path.exists():
        schema_path = Path(__file__).resolve().parents[2] / "schemas" / "worker-result.schema.json"
    try:
        schema = json.loads(schema_path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise SchemaError(f"cannot load worker schema: {exc}") from exc
    _check_keywords(schema, "$")
    return schema


def _check_keywords(schema: Any, path: str) -> None:
    if not isinstance(schema, dict):
        raise SchemaError(f"schema at {path} must be an object")
    unknown = set(schema) - SUPPORTED_KEYWORDS
    if unknown:
        raise SchemaError(f"unsupported schema keywords at {path}: {sorted(unknown)}")
    for key, value in schema.get("properties", {}).items():
        _check_keywords(value, f"{path}.properties.{key}")
    if "items" in schema:
        _check_keywords(schema["items"], f"{path}.items")


def _validate_relative_path(value: str) -> None:
    if not value or "\\" in value or re.match(r"^[A-Za-z]:", value):
        raise SchemaError(f"invalid relative_path: {value!r}")
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts:
        raise SchemaError(f"relative_path escapes workspace: {value!r}")


def validate_worker_result(result: Any, schema: dict[str, Any]) -> None:
    _check_keywords(schema, "$")
    _validate(result, schema, "$")
    if isinstance(result, dict) and isinstance(result.get("changed_files"), list):
        for item in result["changed_files"]:
            if not isinstance(item, str):
                raise SchemaError("changed_files entries must be strings")
            _validate_relative_path(item)


def _validate(value: Any, schema: dict[str, Any], path: str) -> None:
    expected = schema.get("type")
    if expected:
        checks = {
            "object": lambda item: isinstance(item, dict),
            "array": lambda item: isinstance(item, list),
            "string": lambda item: isinstance(item, str),
            "number": lambda item: isinstance(item, (int, float)) and not isinstance(item, bool),
            "integer": lambda item: isinstance(item, int) and not isinstance(item, bool),
            "boolean": lambda item: isinstance(item, bool),
            "null": lambda item: item is None,
        }
        if expected not in checks:
            raise SchemaError(f"unsupported type at {path}: {expected}")
        if not checks[expected](value):
            raise SchemaError(f"{path} must be {expected}")
    if "const" in schema and value != schema["const"]:
        raise SchemaError(f"{path} must equal {schema['const']!r}")
    if "enum" in schema and value not in schema["enum"]:
        raise SchemaError(f"{path} must be one of {schema['enum']!r}")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            raise SchemaError(f"{path} must be >= {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            raise SchemaError(f"{path} must be <= {schema['maximum']}")
    if isinstance(value, str):
        if "maxBytes" in schema and len(value.encode("utf-8")) > schema["maxBytes"]:
            raise SchemaError(f"{path} exceeds maxBytes {schema['maxBytes']}")
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            raise SchemaError(f"{path} must contain at least {schema['minItems']} items")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            raise SchemaError(f"{path} must contain at most {schema['maxItems']} items")
        if "items" in schema:
            for index, item in enumerate(value):
                _validate(item, schema["items"], f"{path}[{index}]")
    if isinstance(value, dict):
        if "maxProperties" in schema and len(value) > schema["maxProperties"]:
            raise SchemaError(f"{path} exceeds maxProperties {schema['maxProperties']}")
        for key in schema.get("required", []):
            if key not in value:
                raise SchemaError(f"{path} missing required field: {key}")
        properties = schema.get("properties", {})
        additional = schema.get("additionalProperties", True)
        for key, child in value.items():
            if key in properties:
                _validate(child, properties[key], f"{path}.{key}")
            elif additional is False:
                raise SchemaError(f"{path} has additional field: {key}")
        if "relative_path" in properties and "relative_path" in value:
            _validate_relative_path(value["relative_path"])
