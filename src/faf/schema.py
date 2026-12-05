"""Strict schema helpers for TOML and JSON inputs. Unknown fields are errors."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path
from typing import Any

from . import SCHEMA_VERSION
from .errors import Problems

ID = re.compile(r"[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)*\Z")
LOWER_ID = re.compile(r"[a-z][a-z0-9]*(?:[-_][a-z0-9]+)*\Z")
ISABELLE_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_.'-]*\Z")
QUALIFIED_FACT = re.compile(r"[A-Za-z][A-Za-z0-9_.'-]*\.[A-Za-z][A-Za-z0-9_.'-]*\Z")
C_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
DEFINE_TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:=[^\s]+)?\Z")
UNWINDSET_TOKEN = re.compile(r"[A-Za-z0-9_.:$-]+:[0-9]+\Z")
SHA256 = re.compile(r"[0-9a-f]{64}\Z")
GIT_REVISION = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")


def load_toml(path: Path, problems: Problems, label: str) -> dict[str, Any]:
    try:
        value = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        problems.error(f"cannot read {label} ({path}): {exc}")
        return {}
    if not isinstance(value, dict):
        problems.error(f"{label} must be a TOML table")
        return {}
    return value


def unknown(value: dict[str, Any], allowed: set[str], label: str, problems: Problems) -> None:
    for key in sorted(set(value) - allowed):
        problems.error(f"{label} has unknown field: {key}")


def check_schema(doc: dict[str, Any], label: str, problems: Problems) -> None:
    if doc.get("schema_version") != SCHEMA_VERSION:
        problems.error(f"{label}.schema_version must be {SCHEMA_VERSION}")


def text(value: dict[str, Any], key: str, label: str, problems: Problems) -> str:
    item = value.get(key)
    if not isinstance(item, str) or not item.strip():
        problems.error(f"{label}.{key} must be non-empty text")
        return ""
    return item


def optional_text(value: dict[str, Any], key: str, label: str, problems: Problems) -> str | None:
    if key not in value or value[key] is None:
        return None
    item = value.get(key)
    if not isinstance(item, str) or not item.strip():
        problems.error(f"{label}.{key} must be non-empty text when present")
        return None
    return item


def raw_text(value: dict[str, Any], key: str, label: str, problems: Problems, allow_empty: bool = False) -> str:
    item = value.get(key)
    if not isinstance(item, str) or (not allow_empty and item == ""):
        problems.error(f"{label}.{key} must be a {'string' if allow_empty else 'non-empty string'}")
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
    if key not in value:
        return []
    return array(value, key, label, problems)


def string_list(
    value: dict[str, Any],
    key: str,
    label: str,
    problems: Problems,
    *,
    optional: bool = False,
    non_empty: bool = False,
    unique: bool = True,
) -> list[str]:
    items = optional_array(value, key, label, problems) if optional else array(value, key, label, problems)
    if non_empty and not items:
        problems.error(f"{label}.{key} must be a non-empty array")
    result: list[str] = []
    for index, item in enumerate(items, 1):
        if not isinstance(item, str) or not item.strip():
            problems.error(f"{label}.{key}[{index}] must be non-empty text")
            continue
        result.append(item)
    if unique and len(result) != len(set(result)):
        problems.error(f"{label}.{key} must not contain duplicates")
    return result


def table(value: dict[str, Any], key: str, label: str, problems: Problems) -> dict[str, Any]:
    item = value.get(key)
    if not isinstance(item, dict):
        problems.error(f"{label}.{key} must be a table")
        return {}
    return item


def optional_table(value: dict[str, Any], key: str, label: str, problems: Problems) -> dict[str, Any] | None:
    if key not in value or value[key] is None:
        return None
    return table(value, key, label, problems)


def check_id(value: str, label: str, problems: Problems, *, lower: bool = False) -> None:
    pattern = LOWER_ID if lower else ID
    if value and not pattern.fullmatch(value):
        problems.error(f"{label} has invalid identifier: {value}")
