"""Small strict-schema helpers. Unknown fields are always errors."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path
from typing import Any

from .errors import Problems

ID = re.compile(r"[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)*\Z")
MODULE_ID = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*\Z")
ISABELLE_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_.'-]*\Z")
SHA256 = re.compile(r"[0-9a-f]{64}\Z")
GIT_REVISION = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


def load_toml(path: Path, problems: Problems, label: str) -> dict[str, Any]:
    try:
        value = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        problems.error(f"cannot read {label}: {exc}")
        return {}
    if not isinstance(value, dict):
        problems.error(f"{label} must be a TOML table")
        return {}
    return value


def unknown(value: dict[str, Any], allowed: set[str], label: str, problems: Problems) -> None:
    for key in sorted(set(value) - allowed):
        problems.error(f"{label} has unknown field: {key}")


def text(value: dict[str, Any], key: str, label: str, problems: Problems) -> str:
    item = value.get(key)
    if not isinstance(item, str) or not item.strip():
        problems.error(f"{label}.{key} must be non-empty text")
        return ""
    return item


def integer(value: dict[str, Any], key: str, label: str, problems: Problems) -> int:
    item = value.get(key)
    if type(item) is not int:
        problems.error(f"{label}.{key} must be an integer")
        return 0
    return item


def array(value: dict[str, Any], key: str, label: str, problems: Problems) -> list[Any]:
    item = value.get(key)
    if not isinstance(item, list):
        problems.error(f"{label}.{key} must be an array")
        return []
    return item


def optional_array(value: dict[str, Any], key: str, label: str, problems: Problems) -> list[Any]:
    item = value.get(key, [])
    if not isinstance(item, list):
        problems.error(f"{label}.{key} must be an array")
        return []
    return item


def table(value: dict[str, Any], key: str, label: str, problems: Problems) -> dict[str, Any]:
    item = value.get(key)
    if not isinstance(item, dict):
        problems.error(f"{label}.{key} must be a table")
        return {}
    return item


def check_schema(doc: dict[str, Any], label: str, problems: Problems) -> None:
    if doc.get("schema_version") != 1:
        problems.error(f"{label}.schema_version must be 1")


def check_id(value: str, label: str, problems: Problems, module: bool = False) -> None:
    pattern = MODULE_ID if module else ID
    if value and not pattern.fullmatch(value):
        problems.error(f"{label} has invalid identifier: {value}")
