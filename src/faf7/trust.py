"""Measurement and validation of externally accepted adapter policies."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from .canonical import canonical_sha256, tree_sha256
from .errors import AssuranceError, Problems
from .runner import bwrap_identity
from .schema import SHA256, check_schema, load_toml, text, unknown


def load_trust_policy(path: Path, problems: Problems, verify_tree: bool = True) -> dict[str, Any]:
    doc = load_toml(path, problems, f"trust policy {path}")
    unknown(
        doc,
        {
            "schema_version",
            "id",
            "adapter",
            "toolchain_root",
            "toolchain_version",
            "toolchain_sha256",
            "runtime_id",
            "runner_version",
            "runner_sha256",
        },
        "trust policy",
        problems,
    )
    check_schema(doc, "trust policy", problems)
    for key in (
        "id",
        "adapter",
        "toolchain_root",
        "toolchain_version",
        "toolchain_sha256",
        "runtime_id",
        "runner_version",
        "runner_sha256",
    ):
        text(doc, key, "trust policy", problems)
    if doc.get("adapter") != "isabelle.v1":
        problems.error("only the built-in isabelle.v1 adapter is currently supported")
    digest = doc.get("toolchain_sha256")
    if isinstance(digest, str) and not SHA256.fullmatch(digest):
        problems.error("trust policy.toolchain_sha256 must be SHA-256")
    runner_digest = doc.get("runner_sha256")
    if isinstance(runner_digest, str) and not SHA256.fullmatch(runner_digest):
        problems.error("trust policy.runner_sha256 must be SHA-256")
    try:
        actual_runner = bwrap_identity()
        if (
            actual_runner.get("version") != doc.get("runner_version")
            or actual_runner.get("sha256") != runner_digest
        ):
            problems.error("bubblewrap identity does not match trust policy")
    except AssuranceError as exc:
        problems.error(str(exc))
    root = Path(str(doc.get("toolchain_root", ""))).resolve()
    executable = root / "bin" / "isabelle"
    if not executable.is_file():
        problems.error(f"trust-policy Isabelle executable does not exist: {executable}")
    if executable.is_file():
        process = subprocess.run(
            [str(executable), "version"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"},
        )
        version = process.stdout.strip()
        if process.returncode != 0 or version != doc.get("toolchain_version"):
            problems.error("Isabelle version does not match trust policy")
    if verify_tree and root.is_dir() and isinstance(digest, str) and SHA256.fullmatch(digest):
        try:
            actual = tree_sha256(root)
            if actual != digest:
                problems.error("accepted Isabelle tree does not match policy digest")
        except (OSError, ValueError) as exc:
            problems.error(f"cannot measure Isabelle tree: {exc}")
    normalized = {
        key: doc.get(key) if isinstance(doc.get(key), str) else ""
        for key in (
            "id",
            "adapter",
            "toolchain_version",
            "toolchain_sha256",
            "runtime_id",
            "runner_version",
            "runner_sha256",
        )
    }
    policy_body = {
        "schema_version": 1,
        **normalized,
    }
    policy = {
        **policy_body,
        "policy_sha256": canonical_sha256(policy_body),
        "toolchain_root": str(root),
    }
    return policy


def measure_isabelle(root: Path, ident: str, runtime_id: str) -> dict[str, Any]:
    root = root.resolve()
    executable = root / "bin" / "isabelle"
    if not executable.is_file():
        raise AssuranceError(f"not an Isabelle distribution: {root}")
    process = subprocess.run(
        [str(executable), "version"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"},
    )
    if process.returncode != 0:
        raise AssuranceError(f"cannot run Isabelle: {process.stderr.strip()}")
    runner = bwrap_identity()
    try:
        toolchain_digest = tree_sha256(root)
    except (OSError, ValueError) as exc:
        raise AssuranceError(f"cannot measure Isabelle tree: {exc}") from exc
    return {
        "schema_version": 1,
        "id": ident,
        "adapter": "isabelle.v1",
        "toolchain_root": str(root),
        "toolchain_version": process.stdout.strip(),
        "toolchain_sha256": toolchain_digest,
        "runtime_id": runtime_id,
        "runner_version": runner["version"],
        "runner_sha256": runner["sha256"],
    }
