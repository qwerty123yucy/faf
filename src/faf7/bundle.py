"""Immutable release bundles and frontier comparison."""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

from .canonical import canonical_sha256, file_sha256, load_json
from .contract import verify_contract
from .errors import Problems
from .receipt import verify_receipt


BUNDLE_FIELDS = {
    "schema_version",
    "kind",
    "created_at",
    "baseline_id",
    "profile",
    "parent",
    "change",
    "contract",
    "receipts",
    "claims",
    "verification_status",
    "content_sha256",
}


def build_bundle(contract: dict[str, Any], receipts: list[dict[str, Any]]) -> dict[str, Any]:
    bundle: dict[str, Any] = {
        "schema_version": 1,
        "kind": "release",
        "created_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "baseline_id": contract.get("baseline_id"),
        "profile": contract.get("profile"),
        "parent": contract.get("change", {}).get("parent"),
        "change": contract.get("change"),
        "contract": contract,
        "receipts": sorted(receipts, key=lambda item: str(item.get("job", ""))),
        "claims": contract.get("claims"),
        "verification_status": "valid",
    }
    bundle["content_sha256"] = canonical_sha256(bundle)
    return bundle


def verify_change_against_parent(
    contract: Any, parent: Any
) -> Problems:
    problems = Problems()
    if not isinstance(contract, dict):
        problems.error("frontier contract must be a JSON object")
        return problems
    change = contract.get("change", {})
    expected_parent = change.get("parent") if isinstance(change, dict) else None
    if expected_parent == "initial":
        if parent is not None:
            problems.error("initial candidate must not provide a parent bundle")
        return problems
    if parent is None:
        problems.error("non-initial candidate requires its parent bundle")
        return problems
    if not isinstance(parent, dict):
        problems.error("parent bundle must be a JSON object")
        return problems
    if parent.get("content_sha256") != expected_parent:
        problems.error("parent bundle hash does not match change.parent")
    if parent.get("kind") != "release" or parent.get("verification_status") != "valid":
        problems.error("parent must be a valid release bundle")
    if parent.get("baseline_id") != contract.get("baseline_id"):
        problems.error("parent baseline differs from current candidate")
    if parent.get("profile") != contract.get("profile"):
        problems.error("parent profile differs; start a new initial frontier")
    previous_value = parent.get("contract")
    previous = previous_value if isinstance(previous_value, dict) else {}
    current_governed = contract.get("governed_boundary")
    previous_governed = previous.get("governed_boundary")
    governed_changed = (
        (current_governed.get("content_sha256") if isinstance(current_governed, dict) else None)
        != (previous_governed.get("content_sha256") if isinstance(previous_governed, dict) else None)
    )
    requirement_records = change.get("requirements", []) if isinstance(change, dict) else []
    if governed_changed and not requirement_records:
        problems.error("governed boundary changed without a requirement decision")
    if not governed_changed and requirement_records:
        problems.error("requirement decision exists but governed boundary did not change")
    current_repository_values = contract.get("repositories")
    if not isinstance(current_repository_values, list):
        current_repository_values = []
    previous_repository_values = previous.get("repositories")
    if not isinstance(previous_repository_values, list):
        previous_repository_values = []
    current_repositories = {
        item.get("id"): item
        for item in current_repository_values
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    previous_repositories = {
        item.get("id"): item
        for item in previous_repository_values
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    changed = {
        ident
        for ident, item in current_repositories.items()
        if item.get("role") == "implementation"
        and item.get("commit") != previous_repositories.get(ident, {}).get("commit")
    }
    implementation_values = change.get("implementations", []) if isinstance(change, dict) else []
    if not isinstance(implementation_values, list):
        implementation_values = []
    records = {
        item.get("repository")
        for item in implementation_values
        if isinstance(item, dict) and isinstance(item.get("repository"), str)
    }
    if changed != records:
        missing = sorted(changed - records)
        extra = sorted(records - changed)
        if missing:
            problems.error(f"implementation changes lack records: {missing}")
        if extra:
            problems.error(f"implementation records have no commit change: {extra}")
    return problems


def verify_bundle(
    bundle: Any,
    expected_framework: dict[str, Any] | None,
    parent: dict[str, Any] | None = None,
    artifacts_root: Path | None = None,
    check_frontier: bool = True,
) -> Problems:
    problems = Problems()
    if not isinstance(bundle, dict):
        problems.error("bundle must be a JSON object")
        return problems
    if set(bundle) != BUNDLE_FIELDS:
        problems.error("bundle fields do not match schema")
    if bundle.get("schema_version") != 1 or bundle.get("kind") != "release":
        problems.error("bundle kind/schema is invalid")
    body = {key: value for key, value in bundle.items() if key != "content_sha256"}
    try:
        if bundle.get("content_sha256") != canonical_sha256(body):
            problems.error("bundle content hash is invalid")
    except (TypeError, ValueError):
        problems.error("bundle contains a value outside canonical JSON")
    try:
        created = dt.datetime.fromisoformat(str(bundle.get("created_at")))
        if created.tzinfo is None:
            raise ValueError("timezone missing")
    except ValueError:
        problems.error("bundle.created_at must be timezone-aware ISO-8601")
    contract = bundle.get("contract")
    if not isinstance(contract, dict):
        problems.error("bundle.contract must be a table")
        return problems
    contract_problems = verify_contract(contract, expected_framework)
    problems.extend(contract_problems)
    for key in ("baseline_id", "profile", "change"):
        if bundle.get(key) != contract.get(key):
            problems.error(f"bundle.{key} differs from contract")
    contract_change = contract.get("change")
    contract_parent = contract_change.get("parent") if isinstance(contract_change, dict) else None
    if bundle.get("parent") != contract_parent:
        problems.error("bundle.parent differs from contract change")
    if bundle.get("claims") != contract.get("claims"):
        problems.error("bundle claims differ from contract")
    receipts = bundle.get("receipts")
    if not isinstance(receipts, list):
        problems.error("bundle.receipts must be an array")
        receipts = []
    contract_jobs = contract.get("jobs", [])
    if not isinstance(contract_jobs, list):
        contract_jobs = []
    expected_jobs = {
        item.get("id")
        for item in contract_jobs
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    actual_job_values = [
        item.get("job")
        for item in receipts
        if isinstance(item, dict) and isinstance(item.get("job"), str)
    ]
    if (
        len(actual_job_values) != len(receipts)
        or len(actual_job_values) != len(set(actual_job_values))
        or expected_jobs != set(actual_job_values)
    ):
        problems.error("bundle receipts do not exactly cover active jobs")
    for receipt in receipts:
        if not isinstance(receipt, dict):
            problems.error("bundle receipt must be a table")
            continue
        if contract_problems.ok:
            problems.extend(verify_receipt(receipt, contract))
        if artifacts_root is not None:
            job = str(receipt.get("job", ""))
            if job not in expected_jobs:
                problems.error(f"cannot check artifacts for unknown receipt job: {job}")
                continue
            artifact_values = receipt.get("artifacts")
            if not isinstance(artifact_values, list):
                problems.error(f"receipt {job} artifacts must be an array")
                continue
            accepted_artifacts = {"build.log", "sources.log", "audit.log", "audit.tsv"}
            for artifact in artifact_values:
                if not isinstance(artifact, dict):
                    problems.error(f"receipt {job} has malformed artifact")
                    continue
                relative = artifact.get("path")
                if not isinstance(relative, str) or relative not in accepted_artifacts:
                    problems.error(f"receipt {job} has unsafe artifact path")
                    continue
                path = artifacts_root / "jobs" / job / "output" / relative
                if not path.is_file() or file_sha256(path) != artifact.get("sha256"):
                    problems.error(f"receipt {job} artifact is missing or changed: {relative}")
    if check_frontier:
        if parent is not None:
            parent_problems = verify_bundle(
                parent,
                None,
                parent=None,
                artifacts_root=None,
                check_frontier=False,
            )
            for error in parent_problems.errors:
                problems.error(f"invalid parent bundle: {error}")
        problems.extend(verify_change_against_parent(contract, parent))
    if problems.errors and bundle.get("verification_status") == "valid":
        problems.error("bundle claims valid status despite verification errors")
    elif not problems.errors and bundle.get("verification_status") != "valid":
        problems.error("bundle verification_status must be valid")
    return problems


def load_bundle(path: Path) -> tuple[dict[str, Any], Problems]:
    problems = Problems()
    try:
        value = load_json(path)
    except (OSError, ValueError) as exc:
        problems.error(f"cannot read bundle {path}: {exc}")
        return {}, problems
    if not isinstance(value, dict):
        problems.error("bundle must be a JSON object")
        return {}, problems
    return value, problems
