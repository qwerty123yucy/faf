"""External toolchain trust policies and lightweight development auto-probing."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

from . import QUALIFIED_ISABELLE_VERSION, SCHEMA_VERSION
from .errors import AssuranceError, Problems
from .schema import SHA256, check_schema, load_toml, text, unknown
from .schema_json import canonical_sha256, file_sha256


def _probe_command_version(executable: Path, *args: str) -> str:
    try:
        proc = subprocess.run(
            [str(executable), *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"},
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise AssuranceError(f"cannot execute toolchain binary {executable}: {exc}") from exc
    if proc.returncode != 0:
        raise AssuranceError(
            f"toolchain command '{executable} {' '.join(args)}' failed: {proc.stderr.strip()}"
        )
    first_line = (proc.stdout.strip() or proc.stderr.strip()).splitlines()
    return first_line[0].strip() if first_line else ""


def _check_qualified_isabelle_version(isa_ver: str) -> None:
    if isa_ver != QUALIFIED_ISABELLE_VERSION and not isa_ver.startswith(
        f"{QUALIFIED_ISABELLE_VERSION}:"
    ):
        raise AssuranceError(
            f"unsupported Isabelle version '{isa_ver}'; FAF requires '{QUALIFIED_ISABELLE_VERSION}'"
        )


def measure_cbmc_policy(
    *,
    policy_id: str,
    runtime_id: str,
    cbmc_bin: Path | None = None,
    cc_bin: Path | None = None,
) -> dict[str, Any]:
    if not policy_id.strip() or not runtime_id.strip():
        raise AssuranceError("policy id and runtime_id must be non-empty")
    resolved_cbmc = (cbmc_bin or Path(shutil.which("cbmc") or "/usr/bin/cbmc")).resolve()
    resolved_cc = (cc_bin or Path(shutil.which("gcc") or "/usr/bin/gcc")).resolve()
    if not resolved_cbmc.is_file():
        raise AssuranceError(f"cbmc binary not found: {resolved_cbmc}")
    if not resolved_cc.is_file():
        raise AssuranceError(f"C preprocessor/compiler binary not found: {resolved_cc}")
    cbmc_ver = _probe_command_version(resolved_cbmc, "--version")
    cc_ver = _probe_command_version(resolved_cc, "--version")
    return {
        "schema_version": SCHEMA_VERSION,
        "id": policy_id.strip(),
        "adapter": "cbmc.v1",
        "runtime_id": runtime_id.strip(),
        "cbmc_path": str(resolved_cbmc),
        "cbmc_version": cbmc_ver,
        "cbmc_sha256": file_sha256(resolved_cbmc),
        "cc_path": str(resolved_cc),
        "cc_version": cc_ver,
        "cc_sha256": file_sha256(resolved_cc),
    }


def measure_isabelle_policy(
    *,
    isabelle_root: Path,
    policy_id: str,
    runtime_id: str,
) -> dict[str, Any]:
    if not policy_id.strip() or not runtime_id.strip():
        raise AssuranceError("policy id and runtime_id must be non-empty")
    root = isabelle_root.resolve()
    exe = root / "bin" / "isabelle"
    if not exe.is_file():
        raise AssuranceError(f"not an Isabelle distribution (missing bin/isabelle): {root}")
    isa_ver = _probe_command_version(exe, "version")
    _check_qualified_isabelle_version(isa_ver)
    key_files: dict[str, str] = {"bin/isabelle": file_sha256(exe)}
    for rel in ("etc/components", "etc/settings", "ROOTS"):
        candidate = root / rel
        if candidate.is_file():
            key_files[rel] = file_sha256(candidate)
    return {
        "schema_version": SCHEMA_VERSION,
        "id": policy_id.strip(),
        "adapter": "isabelle.v1",
        "runtime_id": runtime_id.strip(),
        "toolchain_root": str(root),
        "toolchain_version": isa_ver,
        "toolchain_sha256": canonical_sha256(key_files),
    }


def _finalize_policy(doc: dict[str, Any]) -> dict[str, Any]:
    public_body = {
        k: v
        for k, v in doc.items()
        if not k.endswith("_path") and k != "toolchain_root" and k != "policy_sha256"
    }
    return {
        **doc,
        "policy_sha256": canonical_sha256(public_body),
    }


def load_trust_policy(path: Path, problems: Problems) -> dict[str, Any]:
    doc = load_toml(path, problems, f"trust policy {path}")
    if not doc:
        return {}
    check_schema(doc, "trust policy", problems)
    adapter = text(doc, "adapter", "trust policy", problems)
    if adapter == "cbmc.v1":
        allowed = {
            "schema_version",
            "id",
            "adapter",
            "runtime_id",
            "cbmc_path",
            "cbmc_version",
            "cbmc_sha256",
            "cc_path",
            "cc_version",
            "cc_sha256",
        }
        unknown(doc, allowed, "trust policy", problems)
        for key in sorted(allowed - {"schema_version"}):
            text(doc, key, "trust policy", problems)
        for digest_key in ("cbmc_sha256", "cc_sha256"):
            val = doc.get(digest_key, "")
            if isinstance(val, str) and val and not SHA256.fullmatch(val):
                problems.error(f"trust policy.{digest_key} must be SHA-256")
        if problems.ok:
            cbmc_exe = Path(str(doc["cbmc_path"])).resolve()
            cc_exe = Path(str(doc["cc_path"])).resolve()
            try:
                actual_cbmc_ver = _probe_command_version(cbmc_exe, "--version")
                actual_cc_ver = _probe_command_version(cc_exe, "--version")
                if actual_cbmc_ver != doc["cbmc_version"]:
                    problems.error(
                        f"CBMC version mismatch: expected '{doc['cbmc_version']}', got '{actual_cbmc_ver}'"
                    )
                if actual_cc_ver != doc["cc_version"]:
                    problems.error(
                        f"C compiler version mismatch: expected '{doc['cc_version']}', got '{actual_cc_ver}'"
                    )
                if file_sha256(cbmc_exe) != doc["cbmc_sha256"]:
                    problems.error("CBMC binary SHA-256 does not match trust policy")
                if file_sha256(cc_exe) != doc["cc_sha256"]:
                    problems.error("C compiler binary SHA-256 does not match trust policy")
            except (AssuranceError, OSError) as exc:
                problems.error(str(exc))
        return _finalize_policy(doc)

    if adapter == "isabelle.v1":
        allowed = {
            "schema_version",
            "id",
            "adapter",
            "runtime_id",
            "toolchain_root",
            "toolchain_version",
            "toolchain_sha256",
        }
        unknown(doc, allowed, "trust policy", problems)
        for key in sorted(allowed - {"schema_version"}):
            text(doc, key, "trust policy", problems)
        val = doc.get("toolchain_sha256", "")
        if isinstance(val, str) and val and not SHA256.fullmatch(val):
            problems.error("trust policy.toolchain_sha256 must be SHA-256")
        if problems.ok:
            root = Path(str(doc["toolchain_root"])).resolve()
            try:
                _check_qualified_isabelle_version(str(doc["toolchain_version"]))
                measured = measure_isabelle_policy(
                    isabelle_root=root,
                    policy_id=str(doc["id"]),
                    runtime_id=str(doc["runtime_id"]),
                )
                if measured["toolchain_version"] != doc["toolchain_version"]:
                    problems.error("Isabelle version does not match trust policy")
                if measured["toolchain_sha256"] != doc["toolchain_sha256"]:
                    problems.error("Isabelle distribution digest does not match trust policy")
            except AssuranceError as exc:
                problems.error(str(exc))
        return _finalize_policy(doc)

    problems.error(f"unsupported trust policy adapter: {adapter}")
    return {}


def auto_dev_policies(isabelle_root: Path | None = None) -> dict[str, dict[str, Any]]:
    """Zero-ceremony local toolchain probe exclusively for non-evidence 'faf run'."""
    policies: dict[str, dict[str, Any]] = {}
    if shutil.which("cbmc") and shutil.which("gcc"):
        try:
            raw = measure_cbmc_policy(policy_id="dev-auto-cbmc", runtime_id="development-local")
            policies["cbmc.v1"] = _finalize_policy(raw)
        except AssuranceError:
            pass
    isa_candidate = isabelle_root
    if isa_candidate is None and shutil.which("isabelle"):
        isa_bin = Path(shutil.which("isabelle") or "").resolve()
        if isa_bin.parent.name == "bin":
            isa_candidate = isa_bin.parent.parent
    if isa_candidate is not None:
        try:
            raw = measure_isabelle_policy(
                isabelle_root=isa_candidate,
                policy_id="dev-auto-isabelle",
                runtime_id="development-local",
            )
            policies["isabelle.v1"] = _finalize_policy(raw)
        except AssuranceError:
            pass
    return policies


def format_policy_toml(policy: dict[str, Any]) -> str:
    def q(val: str) -> str:
        return '"' + val.replace("\\", "\\\\").replace('"', '\\"') + '"'

    lines = [f"schema_version = {policy['schema_version']}"]
    for key in (
        "id",
        "adapter",
        "runtime_id",
        "cbmc_path",
        "cbmc_version",
        "cbmc_sha256",
        "cc_path",
        "cc_version",
        "cc_sha256",
        "toolchain_root",
        "toolchain_version",
        "toolchain_sha256",
    ):
        if key in policy:
            lines.append(f"{key} = {q(str(policy[key]))}")
    return "\n".join(lines) + "\n"
