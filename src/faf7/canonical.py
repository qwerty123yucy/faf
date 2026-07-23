"""Canonical encoding and content identities."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Iterable


def canonical_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def canonical_sha256(value: Any) -> str:
    return sha256_bytes(canonical_bytes(value))


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def tree_sha256(root: Path, excluded: Iterable[str] = ()) -> str:
    """Hash paths, modes, symlink targets and regular-file contents deterministically."""

    root = root.resolve()
    excluded_set = set(excluded)
    digest = hashlib.sha256()

    def add_directory(path: Path, relative: str) -> None:
        digest.update(b"D")
        digest.update((path.stat().st_mode & 0o7777).to_bytes(4, "big"))
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")

    def add_entry(path: Path, relative: str) -> None:
        stat = path.lstat()
        if path.is_symlink():
            kind = b"L"
            content = os.readlink(path).encode("utf-8")
        elif path.is_file():
            kind = b"F"
            content = bytes.fromhex(file_sha256(path))
        else:
            raise ValueError(f"unsupported filesystem entry in qualified tree: {path}")
        digest.update(kind)
        digest.update((stat.st_mode & 0o7777).to_bytes(4, "big"))
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(content)
        digest.update(b"\0")

    add_directory(root, ".")
    for directory, names, files in os.walk(root, topdown=True, followlinks=False):
        directory_path = Path(directory)
        relative_directory = directory_path.relative_to(root)
        retained_names: list[str] = []
        for name in sorted(names):
            path = directory_path / name
            relative = (relative_directory / name).as_posix()
            if relative in excluded_set:
                continue
            if path.is_symlink():
                add_entry(path, relative)
            else:
                add_directory(path, relative)
                retained_names.append(name)
        names[:] = retained_names
        for name in sorted(files):
            path = directory_path / name
            relative = path.relative_to(root).as_posix()
            if relative in excluded_set:
                continue
            add_entry(path, relative)
    return digest.hexdigest()


def write_canonical_json(path: Path, value: Any) -> None:
    path.write_bytes(canonical_bytes(value) + b"\n")


def load_json(path: Path) -> Any:
    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate JSON object key: {key}")
            result[key] = value
        return result

    def reject_constant(value: str) -> None:
        raise ValueError(f"non-finite JSON number: {value}")

    return json.loads(
        path.read_text(encoding="utf-8"),
        object_pairs_hook=unique_object,
        parse_constant=reject_constant,
    )
